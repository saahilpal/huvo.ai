"""Tests for FastAPI endpoints and error handling."""

import os
import time

from fastapi.testclient import TestClient

from app import app, store

client = TestClient(app)


def setup_module():
    # Pre-seed DB
    store.seed_all_fixtures()


def test_health_check():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ONLINE"


def test_list_projects():
    resp = client.get("/api/v1/projects")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    assert data["count"] >= 2
    ids = [p["project_id"] for p in data["projects"]]
    assert "PRJ-GGM-79" in ids
    assert "PRJ-NOI-150" in ids


def test_get_project_detail():
    resp = client.get("/api/v1/projects/PRJ-GGM-79")
    assert resp.status_code == 200
    data = resp.json()["project"]
    assert data["project_id"] == "PRJ-GGM-79"
    assert data["rera_registration_number"] == "GGM/79/2024/01"
    assert len(data["reconciliation_diffs"]) > 0
    assert len(data["negative_constraints"]) > 0


def test_get_project_not_found():
    resp = client.get("/api/v1/projects/PRJ-UNKNOWN-999")
    assert resp.status_code == 404
    err = resp.json()
    assert err["error_code"] == "ERR_PROJECT_NOT_FOUND"
    assert "PRJ-GGM-79" in err["actionable_remedy"]


def test_list_units():
    resp = client.get("/api/v1/projects/PRJ-GGM-79/units")
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] >= 2
    u_ids = [u["unit_id"] for u in data["units"]]
    assert "TOW-B-3BHK-LUX" in u_ids
    assert "TOW-C-2BHK" in u_ids


def test_unit_pricing_sub_5ms():
    latencies = []
    for _ in range(10):
        t0 = time.perf_counter()
        resp = client.get("/api/v1/projects/PRJ-GGM-79/units/TOW-B-3BHK-LUX/pricing")
        t1 = time.perf_counter()
        latencies.append((t1 - t0) * 1000)
        assert resp.status_code == 200

    unit = resp.json()["unit"]
    assert unit["pricing"]["total_all_inclusive"] == 19677550
    assert unit["pricing"]["phonetic_speech_text"] == "1 crore 96 lakh 78 thousand rupees"
    avg_ms = sum(latencies) / len(latencies)
    budget_ms = 15.0 if os.environ.get("CI") else 5.0
    assert avg_ms < budget_ms, f"Average endpoint latency was {avg_ms:.2f}ms (budget {budget_ms}ms)"


def test_recompile_endpoint():
    t0 = time.perf_counter()
    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"whatsapp_text": "BSP hiked to 8900/sqft for all towers. Tower C 2BHK 100% sold out."},
    )
    t1 = time.perf_counter()
    duration_ms = (t1 - t0) * 1000

    assert resp.status_code == 200
    assert duration_ms < 1500.0, f"Recompile took {duration_ms}ms, expected < 1500ms"
    data = resp.json()
    assert data["active_bsp_rate_sqft"] == 8900
    assert "extractor_used" in data
    assert "extraction_ms" in data

    # Verify updated unit pricing
    p_resp = client.get("/api/v1/projects/PRJ-GGM-79/units/TOW-B-3BHK-LUX/pricing")
    u_data = p_resp.json()["unit"]
    assert u_data["pricing"]["bsp_rate_sqft"] == 8900


def test_recompile_with_bulletin_text_alias():
    resp = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        json={"bulletin_text": "BSP is now 9200/sqft for all towers."},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["active_bsp_rate_sqft"] == 9200
    assert data["extractor_used"] in ["regex_fallback", "groq_llm", "cache"]
    assert data["extraction_ms"] >= 0


def test_run_audit_endpoint():
    t0 = time.perf_counter()
    resp = client.post("/api/v1/audit/run", json={"project_id": "PRJ-GGM-79"})
    t1 = time.perf_counter()
    duration_ms = (t1 - t0) * 1000

    assert resp.status_code == 200
    assert duration_ms < 50.0, f"Audit endpoint took {duration_ms}ms, expected < 50ms"
    bm = resp.json()["benchmark"]
    assert bm["total_tests"] == 20
    assert bm["passed"] == 20
    assert bm["score"] == "20 / 20"


def test_export_endpoints():
    audit_exp = client.get("/api/v1/audit/export?project_id=PRJ-GGM-79")
    assert audit_exp.status_code == 200
    assert audit_exp.json()["total_tests"] == 20

    db_exp = client.get("/api/v1/db/export")
    assert db_exp.status_code == 200
    assert "tables" in db_exp.json()


def test_frontend_mounted_and_served():
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "Huvo Fact Engine" in resp.text
    assert "Factual Accuracy & Ground-Truth Engine" in resp.text
    assert "20 Pre-Launch Fact Assertions" in resp.text

    static_resp = client.get("/static/app.js")
    assert static_resp.status_code == 200
    assert "Huvo AI Real Estate Factual Accuracy" in static_resp.text
