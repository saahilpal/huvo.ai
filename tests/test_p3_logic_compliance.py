"""Regression tests for Priority 3 logic, compliance, and validation bugs."""

import uuid

from fastapi.testclient import TestClient

from app import app
from backend.query_simulator import evaluate_buyer_query
from backend.truth_store import TruthStore


def test_predial_transactional_10digit_blocked():
    client = TestClient(app)
    resp = client.post(
        "/api/v1/gate/evaluate",
        json={
            "campaign_id": "CMP-GGM-01",
            "phone": "+919876543210",
            "caller_series": "10DIGIT",
            "call_type": "TRANSACTIONAL",
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "99acres-lead-101",
            "enquiry_at": "2026-12-20T10:00:00+05:30",
            "call_time": "2026-12-20T11:00:00+05:30",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["decision"] == "BLOCK"
    assert data["rule_code"] == "A2P_UNDECLARED"


def test_predial_malformed_csv_returns_422():
    client = TestClient(app)
    resp = client.post(
        "/api/v1/gate/csv",
        json={"csv_text": "bad,csv", "campaign_id": "CMP-GGM-01"},
    )
    assert resp.status_code == 422
    detail = resp.json().get("detail") or resp.json().get("message") or ""
    assert "Missing required CSV headers" in str(detail)


def test_predial_live_decisions_newest_first():
    client = TestClient(app)
    p1 = f"+9198000{uuid.uuid4().int % 100000:05d}"
    p2 = f"+9198001{uuid.uuid4().int % 100000:05d}"
    r1 = client.post(
        "/api/v1/gate/evaluate",
        json={
            "campaign_id": "CMP-GGM-01",
            "phone": p1,
            "caller_series": "140",
            "call_type": "PROMO",
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "lead-1",
            "enquiry_at": "2026-12-20T10:00:00+05:30",
            "call_time": "2026-12-20T11:00:00+05:30",
        },
    ).json()
    r2 = client.post(
        "/api/v1/gate/evaluate",
        json={
            "campaign_id": "CMP-GGM-01",
            "phone": p2,
            "caller_series": "140",
            "call_type": "PROMO",
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "lead-2",
            "enquiry_at": "2026-12-20T10:00:00+05:30",
            "call_time": "2026-12-20T11:00:00+05:30",
        },
    ).json()
    camp = client.get("/api/v1/campaigns/CMP-GGM-01").json()
    receipts = [d["receipt_id"] for d in camp["decisions"]]
    assert receipts.index(r2["receipt_id"]) < receipts.index(r1["receipt_id"])


def test_compound_queries_and_gibberish_and_sold_out_exclusions():
    store = TruthStore()
    proj = store.get_project("PRJ-GGM-79")
    assert proj is not None

    q1 = evaluate_buyer_query(proj, "3BHK ka carpet area aur total price kya hai?")
    assert "1180.0" in q1["answer"]
    assert "₹" in q1["answer"]

    q2 = evaluate_buyer_query(proj, "What is the carpet area and can I buy open parking for 2 lakhs?")
    assert "1180.0" in q2["answer"]
    assert "open parking" in q2["answer"].lower()
    assert q2["is_blocked"] is True

    q3 = evaluate_buyer_query(proj, "5BHK penthouse price?")
    assert "Tower C" not in q3["answer"]

    q4 = evaluate_buyer_query(proj, "asdfghjkl")
    assert q4["intent"] == "gibberish"
    assert "rephrase" in q4["answer"].lower()


def test_predial_reset_block_then_two_allows_newest_first():
    client = TestClient(app)
    assert client.post("/api/v1/demo/reset").status_code == 200
    assert client.get("/api/v1/campaigns/CMP-GGM-01").json()["decisions"] == []

    # 1. BLOCK (A2P_UNDECLARED) on 10DIGIT + TRANSACTIONAL for +919876543210
    r_blk = client.post(
        "/api/v1/gate/evaluate",
        json={
            "campaign_id": "CMP-GGM-01",
            "phone": "+919876543210",
            "caller_series": "10DIGIT",
            "call_type": "TRANSACTIONAL",
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "99acres-lead-101",
            "enquiry_at": "2026-12-20T10:00:00+05:30",
            "call_time": "2026-12-20T11:00:00+05:30",
        },
    ).json()
    assert r_blk["decision"] == "BLOCK"
    assert r_blk["rule_code"] == "A2P_UNDECLARED"

    # 2. ALLOW for +919800001001, then ALLOW for +919800001002
    for phone in ("+919800001001", "+919800001002"):
        r_ok = client.post(
            "/api/v1/gate/evaluate",
            json={
                "campaign_id": "CMP-GGM-01",
                "phone": phone,
                "caller_series": "1600",
                "call_type": "TRANSACTIONAL",
                "consent_type": "ENQUIRY_7D",
                "proof_ref": "lead-ref",
                "enquiry_at": "2026-12-20T10:00:00+05:30",
                "call_time": "2026-12-20T11:00:00+05:30",
            },
        ).json()
        assert r_ok["decision"] == "ALLOW"

    decisions = client.get("/api/v1/campaigns/CMP-GGM-01").json()["decisions"]
    assert len(decisions) == 3
    assert [d["phone_masked"] for d in decisions] == ["+91••••1002", "+91••••1001", "+91••••3210"]
    assert decisions[2]["rule_code"] == "A2P_UNDECLARED"
