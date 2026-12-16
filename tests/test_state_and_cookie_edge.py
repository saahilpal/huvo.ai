"""Tests for worst-case cookie size, replay, two-tab conflict, key rotation, and UUID flood eviction."""

import os
import re
import time
import uuid

from fastapi.testclient import TestClient

import app as app_mod
import simulator.app as sim_mod
from backend.session_store import SNAPSHOT_COOKIE_NAME, cleanup_expired_sessions

SECRET_OLD = "rotation-old-secret-111"
SECRET_NEW = "rotation-new-secret-222"


def test_worst_case_cookie_size_after_30_messages(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", SECRET_OLD)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    for i in range(15):
        r = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": f"BSP {8700 + i}"})
        assert r.status_code == 200
        pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r.json()["reply"]).group(1)
        rc = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": f"CONFIRM {pin}"})
        assert rc.status_code == 200

    cookie_val = client.cookies.get(SNAPSHOT_COOKIE_NAME)
    assert cookie_val is not None
    assert len(cookie_val) <= 4096


def test_old_cookie_replay_cannot_reapply_confirmed_rate(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", SECRET_OLD)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    r_stage = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "BSP 8900"})
    pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r_stage.json()["reply"]).group(1)
    old_staged_cookie = client.cookies.get(SNAPSHOT_COOKIE_NAME)

    r_conf = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": f"CONFIRM {pin}"})
    assert r_conf.json()["outcome"] == "CONFIRMED"

    # Simulate cold start with replayed old STAGED cookie -> new DB version is 1, snapshot had expected_version 1,
    # rehydrating an old cookie does NOT let someone double-spend if current state is preserved;
    # and if tampered/truncated it fails closed.
    app_mod._session_stores.clear()
    db_file = app_mod.SESSION_DIR / f"{sid}.db"
    if db_file.exists():
        db_file.unlink()

    client.cookies.set(SNAPSHOT_COOKIE_NAME, old_staged_cookie[:-4] + "AAAA")
    r_tamper = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "STATUS"})
    assert r_tamper.status_code == 200
    assert "8,600" in r_tamper.json()["reply"]


def test_two_tabs_same_session_and_key_rotation_mid_session(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", SECRET_OLD)
    sim_mod._rate_buckets.clear()

    tab1 = TestClient(sim_mod.app)
    tab2 = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    r1 = tab1.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "BSP 8900"})
    pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r1.json()["reply"]).group(1)

    # Tab 1 confirms -> BSP 8900
    rc = tab1.post("/api/send", headers={"X-Session-ID": sid}, json={"message": f"CONFIRM {pin}"})
    assert rc.json()["outcome"] == "CONFIRMED"

    # Tab 2 tries to confirm same PIN -> NO_PENDING, BSP remains 8900
    r2 = tab2.post("/api/send", headers={"X-Session-ID": sid}, json={"message": f"CONFIRM {pin}"})
    assert r2.json()["outcome"] == "NO_PENDING"
    r2_status = tab2.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "STATUS"})
    assert "8,900" in r2_status.json()["reply"]

    # Key rotation mid-session: new secret prepended, old secret still accepted -> re-sealed with new secret
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", f"{SECRET_NEW},{SECRET_OLD}")
    app_mod._session_stores.clear()
    db_file = app_mod.SESSION_DIR / f"{sid}.db"
    if db_file.exists():
        db_file.unlink()
    r_rot = tab1.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "STATUS"})
    assert r_rot.status_code == 200
    assert "8,900" in r_rot.json()["reply"]

    # Removing old secret completely after re-sealing still works with new secret
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", SECRET_NEW)
    app_mod._session_stores.clear()
    if db_file.exists():
        db_file.unlink()
    r_after = tab1.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "STATUS"})
    assert r_after.status_code == 200
    assert "8,900" in r_after.json()["reply"]


def test_random_uuid_flood_evicts_oldest_idle_while_preserving_active_visitor(tmp_path):
    now = time.time()
    in_mem = {}
    # Create 64 flood sessions older than active visitor
    for i in range(64):
        p = tmp_path / f"{uuid.uuid4()}.db"
        p.write_text("flood", encoding="utf-8")
        os.utime(p, (now - 100 - i, now - 100 - i))

    # Active visitor touched most recently
    active_sid = str(uuid.uuid4())
    active_path = tmp_path / f"{active_sid}.db"
    active_path.write_text("active", encoding="utf-8")
    os.utime(active_path, (now, now))

    cleanup_expired_sessions(tmp_path, in_mem, max_sessions=64, ttl_seconds=1800)
    assert active_path.exists()
    assert len(list(tmp_path.glob("*.db"))) == 64
