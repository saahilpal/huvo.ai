"""Regression tests for Priority 2 cross-project isolation in WhatsApp webhook & simulator."""

import hashlib
import hmac
import json
import time
import uuid

from fastapi.testclient import TestClient

from app import app


def _sign_meta(secret: str, payload: dict) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return raw, {"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"}


def _meta_text_payload(sender: str, text: str, msg_id: str) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "15550000000", "phone_number_id": "pn-1"},
                            "messages": [
                                {
                                    "from": sender,
                                    "id": msg_id,
                                    "timestamp": str(int(time.time())),
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def _meta_interactive_payload(sender: str, inter_id: str, title: str, msg_id: str) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "15550000000", "phone_number_id": "pn-1"},
                            "messages": [
                                {
                                    "from": sender,
                                    "id": msg_id,
                                    "timestamp": str(int(time.time())),
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "list_reply",
                                        "list_reply": {"id": inter_id, "title": title},
                                    },
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def test_cross_project_pending_updates_and_staging_isolated(monkeypatch):
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", "test-secret-123")
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    monkeypatch.setenv("SIMULATOR_MODE", "true")

    client = TestClient(app)
    sid = str(uuid.uuid4())
    sender = "+919999999999"

    # 1. Switch to PRJ-GGM-79 and stage BSP 8800
    raw1, h1 = _sign_meta(
        "test-secret-123",
        _meta_interactive_payload(sender, "project:PRJ-GGM-79", "Sector 79", f"m1-{sid}"),
    )
    h1["X-Session-ID"] = sid
    assert client.post("/api/v1/webhooks/whatsapp", content=raw1, headers=h1).status_code == 200

    raw2, h2 = _sign_meta("test-secret-123", _meta_text_payload(sender, "BSP 8800", f"m2-{sid}"))
    h2["X-Session-ID"] = sid
    r2 = client.post("/api/v1/webhooks/whatsapp", content=raw2, headers=h2)
    assert r2.status_code == 200
    d2 = r2.json()["processed"][0]
    assert d2["outcome"] == "STAGED"
    assert "Sector 79" in d2["reply"]

    # 2. Switch to PRJ-NOI-150 and check Pending Updates -> must NOT leak PRJ-GGM-79 pending update
    raw3, h3 = _sign_meta(
        "test-secret-123",
        _meta_interactive_payload(sender, "project:PRJ-NOI-150", "Green Meadows", f"m3-{sid}"),
    )
    h3["X-Session-ID"] = sid
    assert client.post("/api/v1/webhooks/whatsapp", content=raw3, headers=h3).status_code == 200

    raw4, h4 = _sign_meta(
        "test-secret-123",
        _meta_interactive_payload(sender, "menu:pending", "Pending Updates", f"m4-{sid}"),
    )
    h4["X-Session-ID"] = sid
    r4 = client.post("/api/v1/webhooks/whatsapp", content=raw4, headers=h4)
    assert r4.status_code == 200
    d4 = r4.json()["processed"][0]
    assert d4["outcome"] == "NO_PENDING"
    assert "Sector 79" not in d4["reply"]

    # 3. Check /events?project_id=PRJ-NOI-150 does not return PRJ-GGM-79 pending actions
    ev_noi = client.get("/api/v1/webhooks/whatsapp/events?project_id=PRJ-NOI-150", headers={"X-Session-ID": sid}).json()
    assert all(p["project_id"] == "PRJ-NOI-150" for p in ev_noi["pending_actions"])
