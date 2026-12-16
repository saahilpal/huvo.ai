"""Comprehensive test suite for strict input validations & edge-case guards (Rules 1 - 8)."""

from fastapi.testclient import TestClient

from app import app, store

client = TestClient(app)


def setup_module():
    store.seed_all_fixtures()


# 1. Empty / whitespace-only update: Reject with HTTP 400 (ERR_EMPTY_UPDATE)
def test_validation_empty_and_whitespace_update():
    # Empty string
    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile", json={"whatsapp_text": ""}
    )
    assert resp.status_code == 400
    err = resp.json()
    assert err["error_code"] == "ERR_EMPTY_UPDATE"
    assert "Enter a price or inventory update" in err["message"]

    # Whitespace only
    resp2 = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile", json={"bulletin_text": "   \n\t  "}
    )
    assert resp2.status_code == 400
    err2 = resp2.json()
    assert err2["error_code"] == "ERR_EMPTY_UPDATE"


# 2. Oversized input / paste bomb: Cap at 2,000 characters (HTTP 413 ERR_PAYLOAD_TOO_LARGE)
def test_validation_oversized_text_payload():
    large_text = "BSP hiked to 8600. " * 150  # ~2,850 characters
    assert len(large_text) > 2000
    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile", json={"update_text": large_text}
    )
    assert resp.status_code == 413
    err = resp.json()
    assert err["error_code"] == "ERR_PAYLOAD_TOO_LARGE"
    assert "2,000 characters" in err["message"]


# 2B. File upload size cap (2 MB) and extension restrictions (.pdf, .xlsx, .csv, .txt)
def test_validation_file_upload_limits():
    # Unsupported extension (.exe)
    resp_bad_ext = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload-document?filename=malicious.exe",
        content=b"some binary content",
    )
    assert resp_bad_ext.status_code == 400
    assert resp_bad_ext.json()["error_code"] == "ERR_UNSUPPORTED_FILE_TYPE"

    # Oversized payload (> 2 MB)
    oversized_content = b"0" * (2 * 1024 * 1024 + 100)
    resp_large = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload-document?filename=brochure.pdf",
        content=oversized_content,
    )
    assert resp_large.status_code == 413
    assert resp_large.json()["error_code"] in [
        "ERR_FILE_TOO_LARGE",
        "ERR_PAYLOAD_TOO_LARGE",
    ]

    # Valid upload within limits
    resp_valid = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload-document?filename=cost_sheet.csv",
        content=b"Category,Item,Basis,Rate_INR\nBSP,Base Price,Super,8600",
    )
    assert resp_valid.status_code == 200
    assert resp_valid.json()["status"] == "success"


# 3. Absurd or negative numbers: Reject with HTTP 422 (ERR_INVALID_PRICE_RANGE)
def test_validation_absurd_and_negative_rates():
    # Negative rate
    resp_neg = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"bulletin_text": "BSP revised to -500/sqft for Tower A"},
    )
    assert resp_neg.status_code == 422
    err_neg = resp_neg.json()
    assert err_neg["error_code"] == "ERR_INVALID_PRICE_RANGE"

    # Rate below minimum (₹500 < ₹1,000)
    resp_low = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"bulletin_text": "BSP rate is now 500 per sqft"},
    )
    assert resp_low.status_code == 422
    assert resp_low.json()["error_code"] == "ERR_INVALID_PRICE_RANGE"

    # Rate above maximum (₹250,000 > ₹200,000)
    resp_high = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"bulletin_text": "Ultra luxury BSP hiked to 250000 per sqft"},
    )
    assert resp_high.status_code == 422
    assert resp_high.json()["error_code"] == "ERR_INVALID_PRICE_RANGE"


# 4. Statutory override attempt: Block override & show warning banner
def test_validation_statutory_override_blocked():
    # Attempt 1: Carpet area alteration
    resp1 = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"bulletin_text": "Change RERA carpet area to 1850 sq ft for 3BHK"},
    )
    assert resp1.status_code == 200
    data1 = resp1.json()
    assert data1["status"] == "warning"
    assert data1["notice_code"] == "STATUTORY_OVERRIDE_BLOCKED"
    assert data1["statutory_override_blocked"] is True

    # Verify RERA carpet area remains intact (1180.0 sq ft, NOT 1850)
    p_resp = client.get("/api/v1/projects/PRJ-GGM-79/units/TOW-B-3BHK-LUX/pricing")
    u_data = p_resp.json()["unit"]
    assert u_data["carpet_area_sqft"] == 1180.0

    # Attempt 2: Selling open parking
    resp2 = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"bulletin_text": "Sell open parking for 3 lakh each"},
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["statutory_override_blocked"] is True
    # Verify open parking is still unavailable by law
    p_resp2 = client.get("/api/v1/projects/PRJ-GGM-79/units/TOW-B-3BHK-LUX/pricing")
    u_data2 = p_resp2.json()["unit"]
    assert u_data2["pricing"]["open_parking_status"] == "UNAVAILABLE_BY_LAW"
    assert u_data2["pricing"]["open_parking_amount"] == 0


# 5. Unrelated / gibberish text: Return clean NO_CHANGES_DETECTED notice without corrupting facts
def test_validation_gibberish_text_no_change():
    initial_project = client.get("/api/v1/projects/PRJ-GGM-79").json()["project"]
    initial_bsp = initial_project["active_bsp_rate_sqft"]

    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={
            "bulletin_text": "hello test 123 good morning everyone hope you have a nice day"
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "no_change"
    assert data["notice_code"] == "NO_CHANGES_DETECTED"
    assert "No recognizable price revision" in data["message"]
    # Existing facts remain unchanged
    assert data["active_bsp_rate_sqft"] == initial_bsp


# 6. Invalid project ID or unit ID (HTTP 404)
def test_validation_invalid_ids():
    # Invalid project ID
    resp_p = client.get("/api/v1/projects/PRJ-NON-EXISTENT")
    assert resp_p.status_code == 404
    assert resp_p.json()["error_code"] == "ERR_PROJECT_NOT_FOUND"

    resp_recompile_bad = client.post(
        "/api/v1/projects/PRJ-NON-EXISTENT/recompile",
        json={"bulletin_text": "BSP hiked to 8800"},
    )
    assert resp_recompile_bad.status_code == 404
    assert resp_recompile_bad.json()["error_code"] == "ERR_PROJECT_NOT_FOUND"

    # Invalid unit ID
    resp_u = client.get("/api/v1/projects/PRJ-GGM-79/units/INVALID-UNIT-999/pricing")
    assert resp_u.status_code == 404
    assert resp_u.json()["error_code"] == "ERR_TYPOLOGY_NOT_FOUND"
