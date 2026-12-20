"""In-Memory Safe File Parser for Real Estate Collateral (.csv, .txt, .pdf).

Safety & Security Constraints:
1. In-memory parsing only via io.BytesIO (never writes untrusted files to disk).
2. Hard 2 MB file size cap (rejects with ERR_FILE_TOO_LARGE).
3. Magic byte check for PDF (%PDF-) to prevent polyglot attacks.
4. Scanned PDF detection (< 50 extracted characters) returning ERR_PDF_NO_TEXT.
5. Strict CSV header & rate validation; applies all cost-sheet categories.
"""

import csv
import io
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from backend.whatsapp_extractor import extract_whatsapp_delta

MAX_FILE_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB
ALLOWED_EXTENSIONS = {".pdf", ".csv", ".txt"}
VALID_CSV_CATEGORIES = {"BSP", "EDC_IDC", "CLUB", "PARKING", "IFMS", "GST", "STAMP_DUTY"}


class FileParseError(Exception):
    def __init__(self, error_code: str, message: str, status_code: int = 400):
        self.error_code = error_code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def parse_uploaded_file(
    filename: str,
    file_bytes: bytes,
    project_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parses in-memory file bytes and extracts collateral data safely."""
    if len(file_bytes) > MAX_FILE_SIZE_BYTES:
        raise FileParseError(
            error_code="ERR_FILE_TOO_LARGE",
            message=f"File size ({len(file_bytes) / (1024 * 1024):.2f} MB) exceeds maximum limit of 2 MB.",
            status_code=413,
        )

    if not file_bytes or not file_bytes.strip():
        raise FileParseError(
            error_code="ERR_EMPTY_FILE",
            message="Uploaded file is empty.",
            status_code=400,
        )

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise FileParseError(
            error_code="ERR_UNSUPPORTED_FILE_TYPE",
            message=f"File extension '{ext}' is not supported. Upload a .csv, .txt, or digital .pdf file.",
            status_code=400,
        )

    extracted_text = ""
    extractor_used = "safe_parser"
    cost_sheet_overrides: dict[str, Decimal] = {}

    if ext == ".pdf":
        if not file_bytes.startswith(b"%PDF-"):
            raise FileParseError(
                error_code="ERR_CORRUPT_PDF",
                message="File appears to be a corrupt PDF or lacks valid PDF header bytes.",
                status_code=400,
            )
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            pages_text = [t for page in reader.pages if (t := page.extract_text())]
            extracted_text = "\n".join(pages_text).strip()
            extractor_used = "pypdf_extractor"
        except Exception as e:
            raise FileParseError(
                error_code="ERR_PDF_READ_FAILED",
                message=f"Could not read PDF structure: {e!s}",
                status_code=400,
            )

        if len(extracted_text) < 50:
            raise FileParseError(
                error_code="ERR_PDF_NO_TEXT",
                message="This PDF is a scanned image with no readable text layer. Upload a digital PDF/CSV or paste update text.",
                status_code=422,
            )

    elif ext == ".csv":
        extractor_used = "csv_parser"
        try:
            csv_str = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            csv_str = file_bytes.decode("latin-1")

        csv_reader = csv.DictReader(io.StringIO(csv_str))
        fieldnames = set(csv_reader.fieldnames or [])
        if "Category" not in fieldnames or "Rate_INR" not in fieldnames:
            raise FileParseError(
                error_code="ERR_INVALID_CSV_HEADERS",
                message="CSV must contain 'Category' and 'Rate_INR' columns.",
                status_code=400,
            )

        extracted_lines = []
        for row in csv_reader:
            cat = (row.get("Category") or "").strip().upper()
            rate_raw = (row.get("Rate_INR") or "").strip()
            if not cat and not rate_raw:
                continue
            if cat not in VALID_CSV_CATEGORIES:
                raise FileParseError(
                    error_code="ERR_INVALID_CSV_CATEGORY",
                    message=f"Unsupported cost sheet category '{cat}'.",
                    status_code=422,
                )
            try:
                rate_dec = Decimal(rate_raw.replace(",", ""))
            except InvalidOperation:
                raise FileParseError(
                    error_code="ERR_INVALID_PRICE_RANGE",
                    message=f"Invalid numeric rate '{rate_raw}' for {cat}.",
                    status_code=422,
                )
            if cat == "BSP" and (rate_dec < Decimal(1000) or rate_dec > Decimal(200000)):
                raise FileParseError(
                    error_code="ERR_INVALID_PRICE_RANGE",
                    message=f"BSP rate ₹{rate_dec}/sq ft is outside valid range (₹1,000–₹2,00,000).",
                    status_code=422,
                )
            if rate_dec < 0:
                raise FileParseError(
                    error_code="ERR_INVALID_PRICE_RANGE",
                    message=f"Negative rate '{rate_dec}' for {cat} is not allowed.",
                    status_code=422,
                )
            cost_sheet_overrides[cat] = rate_dec
            extracted_lines.append(f"{cat}: {rate_dec}")

        if not cost_sheet_overrides:
            raise FileParseError(
                error_code="ERR_EMPTY_CSV_DATA",
                message="CSV contains headers but no valid cost sheet rows.",
                status_code=400,
            )
        extracted_text = "\n".join(extracted_lines)

    elif ext == ".txt":
        extractor_used = "text_parser"
        try:
            extracted_text = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            extracted_text = file_bytes.decode("latin-1")

    # Project baseline context (no hardcoded Sector 79 values)
    units = (project_data or {}).get("units", [])
    primary_unit: dict[str, Any] = next(
        (u for u in units if "3bhk" in u.get("name", "").lower()), units[0] if units else {}
    )
    primary_carpet = float(primary_unit.get("carpet_area_sqft", 0.0))
    primary_pricing = primary_unit.get("pricing", {})
    prior_bsp = int((project_data or {}).get("active_bsp_rate_sqft", 0))
    sanctioned_date = (project_data or {}).get("sanctioned_completion_date", "")

    delta = extract_whatsapp_delta(extracted_text) if ext != ".csv" else None

    extracted_fields: list[dict[str, Any]] = []
    accepted_changes: list[str] = []
    blocked_changes: list[str] = []

    if ext == ".csv":
        prior_super = Decimal(str(primary_unit.get("super_area_sqft", 1))) or Decimal(1)
        current_map = {
            "BSP": Decimal(str(prior_bsp)) if prior_bsp else None,
            "CLUB": Decimal(str(primary_pricing["club_total"]))
            if primary_pricing.get("club_total") is not None
            else None,
            "PARKING": Decimal(str(primary_pricing["car_parking_total"]))
            if primary_pricing.get("car_parking_total") is not None
            else None,
            "EDC_IDC": (Decimal(str(primary_pricing["edc_idc_total"])) / prior_super).quantize(Decimal(1))
            if primary_pricing.get("edc_idc_total") is not None
            else None,
            "IFMS": (Decimal(str(primary_pricing["ifms_total"])) / prior_super).quantize(Decimal(1))
            if primary_pricing.get("ifms_total") is not None
            else None,
            "GST": Decimal(str(primary_pricing["gst_rate_pct"]))
            if primary_pricing.get("gst_rate_pct") is not None
            else None,
            "STAMP_DUTY": Decimal(str(primary_pricing["stamp_duty_pct"]))
            if primary_pricing.get("stamp_duty_pct") is not None
            else None,
        }
        for cat, new_val in cost_sheet_overrides.items():
            old_val = current_map.get(cat)
            changed = (old_val is None) or (new_val != old_val)
            extracted_fields.append(
                {
                    "field": cat,
                    "source_value": f"{new_val}% " if cat in ("GST", "STAMP_DUTY") else f"₹{int(new_val):,}",
                    "tier": "Signed Cost Sheet",
                    "status": "ACCEPTED",
                    "reason": "Applied from validated cost sheet row." if changed else "Matches current stored value.",
                }
            )
            if changed:
                if cat == "BSP":
                    accepted_changes.append(f"Base Sale Price updated to ₹{int(new_val):,}/sq ft")
                else:
                    accepted_changes.append(f"{cat} updated to {new_val}")
    else:
        if delta and delta.bsp_rate and delta.bsp_rate != prior_bsp:
            extracted_fields.append(
                {
                    "field": "Base Sale Price (BSP)",
                    "source_value": f"₹{delta.bsp_rate:,}/sq ft",
                    "tier": "Commercial Directive",
                    "status": "ACCEPTED",
                    "reason": "Commercial rate update applied to live price card.",
                }
            )
            accepted_changes.append(f"Base Sale Price updated to ₹{delta.bsp_rate:,}/sq ft")

        # Check super area claim against project's actual primary_carpet
        super_match = re.search(r"(\d{3,5})\s*sq\s*ft", extracted_text, re.IGNORECASE)
        if super_match and primary_carpet > 0 and int(super_match.group(1)) > int(primary_carpet):
            claimed_super = super_match.group(1)
            extracted_fields.append(
                {
                    "field": "Marketed Area Claim",
                    "source_value": f"{claimed_super} sq ft Super Area",
                    "tier": "Brochure Claim",
                    "status": "BLOCKED_BY_RERA",
                    "reason": f"RERA Section 4(2) strictly mandates transacting on sanctioned carpet area ({primary_carpet:.1f} sq ft).",
                }
            )
            blocked_changes.append(f"Marketed super area claim ({claimed_super} sq ft) overruled by RERA carpet area.")

        if re.search(r"open\s+(?:car\s+)?parking", extracted_text, re.IGNORECASE):
            extracted_fields.append(
                {
                    "field": "Open Parking Offer",
                    "source_value": "Marketed for sale / booking",
                    "tier": "Brochure Claim",
                    "status": "BLOCKED_BY_RERA",
                    "reason": "Supreme Court (Nahalchand Laloochand, 2010) & RERA Section 2(n) prohibit sale of open bays.",
                }
            )
            blocked_changes.append(
                "Open parking marketing offer blocked by Nahalchand Laloochand (2010) & RERA Section 2(n)."
            )

        # Match actual Diwali handover promises, not any occurrence of "2026"
        diwali_match = re.search(r"(diwali\s+20[2-3][0-9])", extracted_text, re.IGNORECASE)
        if diwali_match and sanctioned_date:
            claimed_date = diwali_match.group(1)
            extracted_fields.append(
                {
                    "field": "Promised Handover Date",
                    "source_value": claimed_date,
                    "tier": "Brochure Claim",
                    "status": "BLOCKED_BY_RERA",
                    "reason": f"RERA sanctioned completion date ({sanctioned_date}) legally overrides marketing targets.",
                }
            )
            blocked_changes.append(
                f"Marketing handover promise ({claimed_date}) overruled by RERA statutory completion date."
            )

        if delta and delta.sold_out_inventory:
            for u in delta.sold_out_inventory:
                desc = f"{u.tower or ''} {u.typology or ''}".strip()
                extracted_fields.append(
                    {
                        "field": "Inventory Availability",
                        "source_value": f"{desc} 100% Sold Out",
                        "tier": "Commercial Directive",
                        "status": "ACCEPTED",
                        "reason": "RERA Section 12 prohibits booking exhausted inventory.",
                    }
                )
                accepted_changes.append(f"{desc} marked SOLD OUT.")

    return {
        "filename": filename,
        "file_type": ext,
        "size_bytes": len(file_bytes),
        "extractor_used": extractor_used,
        "extracted_text_preview": extracted_text[:300] + ("..." if len(extracted_text) > 300 else ""),
        "extracted_fields": extracted_fields,
        "accepted_changes": accepted_changes,
        "blocked_changes": blocked_changes,
        "cost_sheet_overrides": cost_sheet_overrides,
        "delta": delta,
        "raw_text": extracted_text,
    }
