"""Comprehensive tests for file uploads, PDF parsing, sample files, and Query Simulator routing."""

import io
from pathlib import Path
from fastapi.testclient import TestClient
from app import app, store
from pypdf import PdfWriter

client = TestClient(app)


def setup_module():
    store.seed_all_fixtures()


# 1. Query Simulator Routing Bug Fix (Carpet Area vs Parking Refusal)
def test_query_simulator_carpet_area_intent():
    # User query: "What is the exact usable carpet area of the 3BHK unit?"
    # Must NOT return Open Parking refusal!
    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/query",
        json={"question": "What is the exact usable carpet area of the 3BHK unit?"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["intent"] == "carpet_area"
    assert "1180" in data["answer"] or "1,180" in data["answer"]
    assert "parking" not in data["status_label"].lower()
    assert data["status_label"] == "RERA Statutory Fact"
    assert data["is_blocked"] is False

    # Also test parking query to verify strict parking boundary matching
    resp_park = client.post(
        "/api/v1/projects/PRJ-GGM-79/query",
        json={"question": "Can I buy an open parking slot for 2 lakhs?"}
    )
    assert resp_park.status_code == 200
    data_park = resp_park.json()
    assert data_park["intent"] == "parking"
    assert data_park["status_label"] == "Blocked by RERA"
    assert data_park["is_blocked"] is True


# 2. Sample Files Download Endpoints
def test_download_sample_files():
    # Brochure PDF
    resp_pdf = client.get("/api/v1/samples/sample_brochure.pdf")
    assert resp_pdf.status_code == 200
    assert resp_pdf.headers["content-type"] == "application/pdf"
    assert resp_pdf.content.startswith(b"%PDF-")

    # Cost Sheet CSV
    resp_csv = client.get("/api/v1/samples/sample_cost_sheet.csv")
    assert resp_csv.status_code == 200
    assert "text/csv" in resp_csv.headers["content-type"]
    assert b"BSP" in resp_csv.content


# 3. Valid Upload of Sample Revised Cost Sheet (.csv)
def test_upload_valid_csv():
    csv_bytes = (
        "Category,Item,Basis,Rate_INR,Remarks\n"
        "BSP,Base Sale Price,Per Sq Ft Super,8800,Q1 revised rate\n"
        "PARKING,Covered Car Parking,Fixed,400000,Basement bay"
    ).encode("utf-8")

    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=sample_cost_sheet.csv",
        content=csv_bytes
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    assert data["file_parsed"]["extractor_used"] == "csv_parser"
    assert data["project"]["active_bsp_rate_sqft"] == 8800
    assert any("8,800" in change for change in data["accepted_changes"])


# 4. Valid Upload of Sample Marketing Brochure (.pdf) with Builder Traps
def test_upload_valid_brochure_pdf_with_rera_traps():
    sample_pdf_path = Path("data/samples/sample_brochure.pdf")
    assert sample_pdf_path.exists()
    pdf_bytes = sample_pdf_path.read_bytes()

    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=sample_brochure.pdf",
        content=pdf_bytes
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    assert data["file_parsed"]["extractor_used"] == "pypdf_extractor"

    # Commercial BSP accepted (8950)
    assert data["project"]["active_bsp_rate_sqft"] == 8950

    # Statutory RERA traps BLOCKED
    assert any("open parking" in b.lower() for b in data["blocked_changes"])
    assert any("diwali" in b.lower() for b in data["blocked_changes"])


# 5. Scanned / Blank PDF Guard (< 50 characters)
def test_upload_scanned_pdf_rejection():
    # Create empty PDF page with zero text
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    buf = io.BytesIO()
    writer.write(buf)
    scanned_bytes = buf.getvalue()

    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=scanned_contract.pdf",
        content=scanned_bytes
    )
    assert resp.status_code == 422
    err = resp.json()
    assert err["error_code"] == "ERR_PDF_NO_TEXT"
    assert "scanned image" in err["message"]


# 6. Corrupt PDF Bytes Guard
def test_upload_corrupt_pdf():
    corrupt_bytes = b"not a valid pdf content at all"
    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=corrupt.pdf",
        content=corrupt_bytes
    )
    assert resp.status_code == 400
    assert resp.json()["error_code"] == "ERR_CORRUPT_PDF"


# 7. 1-Click Project Reset to Baseline
def test_reset_project_endpoint():
    # Make a price change first
    client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"bulletin_text": "BSP hiked to 9500/sqft"}
    )
    assert client.get("/api/v1/projects/PRJ-GGM-79").json()["project"]["active_bsp_rate_sqft"] == 9500

    # Reset back to baseline
    reset_resp = client.post("/api/v1/projects/PRJ-GGM-79/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["status"] == "success"
    # Sector 79 baseline is 8200 (or initial fixture rate)
    assert reset_resp.json()["project"]["active_bsp_rate_sqft"] in [8200, 8600]
