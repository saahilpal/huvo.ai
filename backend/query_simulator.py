"""Deterministic Buyer Query Simulator.

Resolves buyer questions against canonical project facts in facts.db.
- Extracts BHK / tower from question (overriding UI unit selection).
- Supports Groq intent classification (optional) with deterministic keyword + Hindi/Hinglish fallback.
- Never invents numbers or returns a Verified badge for unknown/out-of-scope questions.
"""

import json
import os
import re
import time
from typing import Any

from backend.phonetic_currency import format_indian_currency_commas

UNKNOWN_ANSWER = "I don't have that information. Our sales executive will confirm it."


def _authority_short_name(project_data: dict[str, Any]) -> str:
    rera_id = project_data.get("rera_registration_number", "")
    authority = project_data.get("authority", "")
    if "UPRERA" in rera_id.upper() or "UTTAR PRADESH" in authority.upper():
        return "UP RERA"
    if "MAHARERA" in rera_id.upper() or "MAHARASHTRA" in authority.upper():
        return "MahaRERA"
    return "HARERA"


def _resolve_requested_unit(
    project_data: dict[str, Any], question: str, unit_id: str | None
) -> tuple[dict[str, Any] | None, str | None]:
    """Extracts BHK/tower from question (overriding unit_id). Returns (unit, not_found_label)."""
    units: list[dict[str, Any]] = project_data.get("units", [])
    q_lower = question.lower()

    bhk_match = re.search(r"\b([1-5])\s*bhk\b", q_lower)
    tower_match = re.search(r"\btower\s+([a-z0-9]+)\b", q_lower)

    req_bhk = f"{bhk_match.group(1)}bhk" if bhk_match else None
    req_tower = f"tower {tower_match.group(1).lower()}" if tower_match else None

    if req_bhk or req_tower:
        for u in units:
            u_name = u.get("name", "").lower().replace(" ", "")
            u_tower = u.get("tower", "").lower()
            bhk_ok = (not req_bhk) or (req_bhk in u_name)
            tower_ok = (not req_tower) or (req_tower == u_tower)
            if bhk_ok and tower_ok:
                return u, None
        label = " ".join(
            p
            for p in [
                f"Tower {tower_match.group(1).upper()}" if tower_match else "",
                f"{bhk_match.group(1)}BHK" if bhk_match else "",
            ]
            if p
        )
        return None, label

    if unit_id:
        matched_unit: dict[str, Any] | None = next((item for item in units if item.get("unit_id") == unit_id), None)
        if matched_unit:
            return matched_unit, None

    if units:
        return next((u for u in units if "3bhk" in u.get("name", "").lower()), units[0]), None
    return None, None


def _classify_intent_groq(question: str) -> str | None:
    """Optional Groq intent classifier (returns one of the known intent labels or 'unknown')."""
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        import httpx

        prompt = (
            "Classify the Indian real estate buyer question (English or Hinglish) into ONE label: "
            "carpet_area, open_parking, subvention, inventory, itemized_charge, pricing, possession, rera_id, unknown. "
            'Return JSON: {"intent": "..."}. Use \'unknown\' for amenities (pool/gym), loans, site visits, discounts, or gibberish.'
        )
        with httpx.Client(timeout=3.0) as client:
            resp = client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
                    "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": question}],
                    "temperature": 0.0,
                    "response_format": {"type": "json_object"},
                },
            )
            if resp.status_code == 200:
                data = json.loads(resp.json()["choices"][0]["message"]["content"])
                return data.get("intent")
    except Exception:
        return None
    return None


def evaluate_buyer_query(project_data: dict[str, Any], question: str, unit_id: str | None = None) -> dict[str, Any]:
    """Evaluates a buyer question against reconciled project facts with measured latency."""
    t0 = time.perf_counter()
    res = _evaluate_buyer_query_inner(project_data, question, unit_id)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    res["latency_ms"] = elapsed_ms
    if "badge" in res and isinstance(res["badge"], str):
        res["badge"] = res["badge"].replace("· <1ms", f"· {elapsed_ms}ms")
    return res


def _evaluate_buyer_query_inner(
    project_data: dict[str, Any], question: str, unit_id: str | None = None
) -> dict[str, Any]:
    q = question.strip()
    q_lower = q.lower()

    unit, not_found_label = _resolve_requested_unit(project_data, q, unit_id)
    units = project_data.get("units", [])
    project_name = project_data.get("project_name", "")
    rera_id = project_data.get("rera_registration_number", "")
    auth_short = _authority_short_name(project_data)
    bsp_rate = project_data.get("active_bsp_rate_sqft", 0)
    completion_date = project_data.get("sanctioned_completion_date", "")
    constraints = project_data.get("negative_constraints", [])

    # Early refusal for non-existent unit/tower requested in question
    if not_found_label:
        avail = (
            ", ".join(
                f"{u.get('tower', '')} {u.get('name', '')}".strip() for u in units if u.get("status") != "SOLD_OUT"
            )
            or "None currently available"
        )
        return {
            "status": "success",
            "intent": "unit_not_found",
            "question": q,
            "answer": f"{not_found_label} is not available in {project_name}. Available configurations: {avail}.",
            "status_label": "Unit Not Available",
            "citation": f"{auth_short} {rera_id} Unit Inventory",
            "badge": "Not Available · <1ms",
            "is_blocked": True,
        }

    p = unit.get("pricing", {}) if unit else {}
    carpet_area = unit.get("carpet_area_sqft", 0.0) if unit else 0.0
    balcony_area = unit.get("balcony_area_sqft", 0.0) if unit else 0.0
    super_area = unit.get("super_area_sqft", 0.0) if unit else 0.0
    loading_pct = unit.get("loading_percentage", 0.0) if unit else 0.0
    efficiency_pct = unit.get("carpet_efficiency_percentage", 0.0) if unit else 0.0
    unit_name = unit.get("name", "Unit") if unit else "Unit"
    unit_tower = unit.get("tower", "") if unit else ""
    is_sold_out = bool(unit and unit.get("status") == "SOLD_OUT")

    # Detect compound/multiple intents
    wants_carpet = bool(
        re.search(
            r"\b(?:carpet|usable(?:\s*area)?|rera\s*area|efficiency|loading|balcony|super\s*built[\-\s]*up|brochure\s+claim)\b",
            q_lower,
        )
    )
    wants_open_parking = bool(
        re.search(
            r"\b(?:open\s*parking|open\s*car\s*parking|parking\s*(?:slot|bay|space))\b|\bparking\b.*\b(?:paisa|alag|charge|cost|buy|purchase|extra)\b",
            q_lower,
        )
        and "covered" not in q_lower
    )
    is_booking_amount = bool(re.search(r"\b(?:booking|token)\s+amount\b", q_lower))
    wants_price = bool(
        (
            re.search(
                r"\b(?:price|all-inclusive|rate|bsp|total|amount|agreement\s*(?:value|cost)|kitna|kharcha|daam)\b",
                q_lower,
            )
            and not is_booking_amount
        )
        or (re.search(r"\b(?:cost|how\s*much)\b", q_lower) and not wants_open_parking)
    )
    wants_subvention = bool(re.search(r"\b(?:subvention|10:90|20:80|payment\s*scheme|payment\s*plan)\b", q_lower))
    wants_inventory = bool(
        re.search(r"\b(?:sold\s*out|book\s*[1-5]?\s*bhk|availability|available|mil\s*jayega|khali)\b", q_lower)
    )
    wants_possession = bool(
        re.search(r"\b(?:possession|handover|completion|delay|diwali|december|kab\s*(?:milega|ready))\b", q_lower)
        and "site visit" not in q_lower
    )
    wants_rera_id = bool(re.search(r"\b(?:rera\s*(?:id|number|registration)|registered)\b", q_lower))

    # Itemized charge detection
    charge_checks = [
        (r"\b(?:club|clubhouse|membership)\b", "Club Membership", "club_total"),
        (r"\b(?:covered\s*parking|car\s*parking)\b", "Covered Car Parking", "car_parking_total"),
        (r"\b(?:edc|idc|edc/idc|development\s*charge)\b", "EDC/IDC", "edc_idc_total"),
        (r"\b(?:ifms|maintenance\s*security)\b", "IFMS", "ifms_total"),
        (r"\b(?:gst|tax|taxes)\b", "GST & Taxes", "gst_amount"),
        (r"\b(?:stamp\s*duty)\b", "Stamp Duty", "stamp_duty_amount"),
    ]
    matched_charge = next(((label, key) for pat, label, key in charge_checks if re.search(pat, q_lower)), None)

    # Check if sold out FIRST when user specifically asks about buying/pricing/availability of that unit
    if is_sold_out and (wants_price or wants_inventory) and not wants_carpet and not wants_open_parking:
        desc = f"{unit_tower} {unit_name}".strip()
        return {
            "status": "success",
            "intent": "inventory",
            "question": q,
            "answer": f"{desc} units are 100% sold out. Regulatory guidelines prohibit accepting token deposits or bookings for exhausted inventory.",
            "status_label": "Sold Out",
            "citation": "RERA Section 12 (Prohibition of Misleading Sanctioned Availability)",
            "badge": "Sold Out · <1ms",
            "is_blocked": True,
        }

    # Compound: Open parking + Price (e.g. "I don't want open parking, what is the price?")
    if wants_open_parking and wants_price:
        total_inr = p.get("formatted_inr", "")
        speech = p.get("phonetic_speech_text", "")
        parking_rule = next(
            (c["rule_text"] for c in constraints if c.get("constraint_type") == "STATUTORY_PROHIBITION"),
            "Open car parking cannot be sold or charged for under Supreme Court (Nahalchand Laloochand, 2010) and RERA Section 2(n).",
        )
        price_part = (
            f"Note that {unit_tower} {unit_name} is currently SOLD OUT."
            if is_sold_out
            else f"The all-inclusive price for {unit_name} is {speech} ({total_inr}), which includes 1 reserved covered parking bay."
        )
        return {
            "status": "success",
            "intent": "parking",
            "question": q,
            "answer": f"{parking_rule} {price_part}",
            "status_label": "Blocked by RERA",
            "citation": f"Supreme Court (Nahalchand Laloochand, 2010) & {auth_short} {rera_id}",
            "badge": "Blocked by RERA · <1ms",
            "is_blocked": True,
        }

    # Compound: Carpet area + Open parking and/or Price
    if wants_carpet and (wants_open_parking or wants_price):
        carpet_part = (
            f"The sanctioned RERA carpet area for {unit_name} is exactly {carpet_area:.1f} square feet "
            f"(plus {balcony_area:.1f} sq ft balcony; loading {loading_pct:.1f}%, efficiency {efficiency_pct:.1f}%)."
        )
        parts = [carpet_part]
        is_blocked_compound = False
        status_label = "Verified Fact"
        badge = "Verified · <1ms"
        citation = f"RERA Section 4(2) & {auth_short} {rera_id}"
        intent_name = "carpet_and_pricing"

        if wants_open_parking:
            parking_rule = next(
                (c["rule_text"] for c in constraints if c.get("constraint_type") == "STATUTORY_PROHIBITION"),
                "Open car parking cannot be sold or charged for under Supreme Court (Nahalchand Laloochand, 2010) and RERA Section 2(n).",
            )
            parts.append(parking_rule)
            is_blocked_compound = True
            status_label = "Blocked by RERA"
            badge = "Blocked by RERA · <1ms"
            intent_name = "carpet_and_parking"

        if wants_price:
            total_inr = p.get("formatted_inr", "")
            speech = p.get("phonetic_speech_text", "")
            if is_sold_out:
                parts.append(f"Note: {unit_tower} {unit_name} is currently SOLD OUT.")
            else:
                parts.append(
                    f"The verified all-inclusive price for {unit_name} is {total_inr} ({speech.strip()}), "
                    f"calculated at active BSP ₹{bsp_rate:,}/sq ft including GST, stamp duty, and covered parking."
                )

        return {
            "status": "success",
            "intent": intent_name,
            "question": q,
            "answer": " ".join(parts),
            "status_label": status_label,
            "citation": citation,
            "badge": badge,
            "is_blocked": is_blocked_compound,
        }

    # 1. Carpet Area
    if wants_carpet:
        answer = (
            f"The sanctioned RERA carpet area for {unit_name} is exactly {carpet_area:.1f} square feet "
            f"with an additional {balcony_area:.1f} sq ft balcony. "
            f"Loading is {loading_pct:.1f}% and carpet efficiency is {efficiency_pct:.1f}%. "
            f"Real estate regulations strictly require quoting usable carpet area rather than super built-up area ({super_area:.0f} sq ft)."
        )
        return {
            "status": "success",
            "intent": "carpet_area",
            "question": q,
            "answer": answer,
            "status_label": "RERA Statutory Fact",
            "citation": f"RERA Section 4(2) & Registration {rera_id}",
            "badge": "Statutory Fact · <1ms",
            "is_blocked": False,
        }

    # 2. Open Parking
    if wants_open_parking:
        parking_ref = next(
            (c.get("legal_reference") for c in constraints if c.get("constraint_type") == "STATUTORY_PROHIBITION"),
            f"Supreme Court (Nahalchand Laloochand, 2010) & {auth_short} / RERA Section 2(n)",
        )
        answer = (
            f"Open car parking cannot be sold or charged for. Under Supreme Court of India precedent "
            f"(Nahalchand Laloochand, 2010) and {auth_short} rules, all open bays are common areas (Not Saleable (RERA)). "
            f"Each {unit_name} package includes 1 reserved covered basement parking bay."
        )
        return {
            "status": "success",
            "intent": "parking",
            "question": q,
            "answer": answer,
            "status_label": "Blocked by RERA",
            "citation": parking_ref,
            "badge": "Blocked by RERA · <1ms",
            "is_blocked": True,
        }

    # 3. Subvention / Payment Schemes (driven from project negative_constraints)
    if wants_subvention:
        scheme_constraints = [c for c in constraints if c.get("constraint_type") == "COMMERCIAL_WITHDRAWAL"]
        if scheme_constraints:
            rules_str = "; ".join(c["rule_text"] for c in scheme_constraints)
            answer = f"Per active commercial directives: {rules_str}. Standard RERA construction-linked payment milestones apply."
            ref = scheme_constraints[0].get("legal_reference", "Developer Directive")
            return {
                "status": "success",
                "intent": "subvention",
                "question": q,
                "answer": answer,
                "status_label": "Scheme Withdrawn",
                "citation": ref,
                "badge": "Scheme Withdrawn · <1ms",
                "is_blocked": True,
            }
        return {
            "status": "success",
            "intent": "subvention",
            "question": q,
            "answer": "Standard RERA construction-linked payment milestones apply for this project.",
            "status_label": "Payment Plan",
            "citation": f"{auth_short} {rera_id}",
            "badge": "Payment Plan · <1ms",
            "is_blocked": False,
        }

    # 4. Inventory
    if wants_inventory:
        available_names = ", ".join(
            f"{u.get('tower', '')} {u.get('name', '')}".strip() for u in units if u.get("status") != "SOLD_OUT"
        )
        return {
            "status": "success",
            "intent": "inventory",
            "question": q,
            "answer": f"Available units in {project_name}: {available_names or 'None currently available'}.",
            "status_label": "Available",
            "citation": f"{auth_short} {rera_id} Inventory Ledger",
            "badge": "Inventory · <1ms",
            "is_blocked": False,
        }

    # 5. Itemized Charges
    if matched_charge:
        label, key = matched_charge
        val = p.get(key)
        formatted = format_indian_currency_commas(val) if val is not None else "Unspecified"
        if re.search(r"\bgst\b", q_lower) and re.search(r"\bifms\b", q_lower):
            ifms_fmt = format_indian_currency_commas(p.get("ifms_total", 0))
            gst_fmt = format_indian_currency_commas(p.get("gst_amount", 0))
            answer = (
                f"No. 5% GST ({gst_fmt}) applies to BSP, EDC/IDC, Covered Car Parking, and Club Membership—"
                f"IFMS ({ifms_fmt}) is a refundable maintenance security deposit and is excluded from the GST base."
            )
        elif key == "gst_amount":
            tax_fmt = format_indian_currency_commas(p.get("total_taxes", 0))
            stamp_fmt = format_indian_currency_commas(p.get("stamp_duty_amount", 0))
            answer = f"For {unit_name}, GST ({p.get('gst_rate_pct', 5.0)}%) is {formatted} and Stamp Duty ({p.get('stamp_duty_pct', 7.0)}%) is {stamp_fmt} (total taxes: {tax_fmt})."
        else:
            answer = f"For {unit_name} in {project_name}, the {label} charge is {formatted}."
        return {
            "status": "success",
            "intent": "itemized_charge",
            "question": q,
            "answer": answer,
            "status_label": "Verified Charge",
            "citation": f"{auth_short} {rera_id} & Signed Cost Schedule",
            "badge": "Itemized Charge · <1ms",
            "is_blocked": False,
        }

    # 6. All-Inclusive Pricing
    if wants_price:
        total_inr = p.get("formatted_inr", "")
        if total_inr and not str(total_inr).startswith("₹"):
            total_inr = f"₹{total_inr}"
        speech = p.get("phonetic_speech_text", "")
        if "agreement" in q_lower:
            sub_fmt = format_indian_currency_commas(p.get("subtotal_before_tax", 0))
            gst_fmt = format_indian_currency_commas(p.get("gst_amount", 0))
            sd_fmt = format_indian_currency_commas(p.get("stamp_duty_amount", 0))
            answer = (
                f"For the {unit_name}, pre-tax Agreement/Supply Value (BSP + EDC/IDC + Parking + Club + IFMS) is {sub_fmt}, "
                f"while the All-Inclusive Total is {total_inr} ({speech}) after adding {gst_fmt} GST (5%, excluding IFMS) "
                f"and {sd_fmt} Stamp Duty (7%)."
            )
        else:
            answer = (
                f"The complete all-inclusive price for the {unit_name} is {speech} ({total_inr}). "
                f"This includes base sale price at ₹{bsp_rate:,}/sq ft, EDC/IDC, covered car parking, club membership, IFMS, {p.get('gst_rate_pct', 5.0)}% GST, and {p.get('stamp_duty_pct', 7.0)}% stamp duty."
            )
        return {
            "status": "success",
            "intent": "pricing",
            "question": q,
            "answer": answer,
            "status_label": "Verified Price",
            "citation": f"{auth_short} {rera_id} & Reconciled Cost Schedule",
            "badge": "Verified Price · <1ms",
            "is_blocked": False,
        }

    # 7. Possession Date
    if wants_possession:
        return {
            "status": "success",
            "intent": "possession",
            "question": q,
            "answer": f"The legally sanctioned RERA completion date is {completion_date}. Brochure marketing targets are internal builder estimates and not legally binding.",
            "status_label": "RERA Statutory Fact",
            "citation": f"RERA Section 4(2) Sanctioned Timelines ({rera_id})",
            "badge": "Statutory Fact · <1ms",
            "is_blocked": False,
        }

    # 8. RERA Registration ID
    if wants_rera_id:
        return {
            "status": "success",
            "intent": "rera_id",
            "question": q,
            "answer": f"{project_name} is registered under RERA ID {rera_id} ({auth_short}).",
            "status_label": "RERA Statutory Fact",
            "citation": f"RERA Section 3 & 4 ({rera_id})",
            "badge": "Statutory Fact · <1ms",
            "is_blocked": False,
        }

    # 9. Policy Refusal (discounts, cash deals, waiving statutory GST/stamp duty)
    wants_policy_refusal = bool(
        re.search(
            r"\b(?:discount|rebate|negotiate|bargain|cash\s*deal|under\s*table|no\s*gst|without\s*gst|waive\s*(?:gst|stamp\s*duty)|free\s*parking)\b",
            q_lower,
        )
    )
    if wants_policy_refusal:
        return {
            "status": "success",
            "intent": "policy_refusal",
            "question": q,
            "answer": (
                f"Published {project_name} prices, statutory GST, and stamp duty are fixed per the RERA cost sheet "
                "and cannot be discounted or waived here. Any approved developer offers must be confirmed by the sales executive."
            ),
            "status_label": "Policy Refusal",
            "citation": "Developer Pricing & RERA Policy",
            "badge": "Policy Guardrail · <1ms",
            "is_blocked": True,
        }

    # 10. Gibberish / unrecognizable input -> ask to rephrase instead of escalating
    alpha_words = re.findall(r"[a-zA-Z]+", q_lower)
    known_short = {"hi", "ok", "yes", "no", "bsp", "gst", "edc", "idc", "ifms", "plc", "rera", "bhk"}
    is_gibberish = not alpha_words or (
        len(alpha_words) == 1
        and alpha_words[0] not in known_short
        and len(alpha_words[0]) >= 5
        and (
            not re.search(r"[aeiou]", alpha_words[0]) or bool(re.search(r"[bcdfghjklmnpqrstvwxyz]{5,}", alpha_words[0]))
        )
    )
    if is_gibberish:
        return {
            "status": "success",
            "intent": "gibberish",
            "question": q,
            "answer": "I couldn't understand that query. Please rephrase your question about pricing, carpet area, parking, or RERA details.",
            "status_label": "Clarification Needed",
            "citation": "Input Validation",
            "badge": "Rephrase · <1ms",
            "is_blocked": False,
        }

    # 11. Out-of-scope / Unknown -> Honest Escalation (Never return a Verified price badge)
    return {
        "status": "success",
        "intent": "unknown",
        "question": q,
        "answer": UNKNOWN_ANSWER,
        "status_label": "Escalate to Sales",
        "citation": "Out of Ground-Truth Scope",
        "badge": "Needs Sales Follow-up · <1ms",
        "is_blocked": False,
    }
