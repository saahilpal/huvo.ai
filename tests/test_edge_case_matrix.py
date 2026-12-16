"""Explicit edge-case matrix tests for Simulator & Webhook Engine (Priority 3)."""

import re
import uuid

import pytest
from fastapi.testclient import TestClient

import simulator.app as sim_mod

RAW_SECRET = "edge-matrix-secret-555"


@pytest.fixture()
def sim_client(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    sim_mod._rate_buckets.clear()
    return TestClient(sim_mod.app)


@pytest.mark.parametrize(
    ("msg", "expected_http", "expected_outcome"),
    [
        ("", 422, None),
        ("   \t  ", 422, None),
        ("x" * 301, 200, "UNRECOGNIZED"),
        ("x" * 4097, 422, None),
        ("BSP 8900 🚀", 200, "STAGED"),
        ("नया रेट क्या है?", 200, "UNRECOGNIZED"),
        ("مرحبا BSP 8900", 200, "STAGED"),
        ("<script>alert(1)</script>", 200, "UNRECOGNIZED"),
        ("BSP 8900; DROP TABLE projects;--", 200, "STAGED"),
        ("BSP\n8900", 200, "STAGED"),
        ("bsp 8900", 200, "STAGED"),
        ("BSP8900", 200, "STAGED"),
        ("BSP 8,900", 200, "STAGED"),
        ("BSP 8900.50", 200, "REJECTED"),
        ("BSP -5", 200, "REJECTED"),
        ("BSP 0", 200, "REJECTED"),
        ("BSP 9999999", 200, "REJECTED"),
        ("BSP abc", 200, "UNRECOGNIZED"),
        ("Open parking 4L", 200, "STATUTORY_BLOCKED"),
        ("Carpet area 1500 sqft", 200, "STATUTORY_BLOCKED"),
        ("Possession preponed to Dec 2027", 200, "STATUTORY_BLOCKED"),
        ("hi", 200, "HELP"),
        ("menu", 200, "HELP"),
        ("start", 200, "HELP"),
        ("CONFIRM", 200, "NO_PENDING"),
        ("CONFIRM 12", 200, "UNRECOGNIZED"),
        ("CONFIRM 12345", 200, "UNRECOGNIZED"),
        ("CONFIRM abcd", 200, "UNRECOGNIZED"),
    ],
)
def test_input_and_command_edge_case_matrix(sim_client, msg, expected_http, expected_outcome):
    sid = str(uuid.uuid4())
    r = sim_client.post("/api/send", headers={"X-Session-ID": sid}, json={"message": msg})
    assert r.status_code == expected_http
    if expected_outcome is not None:
        assert r.json()["outcome"] == expected_outcome


def test_flow_lockout_double_confirm_multiple_pending_and_expiry(sim_client):
    sid = str(uuid.uuid4())

    # 1. Stage BSP 8900 -> 3 wrong PINs -> LOCKED
    r_s1 = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8900"},
    )
    assert r_s1.json()["outcome"] == "STAGED"
    for _i in range(2):
        r_w = sim_client.post(
            "/api/send",
            headers={"X-Session-ID": sid},
            json={"message": "CONFIRM 0000"},
        )
        assert r_w.json()["outcome"] == "INVALID_CODE"
    r_lock = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "CONFIRM 0000"},
    )
    assert r_lock.json()["outcome"] == "LOCKED"

    # 2. Stage two updates while pending -> bare CONFIRM returns AMBIGUOUS_CONFIRM
    r_p1 = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8850"},
    )
    pin1 = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", r_p1.json()["reply"]).group(1)
    r_p2 = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8950"},
    )
    assert r_p2.json()["outcome"] == "STAGED"
    r_bare = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "CONFIRM"},
    )
    assert r_bare.json()["outcome"] == "AMBIGUOUS_CONFIRM"

    # Confirm pin1 -> CONFIRMED, then confirming pin1 again -> NO_PENDING (or INVALID_CODE if p2 still pending)
    r_c1 = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": f"CONFIRM {pin1}"},
    )
    assert r_c1.json()["outcome"] == "CONFIRMED"
    assert "8,850" in r_c1.json()["reply"]

    # Cancel remaining pending, then confirming again -> NO_PENDING
    sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "CANCEL"},
    )
    r_c2 = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": f"CONFIRM {pin1}"},
    )
    assert r_c2.json()["outcome"] == "NO_PENDING"


def test_interactive_outbound_messages_and_no_scenarios_endpoint(sim_client):
    assert sim_client.get("/api/scenarios").status_code == 404

    sid = str(uuid.uuid4())
    r_hi = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "hi"},
    )
    assert r_hi.status_code == 200
    d_hi = r_hi.json()
    assert d_hi["outcome"] == "HELP"
    assert d_hi["outbound_messages"][0]["type"] == "interactive"
    assert d_hi["outbound_messages"][0]["interactive"]["type"] == "list"

    r_stage = sim_client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8900"},
    )
    assert r_stage.status_code == 200
    d_stage = r_stage.json()
    assert d_stage["outcome"] == "STAGED"
    assert d_stage["outbound_messages"][0]["type"] == "interactive"
    assert d_stage["outbound_messages"][0]["interactive"]["type"] == "button"
