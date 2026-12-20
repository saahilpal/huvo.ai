"""Comprehensive edge-case tests for PreDial Gate."""

import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app
from backend.predial_gate import sanitize_csv_cell
from backend.predial_store import PreDialStore

IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PREDIAL_DB_PATH", str(tmp_path / "predial.db"))
    monkeypatch.setenv("PREDIAL_PEPPER", "test-pepper-123")
    return TestClient(app)


def _ist_iso(dt: datetime) -> str:
    return dt.replace(tzinfo=IST).isoformat()


def _base_ist_day() -> datetime:
    # 11:00 IST yesterday (safe inside 09:00-19:55 IST and never >5m in the future)
    now_ist = datetime.now(IST) - timedelta(days=1)
    return now_ist.replace(hour=11, minute=0, second=0, microsecond=0, tzinfo=None)


def test_enquiry_window_6d23h59m_vs_7d00h01m(client):
    call_dt = _base_ist_day()
    enq_ok = call_dt - timedelta(days=6, hours=23, minutes=59)
    enq_exp = call_dt - timedelta(days=7, minutes=1)

    r1 = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9876543210",
            "call_time": _ist_iso(call_dt),
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "99acres-1",
            "enquiry_at": _ist_iso(enq_ok),
        },
    )
    assert r1.status_code == 200
    assert r1.json()["decision"] == "ALLOW"
    assert r1.json()["dpdp_notice_required"] is True

    r2 = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9876543211",
            "call_time": _ist_iso(call_dt),
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "99acres-2",
            "enquiry_at": _ist_iso(enq_exp),
        },
    )
    assert r2.status_code == 200
    assert r2.json()["decision"] == "ROUTE_TO_WHATSAPP"
    assert r2.json()["rule_code"] == "ENQUIRY_EXPIRED"


def test_naive_ist_and_1956_buffer_and_future_timestamp(client):
    day = _base_ist_day()
    # Naive IST timestamp inside window
    r_ok = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9810000001",
            "call_time": day.strftime("%Y-%m-%dT11:30:00"),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "crm-cust-1",
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["decision"] == "ALLOW"

    # 19:56 IST blocked by 5-min buffer before 20:00 close
    r_buf = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9810000002",
            "call_time": day.strftime("%Y-%m-%dT19:56:00"),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "crm-cust-2",
        },
    )
    assert r_buf.status_code == 200
    assert r_buf.json()["decision"] == "BLOCK"
    assert r_buf.json()["rule_code"] == "OUTSIDE_CALLING_HOURS"

    # Future timestamp >5m rejected
    future = (datetime.now(IST) + timedelta(minutes=15)).isoformat()
    r_fut = client.post(
        "/api/v1/gate/evaluate",
        json={"phone": "9810000003", "call_time": future, "proof_ref": "p1"},
    )
    assert r_fut.status_code == 200
    assert r_fut.json()["rule_code"] == "INVALID_INPUT"


def test_entity_level_cb_trips_on_3_unique_not_3_same_phone_and_manual_resume(client):
    # 3 complaints from the SAME phone must NOT trip
    for _ in range(3):
        res = client.post(
            "/api/v1/complaints",
            json={
                "campaign_id": "CMP-GGM-01",
                "phone": "9822000001",
                "operator_ai_flag": True,
            },
        )
        assert res.status_code == 200
        assert res.json()["cb_tripped"] is False

    # 2 more unique phones (total 3 unique + AI flag) MUST trip
    client.post(
        "/api/v1/complaints",
        json={
            "campaign_id": "CMP-GGM-01",
            "phone": "9822000002",
            "operator_ai_flag": True,
        },
    )
    res3 = client.post(
        "/api/v1/complaints",
        json={
            "campaign_id": "CMP-GGM-01",
            "phone": "9822000003",
            "operator_ai_flag": True,
        },
    )
    assert res3.json()["cb_tripped"] is True

    day = _base_ist_day()
    blocked = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9822000099",
            "call_time": _ist_iso(day),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "crm-9",
        },
    )
    assert blocked.json()["rule_code"] == "CB_TRIPPED"

    # Manual resume restores GREEN
    client.post("/api/v1/campaigns/CMP-GGM-01/resume")
    allowed = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9822000099",
            "call_time": _ist_iso(day),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "crm-9",
        },
    )
    assert allowed.json()["decision"] == "ALLOW"


def test_reserve_burst_and_failed_release_and_placed_cap(client):
    day = _base_ist_day()
    # First portal lead -> ALLOW (RESERVED)
    r1 = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9833000001",
            "call_time": _ist_iso(day),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "99acres",
        },
    )
    assert r1.json()["decision"] == "ALLOW"
    rcpt1 = r1.json()["receipt_id"]

    # Immediate Magicbricks burst -> BLOCK (active RESERVE)
    r_burst = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9833000001",
            "call_time": _ist_iso(day),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "magicbricks",
        },
    )
    assert r_burst.json()["rule_code"] == "FREQ_CAP_EXCEEDED"

    # FAILED callback releases reservation without counting toward 24h cap
    cb_fail = client.post("/api/v1/dial/callback", json={"receipt_id": rcpt1, "status": "FAILED"})
    assert cb_fail.status_code == 200

    # Can reserve again & mark PLACED twice (cap=2)
    for idx in range(2):
        r_ok = client.post(
            "/api/v1/gate/evaluate",
            json={
                "phone": "9833000001",
                "call_time": _ist_iso(day + timedelta(minutes=35 * idx)),
                "consent_type": "EXISTING_CUSTOMER",
                "proof_ref": f"p-{idx}",
            },
        )
        assert r_ok.json()["decision"] == "ALLOW"
        client.post(
            "/api/v1/dial/callback",
            json={"receipt_id": r_ok.json()["receipt_id"], "status": "PLACED"},
        )

    # 3rd attempt in 24h blocked by daily_cap=2
    r_cap = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9833000001",
            "call_time": _ist_iso(day + timedelta(minutes=80)),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "p-3",
        },
    )
    assert r_cap.json()["rule_code"] == "FREQ_CAP_EXCEEDED"


def test_nri_ae_and_corrupted_e_plus_and_a2p_and_opt_out_hmac(client):
    day = _base_ist_day()
    # NRI +971 without proof routes by AE jurisdiction without crashing
    nri = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "+971501234567",
            "call_time": _ist_iso(day),
            "consent_type": "ENQUIRY_7D",
        },
    )
    assert nri.status_code == 200
    assert nri.json()["decision"] == "ROUTE_TO_WHATSAPP"
    assert nri.json()["jurisdiction"] == "AE"

    # Excel E+ scientific notation
    eplus = client.post(
        "/api/v1/gate/evaluate",
        json={"phone": "9.19877E+11", "call_time": _ist_iso(day), "proof_ref": "x"},
    )
    assert eplus.json()["rule_code"] == "CORRUPTED_PHONE"

    # PROMO on 10DIGIT -> A2P_UNDECLARED
    a2p = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9844000001",
            "caller_series": "10DIGIT",
            "call_type": "PROMO",
            "call_time": _ist_iso(day),
            "proof_ref": "x",
        },
    )
    assert a2p.json()["rule_code"] == "A2P_UNDECLARED"

    # HMAC opt-out suppresses future calls even with PII deleted
    oo = client.post("/api/v1/opt-out", json={"phone": "9844000002"})
    assert oo.status_code == 200
    assert oo.json()["pii_deleted"] is True

    sup = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "+919844000002",
            "call_time": _ist_iso(day),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "x",
        },
    )
    assert sup.json()["rule_code"] == "GLOBAL_OPT_OUT"


def test_csv_dry_run_bom_formula_sanitization_and_idempotency_and_503(client, monkeypatch):
    day = _base_ist_day()
    csv_bom = (
        "\ufeffphone,call_time,consent_type,proof_ref,enquiry_at\n"
        f"9855000001,{day.strftime('%Y-%m-%dT11:30:00')},EXISTING_CUSTOMER,=CMD|calc,\n"
        f"9.19877E+11,{day.strftime('%Y-%m-%dT11:30:00')},ENQUIRY_7D,p1,\n"
    )
    dry = client.post("/api/v1/gate/csv", json={"csv_text": csv_bom, "campaign_id": "CMP-GGM-01"})
    assert dry.status_code == 200
    assert dry.json()["counts"]["ALLOW"] == 1
    assert dry.json()["counts"]["BLOCK"] == 1

    # Dry-run did not pollute live dial_decisions
    camp = client.get("/api/v1/campaigns/CMP-GGM-01").json()
    assert len(camp["decisions"]) == 0

    # Formula sanitization helper
    assert sanitize_csv_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert sanitize_csv_cell("+919855000001") == "'+919855000001"
    assert sanitize_csv_cell("@cmd") == "'@cmd"

    # Idempotency 200 replay + 409 mismatch
    payload = {
        "phone": "9855000002",
        "call_time": _ist_iso(day),
        "consent_type": "EXISTING_CUSTOMER",
        "proof_ref": "p1",
    }
    r1 = client.post("/api/v1/gate/evaluate", json=payload, headers={"Idempotency-Key": "idem-1"})
    r2 = client.post("/api/v1/gate/evaluate", json=payload, headers={"Idempotency-Key": "idem-1"})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["receipt_id"] == r2.json()["receipt_id"]

    r_diff = client.post(
        "/api/v1/gate/evaluate",
        json={**payload, "phone": "9855000003"},
        headers={"Idempotency-Key": "idem-1"},
    )
    assert r_diff.status_code == 409

    # Empty Idempotency-Key header must not trigger UNIQUE constraint 500
    e1 = client.post("/api/v1/gate/evaluate", json={**payload, "phone": "9855000004"}, headers={"Idempotency-Key": ""})
    e2 = client.post(
        "/api/v1/gate/evaluate", json={**payload, "phone": "9855000005"}, headers={"Idempotency-Key": "  "}
    )
    assert e1.status_code == 200
    assert e2.status_code == 200

    # HTTP 503 on SQLITE_BUSY
    def raise_busy(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(PreDialStore, "immediate_tx", raise_busy)
    r_busy = client.post("/api/v1/gate/evaluate", json=payload)
    assert r_busy.status_code == 503


def test_predial_additional_edge_cases_and_json_attachment(client):
    day = _base_ist_day()
    stale_enq = day - timedelta(days=20)

    # Stale >7d enquiry_at with EXISTING_CUSTOMER -> ALLOW
    r_ext = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9866000001",
            "call_time": _ist_iso(day),
            "consent_type": "EXISTING_CUSTOMER",
            "proof_ref": "crm-existing-1",
            "enquiry_at": _ist_iso(stale_enq),
        },
    )
    assert r_ext.status_code == 200
    assert r_ext.json()["decision"] == "ALLOW"

    # Fresh ENQUIRY_7D + empty proof_ref -> ROUTE_TO_WHATSAPP (MISSING_PROOF)
    r_np = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9866000002",
            "call_time": _ist_iso(day),
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "",
            "enquiry_at": _ist_iso(day - timedelta(hours=2)),
        },
    )
    assert r_np.status_code == 200
    assert r_np.json()["decision"] == "ROUTE_TO_WHATSAPP"
    assert r_np.json()["rule_code"] == "MISSING_PROOF"

    # Future enquiry_at (2027-01-01) -> BLOCK (INVALID_INPUT)
    r_fut = client.post(
        "/api/v1/gate/evaluate",
        json={
            "phone": "9866000003",
            "call_time": _ist_iso(day),
            "consent_type": "ENQUIRY_7D",
            "proof_ref": "99acres-fut",
            "enquiry_at": "2027-01-01T11:00:00+05:30",
        },
    )
    assert r_fut.status_code == 200
    assert r_fut.json()["decision"] == "BLOCK"
    assert r_fut.json()["rule_code"] == "INVALID_INPUT"

    # Export Dispute JSON has attachment Content-Disposition
    exp_json = client.get("/api/v1/campaigns/CMP-GGM-01/export?format=json")
    assert exp_json.status_code == 200
    assert "attachment" in exp_json.headers.get("content-disposition", "")
    assert "CMP-GGM-01_dispute.json" in exp_json.headers.get("content-disposition", "")
