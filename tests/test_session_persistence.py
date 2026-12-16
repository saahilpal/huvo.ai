"""Tests for cold-start session persistence, TTL cleanup, cap, and serverless stdout logs."""

import json
import os
import re
import time
import uuid
from collections import OrderedDict

from fastapi.testclient import TestClient

import app as app_mod
import simulator.app as sim_mod
from backend.session_store import (
    SNAPSHOT_COOKIE_NAME,
    cleanup_expired_sessions,
    seal_session_snapshot,
)
from backend.structured_logger import log_webhook_event

RAW_SECRET = "cold-start-secret-123"


def test_cold_start_between_bsp_and_confirm_succeeds(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    sim_mod._rate_buckets.clear()

    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    # Step 1: Stage BSP 8900
    r_stage = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8900"},
    )
    assert r_stage.status_code == 200
    assert r_stage.json()["outcome"] == "STAGED"
    m_pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r_stage.json()["reply"])
    assert m_pin is not None
    pin = m_pin.group(1)

    # Cookie must be set and NOT contain raw PIN or secret in plaintext
    cookie_val = client.cookies.get(SNAPSHOT_COOKIE_NAME)
    assert cookie_val
    assert pin not in cookie_val
    assert RAW_SECRET not in cookie_val

    # Step 2: Simulate full Vercel serverless cold start (wipe /tmp session DB + memory cache)
    app_mod._session_stores.clear()
    db_file = app_mod.SESSION_DIR / f"{sid}.db"
    for suffix in ("", "-wal", "-shm"):
        p = db_file.parent / f"{db_file.name}{suffix}"
        if p.exists():
            p.unlink()
    assert not db_file.exists()

    # Step 3: Send CONFIRM <pin> after cold start -> must rehydrate & succeed
    r_confirm = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": f"CONFIRM {pin}"},
    )
    assert r_confirm.status_code == 200
    data = r_confirm.json()
    assert data["outcome"] == "CONFIRMED"
    assert "8,900" in data["reply"]
    assert data["session_expired"] is False
    ev = TestClient(app_mod.app).get("/api/v1/webhooks/whatsapp/events", headers={"X-Session-ID": sid})
    assert ev.status_code == 200
    assert ev.json()["canonical_bsp_rate_sqft"] == 8900


def test_expired_session_snapshot_starts_fresh(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    expired_token = seal_session_snapshot(
        {
            "v": 1,
            "session_id": sid,
            "expires_at": time.time() - 60,
            "projects": [],
            "pending_actions": [],
            "price_history": [],
            "events": [],
        },
        RAW_SECRET,
    )
    client.cookies.set(SNAPSHOT_COOKIE_NAME, expired_token)
    r = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "STATUS"})
    assert r.status_code == 200
    assert r.json()["session_expired"] is True
    assert "8,600" in r.json()["reply"]


def test_session_ttl_cleanup_and_cap(tmp_path):
    in_mem: OrderedDict = OrderedDict()
    now = time.time()
    for i in range(5):
        p = tmp_path / f"{uuid.uuid4()}.db"
        p.write_text("x", encoding="utf-8")
        if i < 2:
            # Make 2 files expired
            os.utime(p, (now - 3600, now - 3600))
        else:
            os.utime(p, (now - i, now - i))

    cleanup_expired_sessions(tmp_path, in_mem, max_sessions=2, ttl_seconds=1800)
    remaining = list(tmp_path.glob("*.db"))
    assert len(remaining) == 2


def test_invalid_session_uuid_rejected(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    client = TestClient(sim_mod.app)
    r = client.get("/api/state", headers={"X-Session-ID": "not-a-uuid"})
    assert r.status_code == 400
    assert r.json()["error_code"] == "ERR_INVALID_SESSION_ID"


def test_serverless_stdout_structured_logging(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("HUVO_LOG_PATH", str(tmp_path / "huvo.log"))
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    log_webhook_event(
        "pin_transition",
        "corr-123",
        outcome="STAGED",
        note="Reply CONFIRM 4821",
        secret=RAW_SECRET,
    )
    captured = capsys.readouterr().out.strip()
    rec = json.loads(captured)
    assert rec["event"] == "pin_transition"
    assert "4821" not in captured
    assert RAW_SECRET not in captured


def test_cold_start_rehydrates_unit_and_non_bsp_fee_without_duplicate_history(monkeypatch):
    """High 1: Cold-start rehydration preserves single-unit & non-BSP fee updates and doesn't duplicate price_history."""
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    sim_mod._rate_buckets.clear()

    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    # 1. Use wizard to update car_parking_charge for a single unit (TOW-B-3BHK-LUX) to 450000
    assert (
        client.post(
            "/api/send",
            headers={"X-Session-ID": sid},
            json={
                "type": "interactive",
                "interaction_type": "list_reply",
                "id": "field:car_parking",
                "title": "Car Parking",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/send",
            headers={"X-Session-ID": sid},
            json={
                "type": "interactive",
                "interaction_type": "list_reply",
                "id": "target:TOW-B-3BHK-LUX",
                "title": "2BHK Standard",
            },
        ).status_code
        == 200
    )
    r_stage = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "450000"})
    assert r_stage.status_code == 200
    assert r_stage.json()["outcome"] == "STAGED"
    pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r_stage.json()["reply"]).group(1)

    r_conf = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": f"CONFIRM {pin}"})
    assert r_conf.status_code == 200
    assert r_conf.json()["outcome"] == "CONFIRMED"

    # Capture price_history count & updated typology parking total before cold start
    store_before = app_mod._session_stores[sid]
    proj_before = store_before.get_project("PRJ-GGM-79")
    unit_before = next(u for u in proj_before["units"] if u["unit_id"] == "TOW-B-3BHK-LUX")
    assert unit_before["pricing"]["car_parking_total"] == 450000
    hist_before = (
        TestClient(app_mod.app)
        .get("/api/v1/webhooks/whatsapp/events", headers={"X-Session-ID": sid})
        .json()["recent_history"]
    )

    # 2. Simulate full Vercel serverless cold start (wipe /tmp session DB + memory cache)
    app_mod._session_stores.clear()
    db_file = app_mod.SESSION_DIR / f"{sid}.db"
    for suffix in ("", "-wal", "-shm"):
        p = db_file.parent / f"{db_file.name}{suffix}"
        if p.exists():
            p.unlink()

    # 3. Trigger rehydration via STATUS
    r_status = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "STATUS"})
    assert r_status.status_code == 200
    assert r_status.json()["session_expired"] is False

    store_after = app_mod._session_stores[sid]
    proj_after = store_after.get_project("PRJ-GGM-79")
    unit_after = next(u for u in proj_after["units"] if u["unit_id"] == "TOW-B-3BHK-LUX")
    assert unit_after["pricing"]["car_parking_total"] == 450000
    assert unit_after["pricing"]["total_all_inclusive"] == unit_before["pricing"]["total_all_inclusive"]

    ev_after = TestClient(app_mod.app).get("/api/v1/webhooks/whatsapp/events", headers={"X-Session-ID": sid}).json()
    assert len(ev_after["recent_history"]) == len(hist_before)
    assert all(h["source"] != "snapshot_rehydrate" for h in ev_after["recent_history"])


def test_snapshot_cookie_stays_under_4kb_with_large_messages(monkeypatch):
    """High 4: export_session_snapshot truncates raw_text & reply_preview so huvo_sim_state < 4096 bytes."""
    import base64
    import random

    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    sim_mod._rate_buckets.clear()

    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())
    for i in range(5):
        long_msg = f"msg-{i} " + base64.b64encode(random.Random(100 + i).randbytes(1500)).decode("ascii")
        r = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": long_msg})
        assert r.status_code == 200

    cookie_val = client.cookies.get(SNAPSHOT_COOKIE_NAME)
    assert cookie_val
    assert len(cookie_val.encode("ascii")) < 4096
