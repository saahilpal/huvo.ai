"""Unit tests for the standalone WhatsApp Simulator proxy."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Header, Request, Response
from fastapi.testclient import TestClient

SIMULATOR_DIR = Path(__file__).resolve().parents[1]
if str(SIMULATOR_DIR) not in sys.path:
    sys.path.insert(0, str(SIMULATOR_DIR))

import app as sim_app  # noqa: E402


def _make_mock_engine(
    secret: str = "test-secret-123",
    outbound_messages: list[dict[str, Any]] | None = None,
    reply_text: str = "Mock engine reply",
    outcome: str = "HELP",
    snapshot_to_set: str = "snap-token-abc",
    status_code: int = 200,
) -> tuple[FastAPI, list[dict[str, Any]]]:
    """Create a minimal ASGI mock engine that records incoming webhook requests."""
    recorded: list[dict[str, Any]] = []
    engine = FastAPI()

    @engine.post("/api/v1/webhooks/whatsapp")
    async def receive_webhook(
        request: Request,
        response: Response,
        x_hub_signature_256: str = Header(default=""),
        x_session_id: str = Header(default=""),
        x_huvo_snapshot: str = Header(default=""),
    ):
        raw = await request.body()
        expected_sig = "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        sig_valid = hmac.compare_digest(expected_sig, x_hub_signature_256)
        payload = json.loads(raw.decode("utf-8"))
        recorded.append(
            {
                "raw": raw,
                "sig_valid": sig_valid,
                "x_hub_signature_256": x_hub_signature_256,
                "x_session_id": x_session_id,
                "x_huvo_snapshot": x_huvo_snapshot,
                "payload": payload,
            }
        )
        if status_code >= 400:
            response.status_code = status_code
            return {"status": "error", "detail": "rejected"}

        if snapshot_to_set:
            response.headers["X-Huvo-Snapshot"] = snapshot_to_set

        msg_id = payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"]
        item: dict[str, Any] = {
            "message_id": msg_id,
            "outcome": outcome,
            "reply": reply_text,
        }
        if outbound_messages is not None:
            item["outbound_messages"] = outbound_messages

        return {
            "status": "ok",
            "provider": "hmac_sha256",
            "processed": [item],
            "session_expired": False,
        }

    return engine, recorded


@pytest.fixture(autouse=True)
def _reset_env_and_rate_limits(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", "test-secret-123,old-secret")
    monkeypatch.delenv("VERCEL", raising=False)
    sim_app._rate_buckets.clear()
    sim_app.app.state.engine_asgi_app = None
    yield
    sim_app._rate_buckets.clear()
    sim_app.app.state.engine_asgi_app = None


def test_scenarios_endpoint_removed():
    client = TestClient(sim_app.app)
    resp = client.get("/api/scenarios")
    assert resp.status_code == 404


def test_health_and_security_headers():
    client = TestClient(sim_app.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ONLINE"
    assert data["simulator_mode"] is True
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    csp = resp.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp


def test_disabled_mode_blocks_send_and_reset(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SIMULATOR_MODE", "false")
    client = TestClient(sim_app.app)

    send_resp = client.post("/api/send", json={"message": "hi"})
    assert send_resp.status_code == 403
    assert send_resp.json()["error_code"] == "ERR_SIMULATOR_DISABLED"

    reset_resp = client.post("/api/reset", json={})
    assert reset_resp.status_code == 403
    assert reset_resp.json()["error_code"] == "ERR_SIMULATOR_DISABLED"


def test_send_text_signs_raw_bytes_and_forwards_cookies():
    outbound = [
        {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": "+919999999999",
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": "Choose an action"},
                "action": {
                    "buttons": [{"type": "reply", "reply": {"id": "action:confirm", "title": "Confirm Update"}}]
                },
            },
        }
    ]
    engine, recorded = _make_mock_engine(outbound_messages=outbound)
    sim_app.app.state.engine_asgi_app = engine

    sid = str(uuid.uuid4())
    client = TestClient(sim_app.app)
    client.cookies.set("huvo_sim_state", "prior-snap-xyz")

    resp = client.post("/api/send", json={"type": "text", "message": "hi", "session_id": sid})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["session_id"] == sid
    assert data["webhook_http_status"] == 200
    assert data["session_expired"] is False
    assert data["message_id"].startswith("wamid.sim.")
    assert isinstance(data["latency_ms"], float)
    assert data["outbound_messages"] == outbound

    assert len(recorded) == 1
    rec = recorded[0]
    assert rec["sig_valid"] is True
    assert rec["x_session_id"] == sid
    assert rec["x_huvo_snapshot"] == "prior-snap-xyz"
    # Compact JSON serialization check
    assert b": " not in rec["raw"]
    assert b", " not in rec["raw"]
    msg = rec["payload"]["entry"][0]["changes"][0]["value"]["messages"][0]
    assert msg["type"] == "text"
    assert msg["text"]["body"] == "hi"

    # Cookie set on response
    set_cookie = resp.headers.get("set-cookie", "")
    assert "huvo_sim_state=snap-token-abc" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie.lower() or "samesite=lax" in set_cookie.lower()


def test_send_text_fallback_when_outbound_messages_absent():
    engine, _ = _make_mock_engine(outbound_messages=None, reply_text="Plain fallback reply")
    sim_app.app.state.engine_asgi_app = engine

    client = TestClient(sim_app.app)
    resp = client.post("/api/send", json={"message": "hello"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["outbound_messages"]) == 1
    fb = data["outbound_messages"][0]
    assert fb["type"] == "text"
    assert fb["text"]["body"] == "Plain fallback reply"
    assert fb["text"]["preview_url"] is False


def test_send_interactive_button_reply():
    engine, recorded = _make_mock_engine(outbound_messages=[])
    sim_app.app.state.engine_asgi_app = engine

    client = TestClient(sim_app.app)
    resp = client.post(
        "/api/send",
        json={
            "type": "interactive",
            "interaction_type": "button_reply",
            "id": "action:confirm",
            "title": "Confirm Update",
        },
    )
    assert resp.status_code == 200
    assert len(recorded) == 1
    assert recorded[0]["sig_valid"] is True
    msg = recorded[0]["payload"]["entry"][0]["changes"][0]["value"]["messages"][0]
    assert msg["type"] == "interactive"
    assert msg["interactive"] == {
        "type": "button_reply",
        "button_reply": {"id": "action:confirm", "title": "Confirm Update"},
    }


def test_send_interactive_list_reply():
    engine, recorded = _make_mock_engine(outbound_messages=[])
    sim_app.app.state.engine_asgi_app = engine

    client = TestClient(sim_app.app)
    resp = client.post(
        "/api/send",
        json={
            "type": "interactive",
            "interaction_type": "list_reply",
            "id": "menu:update_rate",
            "title": "Update Rate / Fee",
            "description": "Stage a BSP or fee change",
        },
    )
    assert resp.status_code == 200
    assert len(recorded) == 1
    assert recorded[0]["sig_valid"] is True
    msg = recorded[0]["payload"]["entry"][0]["changes"][0]["value"]["messages"][0]
    assert msg["type"] == "interactive"
    assert msg["interactive"] == {
        "type": "list_reply",
        "list_reply": {
            "id": "menu:update_rate",
            "title": "Update Rate / Fee",
            "description": "Stage a BSP or fee change",
        },
    }


def test_invalid_session_uuid_rejected():
    client = TestClient(sim_app.app)
    resp = client.post("/api/send", json={"message": "hi", "session_id": "not-a-uuid"})
    assert resp.status_code == 400
    assert resp.json()["error_code"] == "ERR_INVALID_SESSION_ID"


def test_rate_limit_enforced():
    engine, _ = _make_mock_engine()
    sim_app.app.state.engine_asgi_app = engine
    client = TestClient(sim_app.app)

    for _ in range(sim_app.RATE_LIMIT_MAX_REQUESTS):
        r = client.post("/api/send", json={"message": "hi"})
        assert r.status_code == 200

    blocked = client.post("/api/send", json={"message": "hi"})
    assert blocked.status_code == 429
    assert blocked.json()["error_code"] == "ERR_RATE_LIMITED"


def test_reset_clears_snapshot_cookie_and_rotates_session():
    client = TestClient(sim_app.app)
    client.cookies.set("huvo_sim_state", "old-snap")
    resp = client.post("/api/reset", json={})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    uuid.UUID(data["session_id"])
    assert "canonical_bsp_rate_sqft" not in data
    set_cookie = resp.headers.get("set-cookie", "")
    assert "huvo_sim_state=" in set_cookie


def test_index_html_has_meta_description_and_favicon():
    client = TestClient(sim_app.app)
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    assert '<meta name="description"' in html
    assert '<link rel="icon"' in html
    assert "data:image/svg+xml" in html


def test_cookie_secure_flag_respects_x_forwarded_proto_https(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    engine, _ = _make_mock_engine()
    sim_app.app.state.engine_asgi_app = engine
    client = TestClient(sim_app.app)

    resp_http = client.post("/api/send", json={"message": "hi"})
    assert resp_http.status_code == 200
    assert "Secure" not in resp_http.headers.get("set-cookie", "")

    resp_https = client.post(
        "/api/send",
        headers={"X-Forwarded-Proto": "https"},
        json={"message": "hi"},
    )
    assert resp_https.status_code == 200
    assert "secure" in resp_https.headers.get("set-cookie", "").lower()


def test_rate_limit_uses_x_forwarded_for_first_ip():
    engine, _ = _make_mock_engine()
    sim_app.app.state.engine_asgi_app = engine
    client = TestClient(sim_app.app)

    for _ in range(sim_app.RATE_LIMIT_MAX_REQUESTS):
        r = client.post("/api/send", headers={"X-Forwarded-For": "203.0.113.10, 10.0.0.1"}, json={"message": "hi"})
        assert r.status_code == 200

    blocked = client.post("/api/send", headers={"X-Forwarded-For": "203.0.113.10, 10.0.0.1"}, json={"message": "hi"})
    assert blocked.status_code == 429

    # Different visitor behind same proxy must NOT be blocked
    other = client.post("/api/send", headers={"X-Forwarded-For": "203.0.113.99, 10.0.0.1"}, json={"message": "hi"})
    assert other.status_code == 200
