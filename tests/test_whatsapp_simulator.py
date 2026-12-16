"""Tests for the server-signed WhatsApp Simulator proxy."""

import re
import uuid

from fastapi.testclient import TestClient

import app as app_mod
import simulator.app as sim_mod

RAW_SECRET = "sim-test-secret-xyz"


def test_simulator_disabled_by_default_and_cannot_be_enabled_by_client(monkeypatch):
    monkeypatch.delenv("SIMULATOR_MODE", raising=False)
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    client = TestClient(sim_mod.app)

    r_hdr = client.post(
        "/api/send",
        headers={
            "X-Simulator-Mode": "true",
            "X-Session-ID": str(uuid.uuid4()),
        },
        json={"message": "BSP 8900"},
    )
    assert r_hdr.status_code == 403
    assert r_hdr.json()["error_code"] == "ERR_SIMULATOR_DISABLED"

    r_extra = client.post(
        "/api/send",
        headers={"X-Session-ID": str(uuid.uuid4())},
        json={"message": "BSP 8900", "simulator_mode": True},
    )
    assert r_extra.status_code == 422


def test_simulator_end_to_end_four_scenarios_and_isolation(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    sim_mod._rate_buckets.clear()

    client = TestClient(sim_mod.app)
    sid_a = str(uuid.uuid4())
    sid_b = str(uuid.uuid4())

    # 1. 'hi' menu
    r_hi = client.post(
        "/api/send",
        headers={"X-Session-ID": sid_a},
        json={"message": "hi"},
    )
    assert r_hi.status_code == 200
    d_hi = r_hi.json()
    assert d_hi["outcome"] == "HELP"
    assert "BSP 8900" in d_hi["reply"]
    assert RAW_SECRET not in r_hi.text

    # 2. RERA block
    r_rera = client.post(
        "/api/send",
        headers={"X-Session-ID": sid_a},
        json={"message": "Open parking 4L"},
    )
    assert r_rera.status_code == 200
    assert r_rera.json()["outcome"] == "STATUTORY_BLOCKED"
    ev_a = TestClient(app_mod.app).get("/api/v1/webhooks/whatsapp/events", headers={"X-Session-ID": sid_a})
    assert ev_a.status_code == 200
    assert ev_a.json()["canonical_bsp_rate_sqft"] == 8600

    # 3. Valid rate update -> stage -> wrong PIN -> correct PIN
    r_stage = client.post(
        "/api/send",
        headers={"X-Session-ID": sid_a},
        json={"message": "BSP 8900"},
    )
    assert r_stage.status_code == 200
    assert r_stage.json()["outcome"] == "STAGED"
    m_pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r_stage.json()["reply"])
    assert m_pin is not None
    pin = m_pin.group(1)

    r_wrong = client.post(
        "/api/send",
        headers={"X-Session-ID": sid_a},
        json={"message": "CONFIRM 0000"},
    )
    assert r_wrong.status_code == 200
    assert r_wrong.json()["outcome"] == "INVALID_CODE"

    r_ok = client.post(
        "/api/send",
        headers={"X-Session-ID": sid_a},
        json={"message": f"CONFIRM {pin}"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["outcome"] == "CONFIRMED"
    assert "8,900" in r_ok.json()["reply"]

    # Session B must still be isolated at 8600
    r_b = client.get("/api/state", headers={"X-Session-ID": sid_b})
    assert r_b.status_code == 200
    assert r_b.json()["session_id"] == sid_b
    r_b_status = client.post(
        "/api/send",
        headers={"X-Session-ID": sid_b},
        json={"message": "STATUS"},
    )
    assert r_b_status.status_code == 200
    assert "8,600" in r_b_status.json()["reply"]

    # 4. Reset session A mints a fresh session back at 8600
    r_reset = client.post("/api/reset", headers={"X-Session-ID": sid_a})
    assert r_reset.status_code == 200
    new_sid = r_reset.json()["session_id"]
    assert new_sid != sid_a
    r_new_status = client.post(
        "/api/send",
        headers={"X-Session-ID": new_sid},
        json={"message": "STATUS"},
    )
    assert r_new_status.status_code == 200
    assert "8,600" in r_new_status.json()["reply"]


def test_simulator_rate_limit_and_length_cap(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()

    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    r_long = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "x" * 4097},
    )
    assert r_long.status_code == 422

    for _ in range(sim_mod.RATE_LIMIT_MAX_REQUESTS):
        ok = client.post(
            "/api/send",
            headers={"X-Session-ID": sid},
            json={"message": "hi"},
        )
        assert ok.status_code == 200

    r_limited = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "hi"},
    )
    assert r_limited.status_code == 429
    assert r_limited.json()["error_code"] == "ERR_RATE_LIMITED"
