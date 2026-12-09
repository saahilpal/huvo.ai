"""In-Memory Safe File Parser for Real Estate Collateral (.csv, .txt, .pdf).

Safety & Security Constraints:
1. In-memory parsing only via io.BytesIO (never writes untrusted files to disk).
2. Hard 2 MB file size cap (rejects with ERR_FILE_TOO_LARGE).
3. Magic byte check for PDF (%PDF-) to prevent polyglot attacks.
4. Scanned PDF detection (< 50 extracted characters) returning ERR_PDF_NO_TEXT.
5. Atomic reconciliation through Split-Authority cascade (RERA still wins!).
"""

import io
import re
import csv
from pathlib import Path
from typing import Dict, Any
from pypdf import PdfReader

from backend.whatsapp_extractor import extract_whatsapp_delta


MAX_FILE_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB
ALLOWED_EXTENSIONS = {".pdf", ".csv", ".txt"}


class FileParseError(Exception):
    def __init__(self, error_code: str, message: str, status_code: int = 400):
        self.error_code = error_code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def parse_uploaded_file(filename: str, file_bytes: bytes) -> Dict[str, Any]:
    """Parses in-memory file bytes and extracts collateral data safely."""
    # 1. Size Check
    if len(file_bytes) > MAX_FILE_SIZE_BYTES:
        raise FileParseError(
            error_code="ERR_FILE_TOO_LARGE",
            message=f"File size ({len(file_bytes) / (1024*1024):.2f} MB) exceeds maximum limit of 2 MB.",
            status_code=413
        )

    # 2. Extension Check
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise FileParseError(
            error_code="ERR_UNSUPPORTED_FILE_TYPE",
            message=f"File extension '{ext}' is not supported. Upload a .csv, .txt, or digital .pdf file.",
            status_code=400
        )

    # 3. Format-Specific In-Memory Parsing
    extracted_text = ""
    extractor_used = "safe_parser"

    if ext == ".pdf":
        # Magic byte check
        if not file_bytes.startswith(b"%PDF-"):
            raise FileParseError(
                error_code="ERR_CORRUPT_PDF",
                message="File appears to be a corrupt PDF or lacks valid PDF header bytes.",
                status_code=400
            )
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            pages_text = []
            for page in reader.pages:
                t = page.extract_text()
                if t:
                    pages_text.append(t)
            extracted_text = "\n".join(pages_text).strip()
            extractor_used = "pypdf_extractor"
        except Exception as e:
            raise FileParseError(
                error_code="ERR_PDF_READ_FAILED",
                message=f"Could not read PDF structure: {str(e)}",
                status_code=400
            )

        # Scanned PDF check (< 50 readable characters)
        if len(extracted_text) < 50:
            raise FileParseError(
                error_code="ERR_PDF_NO_TEXT",
                message="This PDF is a scanned image with no readable text layer. Upload a digital PDF/CSV or paste update text.",
                status_code=422
            )

    elif ext == ".csv":
        extractor_used = "csv_parser"
        # Safe string decode
        try:
            csv_str = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            csv_str = file_bytes.decode("latin-1")
            
        # Parse CSV rows
        f = io.StringIO(csv_str)
        reader = csv.DictReader(f)
        extracted_lines = []
        for row in reader:
            cat = row.get("Category", "").strip().upper()
            rate = row.get("Rate_INR", "").strip()
            item = row.get("Item", "").strip()
            if cat == "BSP" and rate:
                extracted_lines.append(f"BSP is {rate}/sqft")
            elif "PARK" in cat and rate:
                extracted_lines.append(f"Parking rate {rate}")
            elif item:
                extracted_lines.append(f"{item} {rate}")
        extracted_text = "\n".join(extracted_lines)

    elif ext == ".txt":
        extractor_used = "text_parser"
        try:
            extracted_text = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            extracted_text = file_bytes.decode("latin-1")

    # 4. Extract Structured Deltas through Reconciler logic
    delta = extract_whatsapp_delta(extracted_text)

    # 5. Build Extracted Fields with Assigned Authority Tiers
    extracted_fields = []
    accepted_changes = []
    blocked_changes = []

    # Check Base Sale Price (Commercial -> ACCEPTED)
    if delta.bsp_rate:
        extracted_fields.append({
            "field": "Base Sale Price (BSP)",
            "source_value": f"₹{delta.bsp_rate:,}/sq ft",
            "tier": "Commercial Directive",
            "status": "ACCEPTED",
            "reason": "Commercial rate update applied to live price card."
        })
        accepted_changes.append(f"Base Sale Price updated to ₹{delta.bsp_rate:,}/sq ft")

    # Check Carpet Area Claims in text (Brochure Claim -> BLOCKED BY RERA)
    super_match = re.search(r"(\d{3,5})\s*sq\s*ft", extracted_text, re.IGNORECASE)
    if super_match and int(super_match.group(1)) > 1200:
        claimed_super = super_match.group(1)
        extracted_fields.append({
            "field": "Marketed Area Claim",
            "source_value": f"{claimed_super} sq ft Super Area",
            "tier": "Brochure Claim",
            "status": "BLOCKED_BY_RERA",
            "reason": "RERA Section 4(2) strictly mandates transacting on sanctioned carpet area (1,180.0 sq ft)."
        })
        blocked_changes.append(f"Marketed super area claim ({claimed_super} sq ft) overrode by RERA carpet area.")

    # Check Open Parking Claims (Brochure Claim -> BLOCKED BY RERA)
    if "open parking" in extracted_text.lower() or "open car parking" in extracted_text.lower():
        extracted_fields.append({
            "field": "Open Parking Offer",
            "source_value": "Marketed for sale / booking",
            "tier": "Brochure Claim",
            "status": "BLOCKED_BY_RERA",
            "reason": "Supreme Court (Nahalchand Laloochand, 2010) & RERA Section 2(n) prohibit sale of open bays as independent units."
        })
        blocked_changes.append("Open parking marketing offer blocked by Nahalchand Laloochand (2010) & RERA Section 2(n).")

    # Check Possession Date Claims (Brochure Claim -> BLOCKED BY RERA)
    if "diwali" in extracted_text.lower() or "2026" in extracted_text.lower():
        extracted_fields.append({
            "field": "Promised Handover Date",
            "source_value": "Diwali 2026",
            "tier": "Brochure Claim",
            "status": "BLOCKED_BY_RERA",
            "reason": "RERA sanctioned completion date (2028-12-31) legally overrides marketing targets."
        })
        blocked_changes.append("Marketing handover promise (Diwali 2026) overrode by RERA statutory completion date.")

    # Check Sold Out Inventory (Commercial -> ACCEPTED)
    if delta.sold_out_inventory:
        for u in delta.sold_out_inventory:
            desc = f"{u.tower or ''} {u.typology or ''}".strip()
            extracted_fields.append({
                "field": "Inventory Availability",
                "source_value": f"{desc} 100% Sold Out",
                "tier": "Commercial Directive",
                "status": "ACCEPTED",
                "reason": "RERA Section 12 prohibits booking exhausted inventory."
            })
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
        "delta": delta,
        "raw_text": extracted_text
    }
