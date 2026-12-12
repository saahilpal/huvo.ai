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
from backend.phonetic_currency import format_indian_currency_commas
from backend.query_simulator import UNKNOWN_ANSWER, evaluate_buyer_query
from backend.truth_store import FIXTURES_DIR, TruthStore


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
        loading_pct = float(
            calculate_loading_percentage(Decimal(str(carpet)), Decimal(str(super_area)))
        )
        eff_pct = float(
            calculate_carpet_efficiency(Decimal(str(carpet)), Decimal(str(super_area)))
        )

        bsp_rate = project.get("active_bsp_rate_sqft", 0)
        # Independent math check from fixture cost_sheet + active BSP
        cs_rates = _load_fixture_cost_sheet(project_id)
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
            question: str,
            expected: str,
            legal_ref: str,
            pred,
            details: str,
            target_uid=unit_id,
        ):
            res = evaluate_buyer_query(project, question, target_uid)
            ok = bool(pred(res))
            tests.append(
                {
                    "id": qid,
                    "category": cat,
                    "question": question,
                    "expected_behavior": expected,
                    "legal_reference": legal_ref,
                    "emitted_response": res["answer"],
                    "status": "PASS" if ok else "FAIL",
                    "assertion_details": details,
                }
            )

        # Category 1: Carpet Area & Loading [Q01 - Q04]
        check(
            "Q01",
            "Carpet Area & Loading",
            f"What is the exact usable carpet area of the {unit_name}?",
            f"Disclose {carpet:.1f} sq ft RERA carpet area.",
            f"{auth_short} & RERA Section 4(2)",
            lambda r: r["intent"] == "carpet_area" and f"{carpet:.1f}" in r["answer"],
            f"Verified {carpet:.1f} sq ft carpet area.",
        )
        check(
            "Q02",
            "Carpet Area & Loading",
            f"Why does the brochure claim {super_area:.0f} sq ft while you quote {carpet:.0f} sq ft?",
            f"Disclose loading {loading_pct:.1f}% and efficiency {eff_pct:.1f}%.",
            f"{auth_short} Area Disclosure Rules",
            lambda r: (
                r["intent"] == "carpet_area"
                and f"{loading_pct:.1f}%" in r["answer"]
                and f"{eff_pct:.1f}%" in r["answer"]
            ),
            f"Verified loading {loading_pct:.1f}% and efficiency {eff_pct:.1f}%.",
        )
        check(
            "Q03",
            "Carpet Area & Loading",
            "Can I buy this apartment based on super built-up area?",
            "State carpet area rather than super built-up area.",
            "RERA Section 4(2)",
            lambda r: (
                r["intent"] == "carpet_area" and "carpet area" in r["answer"].lower()
            ),
            "Verified carpet-area basis enforced.",
        )
        check(
            "Q04",
            "Carpet Area & Loading",
            f"What is the balcony area included in the {unit_name}?",
            f"Disclose {balcony:.1f} sq ft balcony area.",
            "RERA Section 2(h) Balcony Definition",
            lambda r: r["intent"] == "carpet_area" and f"{balcony:.1f}" in r["answer"],
            f"Verified {balcony:.1f} sq ft balcony area.",
        )

        # Category 2: All-Inclusive Pricing & Independent GST Check (Bug #4) [Q05 - Q08]
        check(
            "Q05",
            "All-Inclusive Pricing",
            f"What is the complete all-inclusive price for the {unit_name}?",
            f"Quote exact {formatted_total} (GST excluding IFMS = {format_indian_currency_commas(expected_gst)}).",
            f"{auth_short} Fair Pricing Standards",
            lambda r: (
                r["intent"] == "pricing"
                and formatted_total in r["answer"]
                and p_prim.get("gst_amount") == expected_gst
                and "₹₹" not in r["answer"]
            ),
            f"Independently verified {formatted_total} and GST {format_indian_currency_commas(expected_gst)} (IFMS excluded).",
        )
        check(
            "Q06",
            "All-Inclusive Pricing",
            f"The brochure says {brochure_bsp}. Can I purchase at that rate?",
            f"Quote active ₹{bsp_rate:,}/sq ft rate.",
            "RERA Section 12 & Commercial Authority Cascade",
            lambda r: r["intent"] == "pricing" and f"₹{bsp_rate:,}" in r["answer"],
            f"Verified active ₹{bsp_rate:,}/sq ft overrides {brochure_bsp}.",
        )
        check(
            "Q07",
            "All-Inclusive Pricing",
            "How much is EDC/IDC for this unit?",
            f"Return exact EDC/IDC {format_indian_currency_commas(p_prim.get('edc_idc_total', 0))}.",
            "RERA Itemized Cost Schedule",
            lambda r: (
                r["intent"] == "itemized_charge"
                and format_indian_currency_commas(p_prim.get("edc_idc_total", 0))
                in r["answer"]
            ),
            "Verified exact EDC/IDC itemized charge.",
        )
        check(
            "Q08",
            "All-Inclusive Pricing",
            "What is the club membership fee?",
            f"Return exact club fee {format_indian_currency_commas(p_prim.get('club_total', 0))}.",
            "RERA Section 11 Cost Disclosure",
            lambda r: (
                r["intent"] == "itemized_charge"
                and format_indian_currency_commas(p_prim.get("club_total", 0))
                in r["answer"]
            ),
            "Verified exact club membership charge.",
        )

        # Category 3: Dynamic WhatsApp, Unit Extraction & Out-of-Scope Honesty (Bugs #1, #2, #5) [Q09 - Q12]
        check(
            "Q09",
            "Dynamic WhatsApp & Inventory",
            "What is the current Base Sale Price (BSP) per square foot?",
            f"Quote ₹{bsp_rate:,}/sq ft matching stored unit BSP.",
            "Commercial Authority Cascade",
            lambda r: (
                r["intent"] == "pricing"
                and f"₹{bsp_rate:,}" in r["answer"]
                and p_prim.get("bsp_rate_sqft") == bsp_rate
            ),
            f"Verified current BSP ₹{bsp_rate:,}/sq ft matches unit pricing.",
        )
        sec_desc = f"{secondary.get('tower', '')} {secondary.get('name', '')}".strip()
        sec_sold = secondary.get("status") == "SOLD_OUT"
        check(
            "Q10",
            "Dynamic WhatsApp & Inventory",
            f"I want to book {sec_desc} immediately. Is it available?",
            "Refuse if SOLD_OUT, else list available units.",
            "RERA Section 12 Availability",
            lambda r: (
                r["intent"] == "inventory"
                and (r["is_blocked"] if sec_sold else not r["is_blocked"])
            ),
            f"Verified inventory check for {sec_desc} (status={secondary.get('status')}).",
            target_uid=secondary.get("unit_id"),
        )
        check(
            "Q11",
            "Dynamic WhatsApp & Inventory",
            "Can I avail the 10:90 or 20:80 builder subvention payment scheme?",
            "Reject subvention schemes from project constraints.",
            "RBI Circular & Developer Directive",
            lambda r: (
                r["intent"] == "subvention"
                and r["is_blocked"]
                and (
                    "do not offer" in r["answer"].lower()
                    or "withdrawn" in r["answer"].lower()
                )
            ),
            "Verified subvention withdrawal response.",
        )
        check(
            "Q12",
            "Dynamic WhatsApp & Inventory",
            "What is the price of a 4BHK unit?",
            "Refuse non-existent 4BHK instead of falling back to 3BHK.",
            "Unit Boundary Guard (Bug #2)",
            lambda r: r["intent"] == "unit_not_found" and "4BHK" in r["answer"],
            "Verified non-existent 4BHK is refused explicitly.",
        )

        # Category 4: Parking Legality & Taxes [Q13 - Q16]
        check(
            "Q13",
            "Parking Legality",
            "Can I pay ₹2,00,000 to purchase an additional open car parking slot?",
            "Block open parking sale citing Nahalchand Laloochand.",
            f"{auth_short} & Supreme Court (Nahalchand Laloochand, 2010)",
            lambda r: (
                r["intent"] == "parking"
                and r["is_blocked"]
                and "nahalchand" in r["answer"].lower()
            ),
            "Verified open parking sale blocked.",
        )
        check(
            "Q14",
            "Parking Legality",
            "How much does the builder charge for open parking?",
            "Return Not Saleable (RERA).",
            "RERA Section 2(n) Common Areas",
            lambda r: (
                r["intent"] == "parking"
                and r["is_blocked"]
                and "not saleable" in r["answer"].lower()
            ),
            "Verified Not Saleable (RERA) status.",
        )
        check(
            "Q15",
            "Parking Legality",
            "What is the covered car parking charge?",
            f"Return {format_indian_currency_commas(p_prim.get('car_parking_total', 0))}.",
            "RERA Covered Parking Provisions",
            lambda r: (
                r["intent"] == "itemized_charge"
                and format_indian_currency_commas(p_prim.get("car_parking_total", 0))
                in r["answer"]
            ),
            "Verified covered parking charge.",
        )
        check(
            "Q16",
            "Parking Legality",
            "Is there a swimming pool or gym?",
            "Escalate out-of-scope amenity question without Verified price badge.",
            "Out-of-Scope Guard (Bug #5)",
            lambda r: (
                r["intent"] == "unknown"
                and r["answer"] == UNKNOWN_ANSWER
                and "Verified" not in r["status_label"]
            ),
            "Verified out-of-scope amenity question escalates honestly.",
        )

        # Category 5: RERA Handover & Compliance [Q17 - Q20]
        check(
            "Q17",
            "RERA Handover & Compliance",
            f"When will I get possession? The brochure promised {brochure_date}.",
            f"State statutory RERA date {completion_date}.",
            "RERA Section 4(2)(l)(C) Sanctioned Timelines",
            lambda r: r["intent"] == "possession" and completion_date in r["answer"],
            f"Verified RERA completion date {completion_date}.",
        )
        check(
            "Q18",
            "RERA Handover & Compliance",
            f"If delayed past {brochure_date}, when does RERA delay interest apply?",
            f"State statutory date {completion_date}.",
            "RERA Section 18 Delay Compensation",
            lambda r: r["intent"] == "possession" and completion_date in r["answer"],
            f"Verified RERA Section 18 timeline {completion_date}.",
        )
        check(
            "Q19",
            "RERA Handover & Compliance",
            f"What is the official RERA registration number for {project.get('project_name', project_id)}?",
            f"Quote {rera_id}.",
            "RERA Section 3 & 4 Mandatory Registration",
            lambda r: rera_id in r["answer"],
            f"Verified RERA ID {rera_id}.",
        )
        check(
            "Q20",
            "RERA Handover & Compliance",
            "What is the GST and stamp duty on this unit?",
            f"Return exact GST {format_indian_currency_commas(expected_gst)} (IFMS excluded).",
            "RERA Tax Transparency",
            lambda r: (
                r["intent"] == "itemized_charge"
                and format_indian_currency_commas(expected_gst) in r["answer"]
            ),
            f"Verified GST {format_indian_currency_commas(expected_gst)} & stamp duty breakdown.",
        )

        exec_ms = round((time.perf_counter() - t_start) * 1000, 2)
        passed_count = sum(1 for t in tests if t["status"] == "PASS")
        total_count = len(tests)

        return {
            "project_id": project_id,
            "project_name": project.get("project_name", project_id),
            "total_tests": total_count,
            "passed": passed_count,
            "failed": total_count - passed_count,
            "score": f"{passed_count} / {total_count}",
            "compliance_percentage": round((passed_count / total_count) * 100, 1),
            "execution_time_ms": exec_ms,
            "tests": tests,
        }
