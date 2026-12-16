"""Tests for structured JSONL logging and scripts/monitor.py."""

import hashlib
import hmac
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import app
from backend.truth_store import TruthStore
from backend.whatsapp_webhook import ensure_webhook_schema, set_store_getter

RAW_SECRET = "monitor-test-secret-999"


def _sign_meta(raw_body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _meta_payload(msg_id: str, text: str, sender: str = "+919999999999") -> bytes:
    return json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "waba-1",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "1234567890"},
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
    ).encode("utf-8")


def test_structured_logging_and_monitor_order(tmp_path, monkeypatch):
    log_file = tmp_path / "huvo.log"
    db_path = tmp_path / "facts.db"
    test_store = TruthStore(db_path=db_path)
    ensure_webhook_schema(db_path)

    monkeypatch.setenv("HUVO_LOG_PATH", str(log_file))
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    set_store_getter(lambda: test_store)

    client = TestClient(app)

    # 1. Invalid signature -> signature_checked valid=False
    bad_body = _meta_payload("m-bad-sig", "BSP 8900")
    r_bad = client.post(
        "/api/v1/webhooks/whatsapp",
        content=bad_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=deadbeef",
        },
    )
    assert r_bad.status_code == 401

    # 2. RERA block -> webhook_received, signature_checked, rera_decision(blocked=True), pin_transition, outbound_routed
    rera_body = _meta_payload("m-rera", "Open parking 4L")
    r_rera = client.post(
        "/api/v1/webhooks/whatsapp",
        content=rera_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(rera_body, RAW_SECRET),
        },
    )
    assert r_rera.status_code == 200
    assert r_rera.json()["processed"][0]["outcome"] == "STATUTORY_BLOCKED"

    # 3. Stage valid rate -> extract PIN from reply -> wrong PIN -> correct PIN
    stage_body = _meta_payload("m-stage", "BSP 8900")
    r_stage = client.post(
        "/api/v1/webhooks/whatsapp",
        content=stage_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(stage_body, RAW_SECRET),
        },
    )
    assert r_stage.status_code == 200
    reply = r_stage.json()["processed"][0]["reply"]
    m_pin = re.search(r"(?:CONFIRM|PIN:)\s+(\d{4})", reply)
    assert m_pin is not None
    pin = m_pin.group(1)

    wrong_body = _meta_payload("m-wrong", "CONFIRM 0000")
    r_wrong = client.post(
        "/api/v1/webhooks/whatsapp",
        content=wrong_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(wrong_body, RAW_SECRET),
        },
    )
    assert r_wrong.status_code == 200
    assert r_wrong.json()["processed"][0]["outcome"] == "INVALID_CODE"

    ok_body = _meta_payload("m-ok", f"CONFIRM {pin}")
    r_ok = client.post(
        "/api/v1/webhooks/whatsapp",
        content=ok_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(ok_body, RAW_SECRET),
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["processed"][0]["outcome"] == "CONFIRMED"

    # Verify JSONL contents & secret/PIN redaction
    raw_log = log_file.read_text(encoding="utf-8")
    assert RAW_SECRET not in raw_log
    assert f"CONFIRM {pin}" not in raw_log

    events = [json.loads(line)["event"] for line in raw_log.splitlines() if line.strip()]
    assert "webhook_received" in events
    assert "signature_checked" in events
    assert "rera_decision" in events
    assert "pin_transition" in events
    assert "db_write" in events
    assert "outbound_routed" in events

    # Run scripts/monitor.py --from-start --once --no-color
    proc = subprocess.run(
        [
            sys.executable,
            str(Path("scripts/monitor.py")),
            "--log-file",
            str(log_file),
            "--from-start",
            "--once",
            "--no-color",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out = proc.stdout
    assert "signature_checked" in out
    assert "rera_decision" in out
    assert "db_write" in out
    assert "outbound_routed" in out
    assert RAW_SECRET not in out
