"""Security hardening verification suite (Priority 2)."""

import uuid

from fastapi.testclient import TestClient

import simulator.app as sim_mod
from app import app
from backend.structured_logger import log_webhook_event

RAW_SECRET = "sec-hardening-secret-777"


def test_security_headers_and_no_inline_script_csp():
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert r.headers["x-frame-options"] == "DENY"
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self';" in csp
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]


def test_webhook_body_size_limit_and_malformed_signatures(monkeypatch):
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    client = TestClient(app)

    # >256 KB body rejected with 413
    oversized = b'{"x":"' + (b"a" * 270_000) + b'"}'
    r_big = client.post(
        "/api/v1/webhooks/whatsapp",
        content=oversized,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=abc",
        },
    )
    assert r_big.status_code == 413
    assert r_big.json()["error_code"] == "ERR_PAYLOAD_TOO_LARGE"

    # Missing signature -> 401
    r_miss = client.post(
        "/api/v1/webhooks/whatsapp",
        content=b"{}",
        headers={"Content-Type": "application/json"},
    )
    assert r_miss.status_code == 401

    # Malformed signature (no sha256= prefix) -> 401
    r_mal = client.post(
        "/api/v1/webhooks/whatsapp",
        content=b"{}",
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "md5=1234"},
    )
    assert r_mal.status_code == 401

    # Valid prefix but wrong HMAC digest -> 401
    r_bad_hmac = client.post(
        "/api/v1/webhooks/whatsapp",
        content=b"{}",
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=0000deadbeef",
        },
    )
    assert r_bad_hmac.status_code == 401


def test_simulator_strict_schema_and_control_char_rejection(monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    sim_mod._rate_buckets.clear()
    client = TestClient(sim_mod.app)
    sid = str(uuid.uuid4())

    # Attempt to forge sender or override simulator_mode -> 422
    r_forge = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8900", "sender": "+910000000000"},
    )
    assert r_forge.status_code == 422

    # Control characters (null byte) -> 422
    r_ctrl = client.post(
        "/api/send",
        headers={"X-Session-ID": sid},
        json={"message": "BSP 8900\x00"},
    )
    assert r_ctrl.status_code == 422
    assert r_ctrl.json()["error_code"] == "ERR_INVALID_CHARSET"


def test_error_responses_never_leak_stack_traces_or_secrets(monkeypatch):
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    client = TestClient(app)

    r_404 = client.get("/api/v1/projects/PRJ-DOES-NOT-EXIST")
    assert r_404.status_code == 404
    body = r_404.text
    assert "Traceback" not in body
    assert "/Users/" not in body
    assert RAW_SECRET not in body


def test_logs_never_contain_secrets_tokens_signatures_or_pins(monkeypatch, tmp_path):
    log_file = tmp_path / "huvo.log"
    monkeypatch.setenv("HUVO_LOG_PATH", str(log_file))
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("ADMIN_TOKEN", "admin-super-secret-99")

    log_webhook_event(
        "pin_transition",
        "corr-sec-1",
        raw_text="CONFIRM 7391",
        auth="Bearer secret-bearer-token-xyz",
        webhook_secret=RAW_SECRET,
        token="admin-super-secret-99",
    )
    content = log_file.read_text(encoding="utf-8")
    assert RAW_SECRET not in content
    assert "secret-bearer-token-xyz" not in content
    assert "admin-super-secret-99" not in content
    assert "7391" not in content
