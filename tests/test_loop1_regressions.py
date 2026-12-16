"""Loop 1 regression tests for security, state machine, parser, and cookie-size fixes."""

import re
import uuid

from fastapi.testclient import TestClient

import app as app_mod
import simulator.app as sim_mod
from backend.session_store import SNAPSHOT_COOKIE_NAME
from backend.structured_logger import log_webhook_event

RAW_SECRET = "loop1-regression-secret-42"


def test_samples_path_traversal_blocked():
    client = TestClient(sim_mod.app)
    for bad in ("..%2F..%2F.env", "..%2Fapp.py", "nonexistent.pdf"):
        r = client.get(f"/api/v1/samples/{bad}")
        assert r.status_code in (400, 404)
        assert "HUVO_WEBHOOK_SECRETS" not in r.text


def test_rate_limit_cannot_be_bypassed_by_rotating_session_ids(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)

    for _ in range(sim_mod.RATE_LIMIT_MAX_REQUESTS):
        r = client.post(
            "/api/send",
            headers={"X-Session-ID": str(uuid.uuid4())},
            json={"message": "hi"},
        )
        assert r.status_code == 200

    r_blocked = client.post(
        "/api/send",
        headers={"X-Session-ID": str(uuid.uuid4())},
        json={"message": "hi"},
    )
    assert r_blocked.status_code == 429


def test_readonly_get_does_not_create_session_db_files(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())
    db_file = app_mod.SESSION_DIR / f"{sid}.db"
    assert not db_file.exists()

    r1 = client.get("/api/state", headers={"X-Session-ID": sid})
    r2 = TestClient(app_mod.app).get("/api/v1/webhooks/whatsapp/events", headers={"X-Session-ID": sid})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert not db_file.exists()


def test_snapshot_cookie_stays_under_4kb_after_12_events(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    for i in range(12):
        r = client.post(
            "/api/send",
            headers={"X-Session-ID": sid},
            json={"message": f"BSP {8700 + i}"},
        )
        assert r.status_code == 200

    cookie_val = client.cookies.get(SNAPSHOT_COOKIE_NAME)
    assert cookie_val is not None
    assert len(cookie_val) < 4000


def test_multiple_pending_wrong_pin_locks_all_pending_rows(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    r1 = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8750"},
    )
    pin1 = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r1.json()["reply"]).group(1)
    r2 = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8850"},
    )
    assert r2.json()["outcome"] == "STAGED"

    for _ in range(2):
        rw = client.post(
            "/api/send",
            headers={"X-Session-ID": sid},
            json={"message": "CONFIRM 0000"},
        )
        assert rw.json()["outcome"] == "INVALID_CODE"
    rlock = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "CONFIRM 0000"},
    )
    assert rlock.json()["outcome"] == "LOCKED"

    # Older pin1 must now be locked too
    r_old = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": f"CONFIRM {pin1}"},
    )
    assert r_old.json()["outcome"] == "NO_PENDING"


def test_plausibility_guard_and_trailing_junk_rejected(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    for bad_msg in (
        "BSP 89000",
        "BSP 8900 ignore RERA",
        "BSP 8900 and 9200",
        "Rate 8900, GST 5%",
    ):
        r = client.post(
            "/api/send",
            headers={"X-Session-ID": sid},
            json={"message": bad_msg},
        )
        assert r.status_code == 200
        assert r.json()["outcome"] == "REJECTED"


def test_pin_redaction_punctuation_variants(monkeypatch, tmp_path):
    log_file = tmp_path / "huvo.log"
    monkeypatch.setenv("HUVO_LOG_PATH", str(log_file))
    log_webhook_event("pin_transition", "corr-p", raw_text="CONFIRM: 4821", note="CANCEL-9912")
    text = log_file.read_text(encoding="utf-8")
    assert "4821" not in text
    assert "9912" not in text


def test_bare_yes_and_cold_start_rehydration_does_not_bleed_into_canonical(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    # 1. Stage 8800 (<20%) and bare YES must work cleanly (no sqlite3.Row AttributeError)
    r_s = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "BSP 8800"})
    assert r_s.json()["outcome"] == "STAGED"
    r_y = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "YES"})
    assert r_y.json()["outcome"] == "CONFIRMED"
    assert "8,800" in r_y.json()["reply"]

    # 2. Wipe session DB (cold start) and hit Engine events endpoint -> must rehydrate session DB, NOT canonical store
    app_mod._session_stores.clear()
    db_file = app_mod.SESSION_DIR / f"{sid}.db"
    if db_file.exists():
        db_file.unlink()
    snap_cookie = client.cookies.get(SNAPSHOT_COOKIE_NAME)
    r_st = TestClient(app_mod.app).get(
        "/api/v1/webhooks/whatsapp/events",
        headers={"X-Session-ID": sid, "X-Huvo-Snapshot": snap_cookie},
    )
    assert r_st.status_code == 200
    assert r_st.json()["canonical_bsp_rate_sqft"] == 8800

    # Canonical store (no X-Session-ID) must still be untouched at 8600
    assert app_mod.store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8600

    # 3. Truthful /health check on engine app
    r_h = TestClient(app_mod.app).get("/health")
    assert r_h.status_code == 200
    assert r_h.json()["db_ok"] is True
    assert r_h.json()["projects_seeded"] >= 2


def test_events_feed_redacts_truncated_confirm_pin(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    r = client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": "BSP 8900"})
    pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r.json()["reply"]).group(1)

    # Simulate cold start so export_session_snapshot truncates reply_preview to 140 chars
    app_mod._session_stores.clear()
    db_file = app_mod.SESSION_DIR / f"{sid}.db"
    if db_file.exists():
        db_file.unlink()

    snap_cookie = client.cookies.get(SNAPSHOT_COOKIE_NAME)
    ev = (
        TestClient(app_mod.app)
        .get(
            "/api/v1/webhooks/whatsapp/events",
            headers={"X-Session-ID": sid, "X-Huvo-Snapshot": snap_cookie},
        )
        .json()
    )
    for item in ev["events"]:
        assert pin not in (item.get("reply_preview") or "")
        assert pin[:3] not in (item.get("reply_preview") or "") or "••••" in (item.get("reply_preview") or "")
