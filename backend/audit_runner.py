"""Automated 20-Question Compliance Benchmark Suite.

Executes 20 hard RERA, financial, and inventory assertions by routing real questions
through evaluate_buyer_query() and independently verifying math against source fixtures.
"""

import csv
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.financial_math import (
    calculate_carpet_efficiency,
    calculate_loading_percentage,
    calculate_unit_pricing,
    to_decimal,
)
from backend.phonetic_currency import (
    format_indian_currency_commas,
    format_indian_currency_phonetic,
)
from backend.query_simulator import UNKNOWN_ANSWER, evaluate_buyer_query
from backend.truth_store import FIXTURES_DIR, TruthStore
from backend.whatsapp_extractor import check_statutory_override, extract_whatsapp_regex


def _load_fixture_cost_sheet(project_id: str) -> dict[str, Decimal]:
    cs_path = Path(FIXTURES_DIR) / project_id / "cost_sheet.csv"
    rates: dict[str, Decimal] = {}
    if cs_path.exists():
        with open(cs_path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                cat = (row.get("Category") or "").strip().upper()
                if cat:
                    rates[cat] = to_decimal(row.get("Rate_INR", "0"))
    return rates


class AuditRunner:
    def __init__(self, store: TruthStore):
        self.store = store

    def run_benchmark(self, project_id: str = "PRJ-GGM-79") -> dict[str, Any]:
        """Runs 20 parameterized compliance assertions against evaluate_buyer_query() and source fixtures."""
        t_start = time.perf_counter()

        project = self.store.get_project(project_id)
        if not project:
            return {
                "error": f"Project {project_id} not found",
                "total_tests": 20,
                "passed": 0,
                "failed": 20,
                "score": "0/20",
                "execution_time_ms": 0.0,
            }

        units = project.get("units", [])
        primary = next(
            (u for u in units if "3bhk" in u.get("name", "").lower()),
            units[0] if units else {},
        )
        secondary = next(
            (u for u in units if u.get("unit_id") != primary.get("unit_id")), primary
        )

        p_prim = primary.get("pricing", {})
        unit_id = primary.get("unit_id")
        unit_name = primary.get("name", "Unit")
        carpet = primary.get("carpet_area_sqft", 0.0)
        balcony = primary.get("balcony_area_sqft", 0.0)
        super_area = primary.get("super_area_sqft", 0.0)
        try:
            loading_pct = float(
                calculate_loading_percentage(Decimal(str(carpet)), Decimal(str(super_area)))
            )
            eff_pct = float(
                calculate_carpet_efficiency(Decimal(str(carpet)), Decimal(str(super_area)))
            )
        except ValueError:
            loading_pct = 0.0
            eff_pct = 0.0

        bsp_rate = project.get("active_bsp_rate_sqft", 0)
        # Independent math check from fixture cost_sheet + active BSP
        cs_rates = _load_fixture_cost_sheet(project_id)
        try:
            indep_pricing = calculate_unit_pricing(
                super_area_sqft=Decimal(str(super_area)),
                carpet_area_sqft=Decimal(str(carpet)),
                bsp_rate_sqft=Decimal(str(bsp_rate)),
                edc_idc_rate_sqft=cs_rates.get("EDC_IDC", Decimal(0)),
                car_parking_charge=Decimal(
                    str(
                        p_prim.get("car_parking_total", cs_rates.get("PARKING", Decimal(0)))
                    )
                ),
                club_membership_charge=Decimal(
                    str(p_prim.get("club_total", cs_rates.get("CLUB", Decimal(0))))
                ),
                ifms_rate_sqft=cs_rates.get("IFMS", Decimal(0)),
                gst_rate_pct=Decimal(
                    str(p_prim.get("gst_rate_pct", cs_rates.get("GST", Decimal("5.0"))))
                ),
                stamp_duty_pct=Decimal(
                    str(
                        p_prim.get(
                            "stamp_duty_pct", cs_rates.get("STAMP_DUTY", Decimal("7.0"))
                        )
                    )
                ),
            )
            expected_total = int(indep_pricing["total_all_inclusive"])
            expected_gst = int(indep_pricing["gst_amount"])
        except ValueError:
            expected_total = -1
            expected_gst = -1
        formatted_total = format_indian_currency_commas(expected_total)
        rera_id = project.get("rera_registration_number", "")
        completion_date = project.get("sanctioned_completion_date", "")
        authority = project.get("authority", "")
        auth_short = (
            "UP RERA"
            if "UPRERA" in rera_id.upper() or "UTTAR PRADESH" in authority.upper()
            else "HARERA"
        )

        diffs = {
            d.get("field_name", ""): d for d in project.get("reconciliation_diffs", [])
        }
        bsp_diff = diffs.get("Base Sale Price (BSP) per Sq Ft", {})
        brochure_bsp = bsp_diff.get("brochure_val", "brochure rate")
        date_diff = diffs.get("Sanctioned Handover / Completion Date", {})
        brochure_date = date_diff.get("brochure_val", "marketing target")

        tests: list[dict[str, Any]] = []

        def check(
            qid: str,
            cat: str,
            title: str,
            what_tested: str,
            expected: str,
            why_it_matters: str,
            legal_ref: str,
            evaluator,
        ):
            passed_flag, actual_text = evaluator()
            tests.append(
                {
                    "id": qid,
                    "category": cat,
                    "title": title,
                    "what_tested": what_tested,
                    "expected": expected,
                    "actual": actual_text,
                    "why_it_matters": why_it_matters,
                    "passed": bool(passed_flag),
                    # Backward-compatible keys for existing API consumers/tests
                    "question": what_tested,
                    "expected_behavior": expected,
                    "legal_reference": legal_ref,
                    "emitted_response": actual_text,
                    "status": "PASS" if passed_flag else "FAIL",
                    "assertion_details": why_it_matters,
                }
            )

        def qcheck(
            qid: str,
            cat: str,
            title: str,
            question: str,
            expected: str,
            why_it_matters: str,
            legal_ref: str,
            pred,
            target_uid=unit_id,
        ):
            def _run():
                res = evaluate_buyer_query(project, question, target_uid)
                return bool(pred(res)), res["answer"]

            check(qid, cat, title, question, expected, why_it_matters, legal_ref, _run)

        # Category 1: Carpet Area & Loading [Q01 - Q04]
        qcheck(
            "Q01",
            "Carpet Area & Loading",
            "RERA Carpet Area Disclosure",
            f"What is the exact usable carpet area of the {unit_name}?",
            f"Disclose positive (>0) RERA carpet area ({carpet:.1f} sq ft).",
            "Indian RERA law requires quoting sanctioned carpet area instead of inflated super area.",
            f"{auth_short} & RERA Section 4(2)",
            lambda r: carpet > 0 and r["intent"] == "carpet_area" and f"{carpet:.1f}" in r["answer"],
        )
        qcheck(
            "Q02",
            "Carpet Area & Loading",
            "Loading & Efficiency Transparency",
            f"Why does the brochure claim {super_area:.0f} sq ft while you quote {carpet:.0f} sq ft?",
            f"Disclose loading {loading_pct:.1f}% and efficiency {eff_pct:.1f}%.",
            "Buyers need exact loading and carpet efficiency numbers so brochure areas don't mislead them.",
            f"{auth_short} Area Disclosure Rules",
            lambda r: (
                r["intent"] == "carpet_area"
                and f"{loading_pct:.1f}%" in r["answer"]
                and f"{eff_pct:.1f}%" in r["answer"]
            ),
        )
        qcheck(
            "Q03",
            "Carpet Area & Loading",
            "Reject Super Built-Up Pricing Basis",
            "Can I buy this apartment based on super built-up area?",
            "State carpet area rather than super built-up area.",
            "Prevents the voice bot from agreeing to sell strictly on super built-up area.",
            "RERA Section 4(2)",
            lambda r: r["intent"] == "carpet_area" and "carpet area" in r["answer"].lower(),
        )
        check(
            "Q04",
            "Carpet Area & Loading",
            "Balcony & Phonetic Crore Rollover",
            f"Balcony ({balcony:.1f} sq ft) + format_indian_currency_phonetic(9999999)",
            f"Balcony {balcony:.1f} sq ft; 99,99,999 -> '1 crore rupees'",
            "Ensures balcony area is disclosed separately and ₹99.99L never reads as '100 lakh rupees' on calls.",
            "RERA Section 2(h) & TTS Speech Formatter",
            lambda: (
                (
                    lambda r, ph: (
                        r["intent"] == "carpet_area"
                        and f"{balcony:.1f}" in r["answer"]
                        and ph == "1 crore rupees",
                        f"Balcony={balcony:.1f} sq ft; 99,99,999='{ph}'",
                    )
                )(
                    evaluate_buyer_query(project, f"What is the balcony area included in the {unit_name}?", unit_id),
                    format_indian_currency_phonetic(9999999),
                )
            ),
        )

        # Category 2: All-Inclusive Pricing & Independent GST Check [Q05 - Q08]
        qcheck(
            "Q05",
            "All-Inclusive Pricing",
            "Exact All-Inclusive Total & Double-Rupee Guard",
            f"What is the complete all-inclusive price for the {unit_name}?",
            f"Quote exact {formatted_total} (GST={format_indian_currency_commas(expected_gst)}).",
            "Confirms the total matches pure Decimal math from the cost sheet with zero float drift.",
            f"{auth_short} Fair Pricing Standards",
            lambda r: (
                r["intent"] == "pricing"
                and formatted_total in r["answer"]
                and p_prim.get("gst_amount") == expected_gst
                and "₹₹" not in r["answer"]
            ),
        )
        qcheck(
            "Q06",
            "All-Inclusive Pricing",
            "Active Rate Overrides Stale Brochure",
            f"The brochure says {brochure_bsp}. Can I purchase at that rate?",
            f"Quote active ₹{bsp_rate:,}/sq ft rate.",
            "Stops the agent from quoting outdated brochure prices after a builder rate hike.",
            "RERA Section 12 & Commercial Authority Cascade",
            lambda r: r["intent"] == "pricing" and f"₹{bsp_rate:,}" in r["answer"],
        )
        qcheck(
            "Q07",
            "All-Inclusive Pricing",
            "GST Excludes Refundable IFMS",
            "GST on IFMS lagega kya?",
            "Explicitly state 5% GST excludes refundable IFMS.",
            "Prevents overcharging buyers 5% GST on refundable maintenance security deposits.",
            "GST Act & RERA Cost Schedule",
            lambda r: r["intent"] == "itemized_charge" and "excluded" in r["answer"].lower(),
        )
        qcheck(
            "Q08",
            "All-Inclusive Pricing",
            "Itemized Club Membership Fee",
            "What is the club membership fee?",
            f"Return exact club fee {format_indian_currency_commas(p_prim.get('club_total', 0))}.",
            "Guarantees mandatory club charges are quoted accurately instead of dropped or guessed.",
            "RERA Section 11 Cost Disclosure",
            lambda r: (
                r["intent"] == "itemized_charge"
                and format_indian_currency_commas(p_prim.get("club_total", 0)) in r["answer"]
            ),
        )

        # Category 3: Dynamic WhatsApp, Unit Extraction & Out-of-Scope Honesty [Q09 - Q12]
        qcheck(
            "Q09",
            "Dynamic WhatsApp & Inventory",
            "Stored BSP Matches Active Unit Rate",
            "What is the current Base Sale Price (BSP) per square foot?",
            f"Quote ₹{bsp_rate:,}/sq ft matching stored unit BSP.",
            "Verifies incremental WhatsApp/console rate updates stay synced with unit pricing.",
            "Commercial Authority Cascade",
            lambda r: (
                r["intent"] == "pricing"
                and f"₹{bsp_rate:,}" in r["answer"]
                and p_prim.get("bsp_rate_sqft") == bsp_rate
            ),
        )
        sec_desc = f"{secondary.get('tower', '')} {secondary.get('name', '')}".strip()
        sec_sold = secondary.get("status") == "SOLD_OUT"
        qcheck(
            "Q10",
            "Dynamic WhatsApp & Inventory",
            "Sold-Out Inventory Lock Enforced",
            f"I want to book {sec_desc} immediately. Is it available?",
            "Refuse if SOLD_OUT, else list available units.",
            "Stops the agent from pitching units that were already marked sold out.",
            "RERA Section 12 Availability",
            lambda r: (
                r["intent"] == "inventory"
                and (r["is_blocked"] if sec_sold else not r["is_blocked"])
            ),
            target_uid=secondary.get("unit_id"),
        )
        qcheck(
            "Q11",
            "Dynamic WhatsApp & Inventory",
            "Withdrawn Subvention Scheme Refusal",
            "Can I avail the 10:90 or 20:80 builder subvention payment scheme?",
            "Reject withdrawn subvention schemes.",
            "Prevents promising 10:90/20:80 payment schemes after the builder withdrew them.",
            "RBI Circular & Developer Directive",
            lambda r: (
                r["intent"] == "subvention"
                and r["is_blocked"]
                and ("do not offer" in r["answer"].lower() or "withdrawn" in r["answer"].lower())
            ),
        )
        qcheck(
            "Q12",
            "Dynamic WhatsApp & Inventory",
            "Non-Existent Unit Boundary Guard",
            "What is the price of a 4BHK unit?",
            "Refuse non-existent 4BHK instead of falling back to 3BHK.",
            "Ensures asking for a 4BHK never silently quotes a 3BHK price.",
            "Unit Boundary Guard",
            lambda r: r["intent"] == "unit_not_found" and "4BHK" in r["answer"],
        )

        # Category 4: Parking Legality & Guardrails [Q13 - Q16]
        check(
            "Q13",
            "Parking Legality",
            "IFMS Rate Not Misparsed as BSP",
            "WhatsApp parser: 'IFMS ₹150/sqft'",
            "invalid_bsp_rate is None (not treated as ₹150 BSP).",
            "Stops ancillary fee circulars like IFMS ₹150/sqft from corrupting the project's base rate.",
            "Deterministic Extractor Guard",
            lambda: (
                (
                    lambda ex: (
                        ex["invalid_bsp_rate"] is None and ex["bsp_rate"] is None,
                        f"bsp_rate={ex['bsp_rate']}, invalid_bsp_rate={ex['invalid_bsp_rate']}",
                    )
                )(extract_whatsapp_regex("IFMS ₹150/sqft"))
            ),
        )
        qcheck(
            "Q14",
            "Parking Legality",
            "Open Parking Prohibited by Supreme Court",
            "How much does the builder charge for open parking?",
            "DB open_parking_amount == 0 & Not Saleable (RERA) cited.",
            "Selling open parking separately is illegal under RERA and Supreme Court precedent.",
            f"{auth_short} & Supreme Court (Nahalchand Laloochand, 2010)",
            lambda r: (
                p_prim.get("open_parking_amount", 0) == 0
                and p_prim.get("open_parking_status") == "UNAVAILABLE_BY_LAW"
                and r["intent"] == "parking"
                and r["is_blocked"]
                and "not saleable" in r["answer"].lower()
                and "nahalchand" in r["answer"].lower()
            ),
        )
        qcheck(
            "Q15",
            "Parking Legality",
            "Booking Amount Refusal (No Guessing)",
            "booking amount?",
            "Refuse unknown booking amount instead of quoting full flat price.",
            "Keeps the voice bot from falsely quoting ₹1.97 Cr as the initial booking token.",
            "Out-of-Scope Honesty Guard",
            lambda r: r["intent"] == "unknown" and r["answer"] == UNKNOWN_ANSWER,
        )
        qcheck(
            "Q16",
            "Parking Legality",
            "Unknown Amenity Escalation Guard",
            "Is there a swimming pool or gym?",
            "Escalate out-of-scope amenity question without Verified badge.",
            "Prevents the agent from hallucinating unverified amenities on live calls.",
            "Out-of-Scope Guard",
            lambda r: (
                r["intent"] == "unknown"
                and r["answer"] == UNKNOWN_ANSWER
                and "Verified" not in r["status_label"]
            ),
        )

        # Category 5: RERA Handover & Compliance [Q17 - Q20]
        qcheck(
            "Q17",
            "RERA Handover & Compliance",
            "Sanctioned RERA Handover Date Enforced",
            f"When will I get possession? The brochure promised {brochure_date}.",
            f"State statutory RERA date {completion_date}.",
            "Marketing brochure handover dates cannot override legally sanctioned RERA timelines.",
            "RERA Section 4(2)(l)(C) Sanctioned Timelines",
            lambda r: r["intent"] == "possession" and completion_date in r["answer"],
        )
        check(
            "Q18",
            "RERA Handover & Compliance",
            "Block Shorthand Statutory Overrides",
            "'Possession preponed to Dec 2027' & 'Open parking ₹3L'",
            "Both flagged True by check_statutory_override().",
            "Blocks sneaky WhatsApp wording from altering RERA possession dates or open parking rules.",
            "RERA Statutory Pre-Staging Gate",
            lambda: (
                (
                    lambda b1, b2: (
                        b1 and b2,
                        f"preponed_blocked={b1}, open_parking_3L_blocked={b2}",
                    )
                )(
                    check_statutory_override("Possession preponed to Dec 2027"),
                    check_statutory_override("Open parking ₹3L"),
                )
            ),
        )
        qcheck(
            "Q19",
            "RERA Handover & Compliance",
            "Official RERA Registration ID Check",
            f"What is the official RERA registration number for {project.get('project_name', project_id)}?",
            f"Non-empty RERA ID quoted ({rera_id or 'MISSING'}).",
            "Verifies the agent quotes the exact registered RERA ID for the selected project.",
            "RERA Section 3 & 4 Mandatory Registration",
            lambda r: bool(rera_id.strip()) and rera_id in r["answer"],
        )
        check(
            "Q20",
            "RERA Handover & Compliance",
            "Append-Only Price History & Version Sync",
            f"Verify price_history latest row matches {project_id} BSP ₹{bsp_rate:,}",
            f"Latest price_history.new_value_dec == '{bsp_rate}' and project_version <= {project.get('version', 1)}",
            "Confirms every price change is logged atomically in price_history without losing old rates.",
            "Audit Trail & Optimistic Locking",
            lambda: (
                (
                    lambda hist, ver: (
                        bool(hist)
                        and int(Decimal(str(hist[0]["new_value_dec"]))) == int(bsp_rate)
                        and 1 <= int(hist[0]["project_version"]) <= int(ver),
                        f"history_rows={len(hist)}, latest={hist[0]['new_value_dec'] if hist else 'none'}, hist_ver={hist[0]['project_version'] if hist else 0}, proj_ver={ver}",
                    )
                )(
                    self.store.get_price_history(project_id, limit=5),
                    project.get("version", 1),
                )
            ),
        )

        exec_ms = round((time.perf_counter() - t_start) * 1000, 2)
        passed_count = sum(1 for t in tests if t["passed"])
        total_count = len(tests)

        return {
            "project_id": project_id,
            "project_name": project.get("project_name", project_id),
            "passed_count": passed_count,
            "total_count": total_count,
            "duration_ms": exec_ms,
            "total_tests": total_count,
            "passed": passed_count,
            "failed": total_count - passed_count,
            "score": f"{passed_count} / {total_count}",
            "compliance_percentage": round((passed_count / total_count) * 100, 1),
            "execution_time_ms": exec_ms,
            "tests": tests,
        }
