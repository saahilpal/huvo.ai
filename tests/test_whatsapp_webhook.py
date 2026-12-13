"""Comprehensive isolated tests for $0-cost deterministic WhatsApp webhook."""

import base64
import hashlib
import hmac
import json
import time

import pytest
from app import app
from backend.truth_store import TruthStore
from backend.whatsapp_webhook import (
    _get_db_conn,
    ensure_webhook_schema,
    set_store_getter,
)
from fastapi.testclient import TestClient

RAW_SECRET = "super-secret-webhook-key-123"
WHSEC_SECRET = "whsec_" + base64.b64encode(RAW_SECRET.encode()).decode()
ALT_RAW_SECRET = "rotated-secret-key-456"
ALT_WHSEC = "whsec_" + base64.b64encode(ALT_RAW_SECRET.encode()).decode()


@pytest.fixture()
def webhook_client(tmp_path, monkeypatch):
    db_path = tmp_path / "webhook_facts.db"
    test_store = TruthStore(db_path=db_path)
    test_store.seed_all_fixtures()
    ensure_webhook_schema(db_path)
    set_store_getter(lambda: test_store)
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", f"{WHSEC_SECRET},{RAW_SECRET}")
    monkeypatch.setenv("HUVO_META_VERIFY_TOKEN", "meta-verify-tok")
    yield TestClient(app), test_store
    from app import store as orig_store

    set_store_getter(lambda: orig_store)


def _sign_standard(wh_id: str, ts: int, body: bytes, secret_b64_or_whsec: str) -> str:
    sec = secret_b64_or_whsec.removeprefix("whsec_")
    key = base64.b64decode(sec)
    signed = f"{wh_id}.{ts}.{body.decode('utf-8')}".encode()
    sig = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode(
        "ascii"
    )
    return f"v1,{sig}"


def _sign_meta(body: bytes, secret: str) -> str:
    return (
        "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    )


def _post_std(
    client: TestClient,
    sender: str,
    text: str,
    msg_id: str,
    ts: int | None = None,
    secret: str = WHSEC_SECRET,
):
    ts = ts if ts is not None else int(time.time())
    body = json.dumps({"sender": sender, "text": text, "message_id": msg_id}).encode(
        "utf-8"
    )
    sig = _sign_standard(msg_id, ts, body, secret)
    return client.post(
        "/api/v1/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "webhook-id": msg_id,
            "webhook-timestamp": str(ts),
            "webhook-signature": sig,
        },
    )


def test_standard_webhook_whsec_rotation_replay_and_empty_secret(
    webhook_client, monkeypatch
):
    client, _ = webhook_client
    # Dual-secret rotation
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", f"{ALT_WHSEC},{WHSEC_SECRET}")
    r = _post_std(client, "+919999999999", "HELP", "msg-rot-1", secret=WHSEC_SECRET)
    assert r.status_code == 200
    assert r.json()["outcome"] == "HELP"

    # Replay > 300s rejected
    r_old = _post_std(
        client, "+919999999999", "HELP", "msg-old-1", ts=int(time.time()) - 400
    )
    assert r_old.status_code == 401

    # Empty secret fails closed 503
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", " , ")
    r_no_sec = _post_std(client, "+919999999999", "HELP", "msg-nosec-1")
    assert r_no_sec.status_code == 503


def test_meta_get_verify_and_post_batch_media_stale(webhook_client):
    client, _ = webhook_client
    assert (
        client.get(
            "/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=meta-verify-tok&hub.challenge=98765"
        ).text
        == "98765"
    )
    assert (
        client.get(
            "/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=98765"
        ).status_code
        == 403
    )

    now = int(time.time())
    payload = {
        "entry": [
            {
                "changes": [
                    {"value": {"statuses": [{"id": "st-1", "status": "delivered"}]}},
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "m-audio",
                                    "from": "919999999999",
                                    "type": "audio",
                                    "timestamp": str(now),
                                },
                                {
                                    "id": "m-stale",
                                    "from": "919999999999",
                                    "type": "text",
                                    "timestamp": str(now - 500),
                                    "text": {"body": "BSP 9000"},
                                },
                                {
                                    "id": "m-ok",
                                    "from": "919999999999",
                                    "type": "text",
                                    "timestamp": str(now),
                                    "text": {"body": "STATUS"},
                                },
                            ]
                        }
                    },
                ]
            }
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    r = client.post(
        "/api/v1/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(body, RAW_SECRET),
        },
    )
    assert r.status_code == 200
    proc = r.json()["processed"]
    assert proc[0]["outcome"] == "STATUS_OR_ERROR_IGNORED"
    assert (
        proc[1]["outcome"] == "UNSUPPORTED_MEDIA"
        and "Text-only in v1" in proc[1]["reply"]
    )
    assert proc[2]["outcome"] == "STALE_MESSAGE_REJECTED"
    assert proc[3]["outcome"] == "STATUS"


def test_dual_signature_confusion_and_media_type_mismatch(webhook_client):
    client, _ = webhook_client
    body = json.dumps(
        {"sender": "+919999999999", "text": "BSP 8800", "message_id": "m-dual"}
    ).encode("utf-8")

    # Dual signature headers (Standard + Meta) -> 400
    r_dual = client.post(
        "/api/v1/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "webhook-id": "m-dual",
            "webhook-timestamp": str(int(time.time())),
            "webhook-signature": "v1,dummy",
            "X-Hub-Signature-256": "sha256=deadbeef",
        },
    )
    assert r_dual.status_code == 400

    # Non-JSON media type with Meta header -> 400
    r_media = client.post(
        "/api/v1/webhooks/whatsapp",
        content=b"Body=BSP+8800",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Hub-Signature-256": _sign_meta(b"Body=BSP+8800", RAW_SECRET),
        },
    )
    assert r_media.status_code == 400


def test_e164_whitelist_normalization_compound_statutory_bounds(webhook_client):
    client, _ = webhook_client
    # Unauthorized sender
    r_unauth = _post_std(client, "+911111111111", "BSP 9000", "m-unauth")
    assert r_unauth.json()["outcome"] == "UNAUTHORIZED_SENDER"

    # Compound rejected
    r_comp = _post_std(
        client, "whatsapp:+91 99999-99999", "2BHK sold out & 3BHK BSP 9200", "m-comp"
    )
    assert r_comp.json()["outcome"] == "REJECTED"

    # RERA statutory block
    r_stat = _post_std(
        client, "+919999999999", "Carpet area is now 1400 sqft", "m-stat"
    )
    assert r_stat.json()["outcome"] == "STATUTORY_BLOCKED"

    # NaN / out-of-bounds
    r_nan = _post_std(client, "+919999999999", "BSP NaN", "m-nan")
    assert r_nan.json()["outcome"] == "REJECTED"
    r_oob = _post_std(client, "+919999999999", "BSP 500", "m-oob")
    assert r_oob.json()["outcome"] == "REJECTED"

    # Markdown + NBSP normalization
    r_norm = _post_std(client, "+919999999999", "*BSP*\u00a0_8,900_/-", "m-norm")
    assert r_norm.json()["outcome"] == "STAGED"


def test_fat_finger_bare_yes_pin_lockout_cross_sender_ttl_optimistic_and_idempotency(
    webhook_client,
):
    client, test_store = webhook_client

    # 1. Stage normal update (<20%): 8600 -> 8900, bare YES allowed
    r_s1 = _post_std(client, "+919999999999", "BSP 8900", "m-s1")
    assert r_s1.json()["outcome"] == "STAGED"
    r_yes = _post_std(client, "+919999999999", "YES", "m-yes1")
    assert r_yes.json()["outcome"] == "CONFIRMED"
    assert test_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8900

    # Idempotency on duplicate message_id
    r_dup = _post_std(client, "+919999999999", "BSP 9999", "m-yes1")
    assert r_dup.status_code == 200
    assert r_dup.json()["outcome"] == "DUPLICATE"
    assert test_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8900

    # 2. Fat-finger (>20%): 8900 -> 15000 requires explicit CONFIRM <code>
    r_ff = _post_std(client, "+919999999999", "BSP 15000", "m-ff")
    assert r_ff.json()["outcome"] == "STAGED"
    assert "WARNING: >20%" in r_ff.json()["reply"]
    r_bare = _post_std(client, "+919999999999", "CONFIRM", "m-bare-ff")
    assert r_bare.json()["outcome"] == "FAT_FINGER_CODE_REQUIRED"

    # 3. 3-attempt PIN lockout
    for i in range(1, 4):
        r_bad = _post_std(client, "+919999999999", "CONFIRM 0000", f"m-bad-{i}")
    assert r_bad.json()["outcome"] == "LOCKED"

    # 4. Multiple pending rows -> bare CONFIRM ambiguous
    _post_std(client, "+919999999999", "BSP 9000", "m-p1")
    _post_std(client, "+919999999999", "BSP 9100", "m-p2")
    r_amb = _post_std(client, "+919999999999", "CONFIRM", "m-amb")
    assert r_amb.json()["outcome"] == "AMBIGUOUS_CONFIRM"

    # 5. Optimistic lock CONFLICT_STALE (bump version out-of-band)
    conn = _get_db_conn(test_store.db_path)
    row = conn.execute(
        "SELECT confirm_code FROM whatsapp_pending_actions WHERE status='PENDING' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    code = row["confirm_code"]
    conn.execute(
        "UPDATE projects SET version = version + 1 WHERE project_id = 'PRJ-GGM-79'"
    )
    conn.close()
    r_stale = _post_std(client, "+919999999999", f"CONFIRM {code}", "m-stale-ver")
    assert r_stale.json()["outcome"] == "CONFLICT_STALE"

    # 6. TTL EXPIRED
    conn = _get_db_conn(test_store.db_path)
    conn.execute(
        "UPDATE whatsapp_pending_actions SET expires_at = ? WHERE status = 'PENDING'",
        (time.time() - 10,),
    )
    conn.close()
    r_exp = _post_std(client, "+919999999999", "CONFIRM", "m-exp")
    assert r_exp.json()["outcome"] == "NO_PENDING"


def test_events_endpoint_masks_phone_and_reports_vercel_ephemeral(
    webhook_client, monkeypatch
):
    client, _ = webhook_client
    _post_std(client, "+919999999999", "HELP", "m-ev-1")
    monkeypatch.setenv("VERCEL", "1")
    r = client.get("/api/v1/webhooks/whatsapp/events")
    assert r.status_code == 200
    d = r.json()
    assert d["storage_mode"] == "ephemeral_tmp"
    assert d["events"][0]["sender_masked"].startswith("+91•")
    assert "9999999999" not in json.dumps(d)


def test_price_history_atomic_version_and_otp_redaction(webhook_client, monkeypatch):
    import app as app_module

    client, test_store = webhook_client
    monkeypatch.setattr(app_module, "store", test_store)

    r_stage = _post_std(client, "+919999999999", "BSP 8900", "m-hist-1")
    assert r_stage.json()["outcome"] == "STAGED"

    # GET /events must redact the 4-digit CONFIRM OTP from reply_preview
    ev_resp = client.get("/api/v1/webhooks/whatsapp/events?project_id=PRJ-GGM-79")
    assert ev_resp.status_code == 200
    assert "CONFIRM ••••" in ev_resp.json()["events"][0]["reply_preview"]

    r_conf = _post_std(client, "+919999999999", "YES", "m-hist-2")
    assert r_conf.json()["outcome"] == "CONFIRMED"

    proj = test_store.get_project("PRJ-GGM-79")
    assert proj["active_bsp_rate_sqft"] == 8900

    hist_resp = client.get("/api/v1/projects/PRJ-GGM-79/history?canonical=true")
    assert hist_resp.status_code == 200
    hist = hist_resp.json()["history"]
    assert len(hist) >= 2
    latest = hist[0]
    assert latest["old_value_dec"] == "8600"
    assert latest["new_value_dec"] == "8900"
    assert latest["source"] == "whatsapp_webhook"
    assert latest["project_version"] == proj["version"]


def test_non_bsp_numbers_and_markdown_statutory_blocked(webhook_client):
    client, _ = webhook_client
    r_flat = _post_std(client, "+919999999999", "Flat 1204 enquiry", "m-flat-1")
    assert r_flat.json()["outcome"] == "UNRECOGNIZED"

    r_stat = _post_std(client, "+919999999999", "*carpet area: 1300*", "m-stat-1")
    assert r_stat.json()["outcome"] == "STATUTORY_BLOCKED"


def test_env_driven_authorized_senders_deactivates_removed(webhook_client, monkeypatch):
    client, _ = webhook_client
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+918888888888")
    r_old = _post_std(client, "+919999999999", "HELP", "m-auth-old")
    assert r_old.json()["outcome"] == "UNAUTHORIZED_SENDER"
    r_new = _post_std(client, "+918888888888", "HELP", "m-auth-new")
    assert r_new.json()["outcome"] == "HELP"


def _post_meta_text(
    client,
    sender: str,
    text: str,
    msg_id: str,
    phone_number_id: str = "106540352242922",
):
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {
                                "phone_number_id": phone_number_id,
                                "display_phone_number": "15550783881",
                            },
                            "messages": [
                                {
                                    "id": msg_id,
                                    "from": sender,
                                    "type": "text",
                                    "timestamp": str(int(time.time())),
                                    "text": {"body": text},
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    return client.post(
        "/api/v1/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(body, RAW_SECRET),
        },
    )


def test_meta_two_way_reply_sends_and_skips_when_unset(webhook_client, monkeypatch):
    client, _ = webhook_client
    import httpx

    calls = []

    class DummyResp:
        status_code = 200
        text = '{"messages":[{"id":"wamid.mock.1"}]}'

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return DummyResp()

    monkeypatch.setattr(httpx, "post", fake_post)

    # 1. Token unset -> no outbound HTTP call, webhook still succeeds
    monkeypatch.delenv("HUVO_META_ACCESS_TOKEN", raising=False)
    r_unset = _post_meta_text(client, "919999999999", "HELP", "meta-unset-1")
    assert r_unset.status_code == 200
    assert r_unset.json()["processed"][0]["outcome"] == "HELP"
    assert calls == []

    # 2. Token set -> BSP 8900 triggers outbound reply with CONFIRM <code> and persists wamid + accepted status
    monkeypatch.setenv("HUVO_META_ACCESS_TOKEN", "meta-secret-token-xyz")
    r_bsp = _post_meta_text(
        client, "919999999999", "BSP 8900", "meta-bsp-1", phone_number_id="555123456"
    )
    assert r_bsp.status_code == 200
    proc = r_bsp.json()["processed"][0]
    assert proc["outcome"] == "STAGED"
    assert "CONFIRM" in proc["reply"]
    assert "meta-secret-token-xyz" not in r_bsp.text

    ev_after_send = client.get(
        "/api/v1/webhooks/whatsapp/events?project_id=PRJ-GGM-79"
    ).json()
    assert ev_after_send["canonical_bsp_rate_sqft"] == 8600
    staged_ev = next(
        e for e in ev_after_send["events"] if e["message_id"] == "meta-bsp-1"
    )
    assert staged_ev["outbound_wamid"] == "wamid.mock.1"
    assert staged_ev["reply_http_status"] == 200
    assert staged_ev["delivery_status"] == "accepted"

    # 2b. Async Meta statuses[] failure (131031) updates matching outbound_wamid row in SQLite
    status_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [
                                {
                                    "id": "wamid.mock.1",
                                    "status": "failed",
                                    "errors": [
                                        {
                                            "code": 131031,
                                            "title": "Business Account locked",
                                            "error_data": {
                                                "details": "Business account has been locked."
                                            },
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    status_body = json.dumps(status_payload).encode("utf-8")
    r_st = client.post(
        "/api/v1/webhooks/whatsapp",
        content=status_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(status_body, RAW_SECRET),
        },
    )
    assert r_st.status_code == 200
    ev_after_fail = client.get(
        "/api/v1/webhooks/whatsapp/events?project_id=PRJ-GGM-79"
    ).json()
    failed_ev = next(
        e for e in ev_after_fail["events"] if e["message_id"] == "meta-bsp-1"
    )
    assert failed_ev["delivery_status"] == "failed"
    assert failed_ev["delivery_error_code"] == 131031
    assert "Business Account locked" in failed_ev["delivery_error_detail"]

    assert len(calls) == 1
    c = calls[0]
    assert c["url"] == "https://graph.facebook.com/v25.0/555123456/messages"
    assert c["timeout"] == 2.5
    assert c["headers"]["Authorization"] == "Bearer meta-secret-token-xyz"
    assert c["json"]["messaging_product"] == "whatsapp"
    assert c["json"]["to"] == "919999999999"
    assert c["json"]["type"] == "text"
    assert "CONFIRM" in c["json"]["text"]["body"]

    # 3. Duplicate and unauthorized sender do NOT trigger outbound HTTP calls
    r_dup = _post_meta_text(
        client, "919999999999", "BSP 8900", "meta-bsp-1", phone_number_id="555123456"
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["processed"][0]["outcome"] == "DUPLICATE"

    r_unauth = _post_meta_text(
        client, "917777777777", "HELP", "meta-unauth-1", phone_number_id="555123456"
    )
    assert r_unauth.status_code == 200
    assert r_unauth.json()["processed"][0]["outcome"] == "UNAUTHORIZED_SENDER"
    assert len(calls) == 1


def test_meta_two_way_reply_failure_does_not_break_ack_or_commit_and_no_secret_leak(
    webhook_client, monkeypatch, caplog
):
    client, test_store = webhook_client
    import logging

    import httpx

    caplog.set_level(logging.WARNING)
    secret_tok = "EAAG-super-secret-token-999"
    monkeypatch.setenv("HUVO_META_ACCESS_TOKEN", secret_tok)

    # Case A: Graph API returns 500
    class ErrResp:
        status_code = 500
        text = '{"error":{"message":"internal"}}'

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: ErrResp())
    r_500 = _post_meta_text(client, "919999999999", "BSP 8900", "meta-err-500")
    assert r_500.status_code == 200
    assert r_500.json()["processed"][0]["outcome"] == "STAGED"
    assert secret_tok not in r_500.text

    # Verify SQLite state was still committed (event + pending action exist)
    ev = client.get("/api/v1/webhooks/whatsapp/events?project_id=PRJ-GGM-79").json()
    assert any(
        e["message_id"] == "meta-err-500" and e["outcome"] == "STAGED"
        for e in ev["events"]
    )
    assert any(
        p["new_value_dec"] == "8900" and p["status"] == "PENDING"
        for p in ev["pending_actions"]
    )

    # Case B: Network timeout exception
    def raise_timeout(*a, **kw):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(httpx, "post", raise_timeout)
    r_to = _post_meta_text(client, "919999999999", "HELP", "meta-err-timeout")
    assert r_to.status_code == 200
    assert r_to.json()["processed"][0]["outcome"] == "HELP"
    assert secret_tok not in r_to.text

    # Verify logs never leak the token or unmasked phone number
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert secret_tok not in log_text
    assert "919999999999" not in log_text
    assert test_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8600


def test_meta_statuses_error_131031_logged_without_reply(
    webhook_client, monkeypatch, caplog
):
    client, _ = webhook_client
    import logging

    import httpx

    caplog.set_level(logging.WARNING)
    called = False

    def fail_if_called(*a, **kw):
        nonlocal called
        called = True
        raise AssertionError("Outbound reply must not run on statuses[]")

    monkeypatch.setattr(httpx, "post", fail_if_called)
    monkeypatch.setenv("HUVO_META_ACCESS_TOKEN", "meta-secret-token-xyz")

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [
                                {
                                    "id": "wamid.test.131031",
                                    "status": "failed",
                                    "errors": [
                                        {
                                            "code": 131031,
                                            "title": "Business Account locked",
                                            "error_data": {
                                                "details": "Business account has been locked."
                                            },
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    r = client.post(
        "/api/v1/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(body, RAW_SECRET),
        },
    )
    assert r.status_code == 200
    assert r.json()["processed"][0]["outcome"] == "STATUS_OR_ERROR_IGNORED"
    assert not called
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "131031" in log_text
    assert "Business Account locked" in log_text


def test_meta_bare_yes_requires_delivered_status_and_lock_returns_503(
    webhook_client, monkeypatch
):
    client, test_store = webhook_client
    import sqlite3

    import backend.whatsapp_webhook as ww
    import httpx

    class OkResp:
        status_code = 200
        text = '{"messages":[{"id":"wamid.deliv.1"}]}'

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: OkResp())
    monkeypatch.setenv("HUVO_META_ACCESS_TOKEN", "meta-secret-token-xyz")

    # 1. Stage via Meta -> delivery_status is 'accepted' (not yet 'delivered')
    r_st = _post_meta_text(client, "919999999999", "BSP 8900", "meta-gate-1")
    assert r_st.json()["processed"][0]["outcome"] == "STAGED"

    # 2. Bare YES must be rejected until delivery_status is delivered/read
    r_yes_early = _post_meta_text(client, "919999999999", "YES", "meta-gate-2")
    assert (
        r_yes_early.json()["processed"][0]["outcome"]
        == "DELIVERY_UNCONFIRMED_CODE_REQUIRED"
    )
    assert test_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8600

    # 3. Simulate Meta delivered status webhook
    deliv_body = json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "statuses": [
                                    {"id": "wamid.deliv.1", "status": "delivered"}
                                ]
                            }
                        }
                    ]
                }
            ]
        }
    ).encode("utf-8")
    r_dlv = client.post(
        "/api/v1/webhooks/whatsapp",
        content=deliv_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(deliv_body, RAW_SECRET),
        },
    )
    assert r_dlv.status_code == 200

    # 4. Now bare YES succeeds
    r_yes_ok = _post_meta_text(client, "919999999999", "YES", "meta-gate-3")
    assert r_yes_ok.json()["processed"][0]["outcome"] == "CONFIRMED"
    assert test_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8900

    # 5. Transient SQLite lock returns HTTP 503
    def raise_locked(*a, **kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ww, "_process_single_message", raise_locked)
    r_503 = _post_std(client, "+919999999999", "HELP", "m-lock-503")
    assert r_503.status_code == 503

    # 6. Meta message missing timestamp is rejected
    no_ts_body = json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "id": "m-no-ts",
                                        "from": "919999999999",
                                        "type": "text",
                                        "text": {"body": "HELP"},
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }
    ).encode("utf-8")
    r_nots = client.post(
        "/api/v1/webhooks/whatsapp",
        content=no_ts_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_meta(no_ts_body, RAW_SECRET),
        },
    )
    assert r_nots.status_code == 200
    assert r_nots.json()["processed"][0]["outcome"] == "MISSING_TIMESTAMP"
