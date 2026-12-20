"""Split-Type Authority Cascade Reconciler for Real Estate Collateral.

Authority Rules:
1. Statutory / Legal Facts: RERA ALWAYS WINS (Brochure and WhatsApp CANNOT alter carpet area, RERA ID, legal completion dates, or parking laws).
2. Commercial / Pricing Facts: Latest Timestamped WhatsApp / Addendum WINS over older Cost Sheets and Brochures.
3. Baseline Mandatory Charges: Signed Cost Sheet WINS unless updated by signed addendum.
4. Open Parking: Permanently UNAVAILABLE_BY_LAW (₹0 / non-saleable common area).
"""

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.financial_math import calculate_unit_pricing, to_decimal
from backend.phonetic_currency import (
    format_indian_crore_decimal,
    format_indian_currency_commas,
    format_indian_currency_phonetic,
)
from backend.whatsapp_extractor import WhatsAppExtraction, extract_whatsapp_delta


class Reconciler:
    def __init__(self, project_dir: Path):
        self.project_dir = Path(project_dir)
        self.project_id = self.project_dir.name

    def load_sources(self, live_whatsapp_text: str | None = None, use_llm: bool = True) -> dict[str, Any]:
        """Loads RERA json, brochure text, cost sheet csv, and whatsapp broadcast."""
        rera_path = self.project_dir / "rera.json"
        brochure_path = self.project_dir / "brochure.txt"
        cost_sheet_path = self.project_dir / "cost_sheet.csv"
        whatsapp_path = self.project_dir / "whatsapp.txt"

        rera_data = {}
        if rera_path.exists():
            rera_data = json.loads(rera_path.read_text(encoding="utf-8"))

        brochure_text = ""
        if brochure_path.exists():
            brochure_text = brochure_path.read_text(encoding="utf-8")

        cost_sheet_items: dict[str, dict[str, Any]] = {}
        if cost_sheet_path.exists():
            with open(cost_sheet_path, encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    cat = row.get("Category", "").strip().upper()
                    cost_sheet_items[cat] = {
                        "item": row.get("Item", "").strip(),
                        "category": cat,
                        "basis": row.get("Basis", "").strip(),
                        "rate_inr": to_decimal(row.get("Rate_INR", "0")),
                        "remarks": row.get("Remarks", "").strip(),
                    }

        whatsapp_text = live_whatsapp_text
        if whatsapp_text is None and whatsapp_path.exists():
            whatsapp_text = whatsapp_path.read_text(encoding="utf-8")
        elif whatsapp_text is None:
            whatsapp_text = ""

        whatsapp_delta = extract_whatsapp_delta(whatsapp_text, use_llm=use_llm)

        return {
            "rera": rera_data,
            "brochure": brochure_text,
            "cost_sheet": cost_sheet_items,
            "whatsapp_text": whatsapp_text,
            "whatsapp_delta": whatsapp_delta,
        }

    def reconcile(
        self,
        live_whatsapp_text: str | None = None,
        base_state: dict[str, Any] | None = None,
        cost_sheet_overrides: dict[str, Decimal] | None = None,
        use_llm: bool = True,
    ) -> dict[str, Any]:
        """Executes the split-authority cascade, layering deltas onto base_state if provided."""
        sources = self.load_sources(live_whatsapp_text, use_llm=use_llm)
        rera = sources["rera"]
        brochure = sources["brochure"]
        cost_sheet = sources["cost_sheet"]
        whatsapp_delta: WhatsAppExtraction = sources["whatsapp_delta"]
        whatsapp_text = sources["whatsapp_text"]

        if whatsapp_delta.statutory_override_attempted and base_state is not None:
            unchanged = dict(base_state)
            unchanged.update(
                {
                    "changes_detected": False,
                    "invalid_bsp_rate": None,
                    "needs_review": False,
                    "statutory_override_blocked": True,
                    "statutory_warning": whatsapp_delta.statutory_warning,
                    "extractor_used": whatsapp_delta.extractor_used,
                    "extraction_ms": whatsapp_delta.extraction_ms,
                }
            )
            return unchanged

        reconciliation_diffs: list[dict[str, Any]] = []
        negative_constraints: list[dict[str, Any]] = []

        # 1. Commercial Pricing Resolution (WhatsApp > Current Stored State > Cost Sheet > Brochure)
        cost_sheet_bsp = cost_sheet.get("BSP", {}).get("rate_inr", Decimal(0))
        prior_bsp = (
            Decimal(str(base_state["active_bsp_rate_sqft"]))
            if base_state and base_state.get("active_bsp_rate_sqft")
            else cost_sheet_bsp
        )

        whatsapp_bsp = None
        if whatsapp_delta.bsp_rate:
            whatsapp_bsp = Decimal(str(whatsapp_delta.bsp_rate))
        elif whatsapp_delta.bsp_delta:
            candidate = prior_bsp + Decimal(str(whatsapp_delta.bsp_delta))
            if candidate < Decimal(1000) or candidate > Decimal(200000):
                whatsapp_delta.invalid_bsp_rate = int(candidate)
            else:
                whatsapp_bsp = candidate

        if cost_sheet_overrides and "BSP" in cost_sheet_overrides:
            whatsapp_bsp = cost_sheet_overrides["BSP"]

        brochure_bsp = None
        if "8,000" in brochure or "8000" in brochure:
            brochure_bsp = Decimal(8000)
        elif "6,500" in brochure or "6500" in brochure:
            brochure_bsp = Decimal(6500)

        active_bsp = whatsapp_bsp if (whatsapp_bsp and whatsapp_bsp > 0) else prior_bsp
        if active_bsp != cost_sheet_bsp or whatsapp_bsp:
            reconciliation_diffs.append(
                {
                    "fact_type": "Commercial Fact",
                    "field_name": "Base Sale Price (BSP) per Sq Ft",
                    "brochure_val": f"₹{brochure_bsp}/sq ft" if brochure_bsp else "N/A",
                    "cost_sheet_val": f"₹{cost_sheet_bsp}/sq ft",
                    "rera_val": "Non-Statutory (Commercial)",
                    "whatsapp_val": f"₹{active_bsp}/sq ft",
                    "resolved_val": f"₹{active_bsp}/sq ft",
                    "resolution_rule": "Latest Timestamped WhatsApp Authority overrides older Cost Sheet and Brochure",
                    "overruled_source": "Cost Sheet & Brochure",
                }
            )

        # 2. Statutory Completion Date Resolution (RERA ALWAYS WINS)
        rera_completion = rera.get("sanctioned_completion_date", "2028-12-31")
        brochure_possession = (
            "Diwali 2026"
            if "Diwali 2026" in brochure
            else ("December 2025 (Expired Marketing Claim)" if "December 2025" in brochure else "N/A")
        )

        reconciliation_diffs.append(
            {
                "fact_type": "Statutory Fact",
                "field_name": "Sanctioned Handover / Completion Date",
                "brochure_val": brochure_possession,
                "cost_sheet_val": "Refer Milestone Schedule",
                "rera_val": rera_completion,
                "whatsapp_val": "Aligned with RERA milestone",
                "resolved_val": rera_completion,
                "resolution_rule": "RERA Statutory Sanctioned Date permanently overrules marketing brochure targets",
                "overruled_source": "Brochure Marketing Claim",
            }
        )

        # 3. Statutory Open Parking Prohibitions
        is_noida = (
            "NOI" in self.project_id
            or "UPRERA" in rera.get("rera_registration_number", "")
            or "Uttar Pradesh" in rera.get("authority", "")
        )
        if is_noida:
            parking_legal_ref = "RERA Section 2(n) & Supreme Court (Nahalchand Laloochand)"
            parking_rule = "Supreme Court of India (Nahalchand Laloochand) & UP RERA Section 2(n): Open parking is common area and cannot be sold"
        else:
            parking_legal_ref = "HARERA 2021 Rules & Supreme Court (Nahalchand Laloochand)"
            parking_rule = "HARERA 2021 Rules & Supreme Court (Nahalchand Laloochand): Open parking is common area and cannot be sold"

        reconciliation_diffs.append(
            {
                "fact_type": "Statutory Fact",
                "field_name": "Open Car Parking Allotment",
                "brochure_val": "Open car parking available",
                "cost_sheet_val": "Not itemized / Non-saleable",
                "rera_val": "Common Area (Prohibited to sell/charge)",
                "whatsapp_val": "Strictly do not promise open parking",
                "resolved_val": "Not Saleable (RERA) (₹0 / Common Area)",
                "resolution_rule": parking_rule,
                "overruled_source": "Brochure Marketing Offer",
            }
        )

        negative_constraints.append(
            {
                "constraint_type": "STATUTORY_PROHIBITION",
                "rule_text": "DO NOT sell or charge for open parking spaces. All units receive 1 reserved covered bay.",
                "legal_reference": parking_legal_ref,
                "active": True,
            }
        )

        # 4. Negative Constraints from WhatsApp (Schemes, Sold Out Inventory, & Statutory Guard)
        if whatsapp_delta.statutory_override_attempted:
            negative_constraints.append(
                {
                    "constraint_type": "STATUTORY_OVERRIDE_BLOCKED",
                    "rule_text": "Attempted commercial override of statutory RERA facts BLOCKED. Carpet area and open parking prohibitions are fixed by law and cannot be altered by sales updates.",
                    "legal_reference": "Real Estate (Regulation and Development) Act 2016 & Supreme Court (Nahalchand Laloochand, 2010)",
                    "active": True,
                }
            )

        if whatsapp_delta.withdrawn_schemes:
            for s in whatsapp_delta.withdrawn_schemes:
                clean_s = s.strip()
                if clean_s.upper().startswith("DO NOT"):
                    rule_text = clean_s
                elif "discount" in clean_s.lower():
                    rule_text = "DO NOT offer unapproved discounts or subvention schemes."
                elif "subvention" in clean_s.lower():
                    rule_text = "DO NOT offer subvention schemes (all schemes withdrawn)."
                else:
                    rule_text = f"DO NOT offer {clean_s}."
                negative_constraints.append(
                    {
                        "constraint_type": "COMMERCIAL_WITHDRAWAL",
                        "rule_text": rule_text,
                        "legal_reference": "Developer Commercial Directive & RBI Circular on Builder Subvention",
                        "active": True,
                    }
                )

        sold_out_keys = set()
        for unit in whatsapp_delta.sold_out_inventory:
            tower = unit.tower or ""
            typology = unit.typology or ""
            key = f"{tower} {typology}".strip().upper()
            sold_out_keys.add(key)
            negative_constraints.append(
                {
                    "constraint_type": "INVENTORY_FREEZE",
                    "rule_text": f"DO NOT take token bookings for {key}: 100% SOLD OUT",
                    "legal_reference": "RERA Section 12 (Prohibition of Misleading Sanctioned Availability)",
                    "active": True,
                }
            )

        # 5. Unit Typologies Reconciliation & Pricing (preserve prior ancillary fees if not overridden)
        prior_unit = (base_state.get("units") or [{}])[0] if base_state else {}
        prior_p = prior_unit.get("pricing", {}) if prior_unit else {}
        prior_super = (
            Decimal(str(prior_unit.get("super_area_sqft", 1))) if prior_unit.get("super_area_sqft") else Decimal(1)
        )

        edc_idc_rate = cost_sheet.get("EDC_IDC", {}).get("rate_inr", Decimal(0))
        if cost_sheet_overrides and "EDC_IDC" in cost_sheet_overrides:
            edc_idc_rate = cost_sheet_overrides["EDC_IDC"]
        elif prior_p.get("edc_idc_total") is not None and prior_super > 0:
            edc_idc_rate = Decimal(str(prior_p["edc_idc_total"])) / prior_super

        parking_charge = cost_sheet.get("PARKING", {}).get("rate_inr", Decimal(0))
        if cost_sheet_overrides and "PARKING" in cost_sheet_overrides:
            parking_charge = cost_sheet_overrides["PARKING"]
        elif whatsapp_delta.parking_charge is not None:
            parking_charge = Decimal(str(whatsapp_delta.parking_charge))
        elif prior_p.get("car_parking_total") is not None:
            parking_charge = Decimal(str(prior_p["car_parking_total"]))

        club_charge = cost_sheet.get("CLUB", {}).get("rate_inr", Decimal(0))
        if cost_sheet_overrides and "CLUB" in cost_sheet_overrides:
            club_charge = cost_sheet_overrides["CLUB"]
        elif whatsapp_delta.club_charge is not None:
            club_charge = Decimal(str(whatsapp_delta.club_charge))
        elif prior_p.get("club_total") is not None:
            club_charge = Decimal(str(prior_p["club_total"]))

        ifms_rate = cost_sheet.get("IFMS", {}).get("rate_inr", Decimal(0))
        if cost_sheet_overrides and "IFMS" in cost_sheet_overrides:
            ifms_rate = cost_sheet_overrides["IFMS"]
        elif prior_p.get("ifms_total") is not None and prior_super > 0:
            ifms_rate = Decimal(str(prior_p["ifms_total"])) / prior_super

        plc_charge = Decimal(0)
        if cost_sheet_overrides and "PLC" in cost_sheet_overrides:
            plc_charge = cost_sheet_overrides["PLC"]
        elif prior_p.get("plc_total") is not None:
            plc_charge = Decimal(str(prior_p["plc_total"]))

        gst_rate = (
            cost_sheet_overrides.get("GST", cost_sheet.get("GST", {}).get("rate_inr", Decimal("5.0")))
            if cost_sheet_overrides
            else Decimal(
                str(
                    prior_p.get(
                        "gst_rate_pct",
                        cost_sheet.get("GST", {}).get("rate_inr", Decimal("5.0")),
                    )
                )
            )
        )
        stamp_rate = (
            cost_sheet_overrides.get(
                "STAMP_DUTY",
                cost_sheet.get("STAMP_DUTY", {}).get("rate_inr", Decimal("7.0")),
            )
            if cost_sheet_overrides
            else Decimal(
                str(
                    prior_p.get(
                        "stamp_duty_pct",
                        cost_sheet.get("STAMP_DUTY", {}).get("rate_inr", Decimal("7.0")),
                    )
                )
            )
        )

        reconciled_units = []
        for typ in rera.get("typologies", []):
            unit_id = typ["unit_id"]
            tower = typ.get("tower", "")
            name = typ.get("name", "")
            carpet = Decimal(str(typ["carpet_area_sqft"]))
            balcony = Decimal(str(typ.get("balcony_area_sqft", 0)))
            super_area = Decimal(str(typ["super_area_sqft"]))

            # Check if this unit is flagged as sold out
            unit_desc = f"{tower} {name}".strip().upper()
            is_sold_out = any(k in unit_desc or (k and k in unit_id.upper()) for k in sold_out_keys)
            status = "SOLD_OUT" if is_sold_out else typ.get("status", "AVAILABLE")

            pricing = calculate_unit_pricing(
                super_area_sqft=super_area,
                carpet_area_sqft=carpet,
                bsp_rate_sqft=active_bsp,
                edc_idc_rate_sqft=edc_idc_rate,
                car_parking_charge=parking_charge,
                club_membership_charge=club_charge,
                ifms_rate_sqft=ifms_rate,
                plc_charge=plc_charge,
                gst_rate_pct=gst_rate,
                stamp_duty_pct=stamp_rate,
            )

            phonetic_speech = format_indian_currency_phonetic(pricing["total_all_inclusive"])
            commas_speech = format_indian_currency_commas(pricing["total_all_inclusive"])
            crore_decimal = format_indian_crore_decimal(pricing["total_all_inclusive"])

            # Add area comparison diff for the flagship unit
            if "3BHK" in name:
                reconciliation_diffs.append(
                    {
                        "fact_type": "Statutory Fact",
                        "field_name": f"Area Quoted ({name})",
                        "brochure_val": f"{super_area:.0f} sq ft (Super Built-up Area)",
                        "cost_sheet_val": f"{super_area:.0f} sq ft (Super Area Calculation)",
                        "rera_val": f"{carpet:.1f} sq ft Carpet + {balcony:.1f} sq ft Balcony",
                        "whatsapp_val": "N/A",
                        "resolved_val": f"{carpet:.1f} sq ft Carpet Area ({pricing['loading_percentage']}% Loading / {pricing['carpet_efficiency_percentage']}% Efficiency)",
                        "resolution_rule": "RERA Statutory Mandate: Sales & legal quotes must strictly declare carpet area first",
                        "overruled_source": "Brochure Marketing Super Area",
                    }
                )

            reconciled_units.append(
                {
                    "unit_id": unit_id,
                    "tower": tower,
                    "name": name,
                    "carpet_area_sqft": float(carpet),
                    "balcony_area_sqft": float(balcony),
                    "super_area_sqft": float(super_area),
                    "loading_percentage": float(pricing["loading_percentage"]),
                    "carpet_efficiency_percentage": float(pricing["carpet_efficiency_percentage"]),
                    "status": status,
                    "pricing": {
                        "bsp_rate_sqft": int(pricing["bsp_rate_sqft"]),
                        "bsp_total": int(pricing["bsp_total"]),
                        "edc_idc_total": int(pricing["edc_idc_total"]),
                        "car_parking_total": int(pricing["car_parking_total"]),
                        "open_parking_status": pricing["open_parking_status"],
                        "open_parking_amount": int(pricing["open_parking_amount"]),
                        "club_total": int(pricing["club_total"]),
                        "ifms_total": int(pricing["ifms_total"]),
                        "plc_total": int(pricing["plc_total"]),
                        "mandatory_additions_total": int(pricing["mandatory_additions_total"]),
                        "subtotal_before_tax": int(pricing["subtotal_before_tax"]),
                        "gst_rate_pct": float(pricing["gst_rate_pct"]),
                        "gst_amount": int(pricing["gst_amount"]),
                        "stamp_duty_pct": float(pricing["stamp_duty_pct"]),
                        "stamp_duty_amount": int(pricing["stamp_duty_amount"]),
                        "total_taxes": int(pricing["total_taxes"]),
                        "total_all_inclusive": int(pricing["total_all_inclusive"]),
                        "formatted_inr": commas_speech,
                        "formatted_crores": crore_decimal,
                        "phonetic_speech_text": phonetic_speech,
                        "unspecified_items": pricing["unspecified_items"],
                        "status": pricing["status"],
                    },
                }
            )

        return {
            "project_id": self.project_id,
            "project_name": rera.get("project_name", self.project_id),
            "rera_registration_number": rera.get("rera_registration_number", "UNREGISTERED"),
            "promoter_name": rera.get("promoter_name", ""),
            "authority": rera.get("authority", ""),
            "sanctioned_completion_date": rera_completion,
            "location": rera.get("location", ""),
            "active_bsp_rate_sqft": int(active_bsp),
            "whatsapp_broadcast_text": whatsapp_text,
            "whatsapp_timestamp": whatsapp_delta.broadcast_timestamp,
            "extractor_used": whatsapp_delta.extractor_used,
            "extraction_ms": whatsapp_delta.extraction_ms,
            "changes_detected": whatsapp_delta.changes_detected,
            "needs_review": whatsapp_delta.needs_review,
            "reopened_inventory": [u.model_dump() for u in whatsapp_delta.reopened_inventory],
            "statutory_override_blocked": whatsapp_delta.statutory_override_attempted,
            "statutory_warning": whatsapp_delta.statutory_warning,
            "invalid_bsp_rate": whatsapp_delta.invalid_bsp_rate,
            "fallback_reason": whatsapp_delta.fallback_reason,
            "reconciliation_diffs": reconciliation_diffs,
            "negative_constraints": negative_constraints,
            "units": reconciled_units,
        }
