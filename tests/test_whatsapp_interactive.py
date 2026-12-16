"""TDD tests for Meta Cloud API interactive messages, outbound builder, guided wizard, and 30-min sealed state."""

import hashlib
import hmac
import json
import re
import time
import uuid

import pytest
from fastapi.testclient import TestClient

import app as app_mod
from backend.session_store import (
    export_session_snapshot,
    rehydrate_session_store,
    seal_session_snapshot,
    unseal_session_snapshot,
)
from backend.truth_store import TruthStore
from backend.whatsapp_webhook import ensure_webhook_schema, set_store_getter

RAW_SECRET = "interactive-webhook-secret-123"


@pytest.fixture()
def interactive_client(tmp_path, monkeypatch):
    db_path = tmp_path / "interactive_facts.db"
    test_store = TruthStore(db_path=db_path)
    test_store.seed_all_fixtures()
    ensure_webhook_schema(db_path)
    set_store_getter(lambda: test_store)
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    yield TestClient(app_mod.app), test_store
    set_store_getter(lambda: app_mod.store)


def _post_meta(
    client: TestClient,
    msg_obj: dict,
    headers_extra: dict | None = None,
):
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [msg_obj],
                        },
                    }
                ],
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = "sha256=" + hmac.new(RAW_SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": sig,
    }
    if headers_extra:
        headers.update(headers_extra)
    return client.post("/api/v1/webhooks/whatsapp", content=raw, headers=headers)


def _assert_meta_limits(outbound_messages: list[dict], expected_to: str):
    assert isinstance(outbound_messages, list) and len(outbound_messages) >= 1
    for m in outbound_messages:
        assert m["messaging_product"] == "whatsapp"
        assert m["recipient_type"] == "individual"
        assert m["to"] == expected_to
        if m["type"] == "text":
            assert len(m["text"]["body"]) <= 4096
            assert m["text"].get("preview_url") is False
        elif m["type"] == "interactive":
            inter = m["interactive"]
            assert len(inter["body"]["text"]) <= 1024
            if "header" in inter:
                assert len(inter["header"]["text"]) <= 60
            if "footer" in inter:
                assert len(inter["footer"]["text"]) <= 60
            if inter["type"] == "button":
                buttons = inter["action"]["buttons"]
                assert 1 <= len(buttons) <= 3
                for b in buttons:
                    assert len(b["reply"]["id"]) <= 256
                    assert len(b["reply"]["title"]) <= 20
            elif inter["type"] == "list":
                assert len(inter["action"]["button"]) <= 20
                total_rows = 0
                for sec in inter["action"]["sections"]:
                    if "title" in sec:
                        assert len(sec["title"]) <= 24
                    for r in sec["rows"]:
                        total_rows += 1
                        assert len(r["id"]) <= 200
                        assert len(r["title"]) <= 24
                        if "description" in r:
                            assert len(r["description"]) <= 72
                assert 1 <= total_rows <= 10
        else:
            pytest.fail(f"Unsupported outbound type: {m['type']}")


def test_interactive_greeting_returns_main_menu_and_valid_meta_envelope(interactive_client):
    client, _ = interactive_client
    now = int(time.time())
    r = _post_meta(
        client,
        {"from": "+919999999999", "id": "wamid.menu.1", "timestamp": str(now), "type": "text", "text": {"body": "hi"}},
    )
    assert r.status_code == 200
    proc = r.json()["processed"][0]
    assert proc["outcome"] == "HELP"
    _assert_meta_limits(proc["outbound_messages"], "+919999999999")
    inter = proc["outbound_messages"][0]["interactive"]
    assert inter["type"] == "list"
    row_ids = [row["id"] for sec in inter["action"]["sections"] for row in sec["rows"]]
    assert row_ids == [
        "menu:update_rate",
        "menu:check_price",
        "menu:pending",
        "menu:history",
        "menu:switch_project",
        "menu:help",
    ]


def test_interactive_security_replay_idempotency_and_unauthorized(interactive_client):
    client, _ = interactive_client
    now = int(time.time())

    # Replay > 300s rejected for interactive message
    r_stale = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.stale.1",
            "timestamp": str(now - 400),
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": "action:menu", "title": "Menu"}},
        },
    )
    assert r_stale.status_code == 200
    assert r_stale.json()["processed"][0]["outcome"] == "STALE_MESSAGE_REJECTED"

    # Unauthorized sender rejected for interactive message
    r_unauth = _post_meta(
        client,
        {
            "from": "+918888888888",
            "id": "wamid.unauth.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:update_rate", "title": "Update Rate"}},
        },
    )
    assert r_unauth.status_code == 200
    assert r_unauth.json()["processed"][0]["outcome"] == "UNAUTHORIZED_SENDER"

    # Idempotency for interactive message
    msg = {
        "from": "+919999999999",
        "id": "wamid.idem.1",
        "timestamp": str(now),
        "type": "interactive",
        "interactive": {"type": "button_reply", "button_reply": {"id": "action:menu", "title": "Menu"}},
    }
    r1 = _post_meta(client, msg)
    r2 = _post_meta(client, msg)
    assert r1.json()["processed"][0]["outcome"] == "HELP"
    assert r2.json()["processed"][0]["outcome"] == "DUPLICATE"


def test_guided_rate_update_full_flow_with_button_confirm_and_pin(interactive_client):
    client, store = interactive_client
    now = int(time.time())

    # 1. Select menu:update_rate
    r1 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.flow.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:update_rate", "title": "Update Rate"}},
        },
    )
    p1 = r1.json()["processed"][0]
    assert p1["outcome"] == "WIZARD_STEP"
    _assert_meta_limits(p1["outbound_messages"], "+919999999999")
    field_ids = [r["id"] for s in p1["outbound_messages"][0]["interactive"]["action"]["sections"] for r in s["rows"]]
    assert "field:bsp" in field_ids
    assert "field:open_parking" in field_ids

    # 2. Select field:bsp
    r2 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.flow.2",
            "timestamp": str(now + 1),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "field:bsp", "title": "Base Price (BSP)"}},
        },
    )
    p2 = r2.json()["processed"][0]
    assert p2["outcome"] == "WIZARD_STEP"
    _assert_meta_limits(p2["outbound_messages"], "+919999999999")
    target_ids = [r["id"] for s in p2["outbound_messages"][0]["interactive"]["action"]["sections"] for r in s["rows"]]
    assert "target:PRJ-GGM-79:ALL" in target_ids
    assert "target:PRJ-GGM-79:TOW-B-3BHK-LUX" in target_ids
    assert "target:PRJ-NOI-150:ALL" in target_ids
    assert "target:PRJ-NOI-150:TOW-A-2BHK-COMP" in target_ids

    # 3. Select target:ALL
    r3 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.flow.3",
            "timestamp": str(now + 2),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "target:ALL", "title": "All Units"}},
        },
    )
    p3 = r3.json()["processed"][0]
    assert p3["outcome"] == "WIZARD_STEP"
    _assert_meta_limits(p3["outbound_messages"], "+919999999999")

    # 4. Enter numeric value 8900 -> STAGED with Review Card (Confirm & Cancel buttons)
    r4 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.flow.4",
            "timestamp": str(now + 3),
            "type": "text",
            "text": {"body": "8900"},
        },
    )
    p4 = r4.json()["processed"][0]
    assert p4["outcome"] == "STAGED"
    _assert_meta_limits(p4["outbound_messages"], "+919999999999")
    btn_ids = [b["reply"]["id"] for b in p4["outbound_messages"][0]["interactive"]["action"]["buttons"]]
    assert "action:confirm" in btn_ids
    assert "action:cancel" in btn_ids
    m_pin = re.search(r"PIN:\s*(\d{4})", p4["reply"])
    assert m_pin is not None
    pin = m_pin.group(1)

    # 5. Tap action:confirm -> prompts for 4-digit PIN
    r5 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.flow.5",
            "timestamp": str(now + 4),
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": "action:confirm", "title": "Confirm"}},
        },
    )
    p5 = r5.json()["processed"][0]
    assert p5["outcome"] == "AWAITING_PIN"
    _assert_meta_limits(p5["outbound_messages"], "+919999999999")

    # 6. Reply with 4-digit PIN -> CONFIRMED
    r6 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.flow.6",
            "timestamp": str(now + 5),
            "type": "text",
            "text": {"body": pin},
        },
    )
    p6 = r6.json()["processed"][0]
    assert p6["outcome"] == "CONFIRMED"
    _assert_meta_limits(p6["outbound_messages"], "+919999999999")
    assert store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8900
    hist = store.get_price_history("PRJ-GGM-79", limit=5)
    assert len(hist) >= 1
    assert hist[0]["new_value_dec"] == "8900"


def test_guided_rera_block_plausibility_cancel_and_lockout(interactive_client):
    client, _ = interactive_client
    now = int(time.time())

    # RERA block via field:open_parking
    r_rera = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.rera.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "field:open_parking", "title": "Open Parking"}},
        },
    )
    p_rera = r_rera.json()["processed"][0]
    assert p_rera["outcome"] == "STATUTORY_BLOCKED"
    _assert_meta_limits(p_rera["outbound_messages"], "+919999999999")

    # Plausibility rejection (>3x) in wizard
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.plaus.1",
            "timestamp": str(now + 1),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "field:bsp", "title": "BSP"}},
        },
    )
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.plaus.2",
            "timestamp": str(now + 2),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "target:ALL", "title": "All Units"}},
        },
    )
    r_plaus = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.plaus.3",
            "timestamp": str(now + 3),
            "type": "text",
            "text": {"body": "30000"},
        },
    )
    assert r_plaus.json()["processed"][0]["outcome"] == "REJECTED"

    # Stage valid, then cancel via action:cancel
    r_stage = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.can.1",
            "timestamp": str(now + 4),
            "type": "text",
            "text": {"body": "8800"},
        },
    )
    assert r_stage.json()["processed"][0]["outcome"] == "STAGED"
    r_can = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.can.2",
            "timestamp": str(now + 5),
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": "action:cancel", "title": "Cancel"}},
        },
    )
    assert r_can.json()["processed"][0]["outcome"] == "CANCELLED"

    # Stage again, then 3 wrong PINs -> LOCKED
    r_stage2 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.lock.0",
            "timestamp": str(now + 6),
            "type": "text",
            "text": {"body": "BSP 8850"},
        },
    )
    real_pin = re.search(r"PIN:\s*(\d{4})", r_stage2.json()["processed"][0]["reply"]).group(1)
    wrong_pin = "0000" if real_pin != "0000" else "9999"
    for i in range(3):
        r_w = _post_meta(
            client,
            {
                "from": "+919999999999",
                "id": f"wamid.lock.{i + 1}",
                "timestamp": str(now + 7 + i),
                "type": "text",
                "text": {"body": f"CONFIRM {wrong_pin}"},
            },
        )
    assert r_w.json()["processed"][0]["outcome"] == "LOCKED"


def test_inquiry_pending_history_and_help_flows(interactive_client):
    client, _ = interactive_client
    now = int(time.time())

    # Check price -> select unit -> returns real calculated unit pricing
    r_cp = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.inq.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:check_price", "title": "Check Price"}},
        },
    )
    assert r_cp.json()["processed"][0]["outcome"] == "WIZARD_STEP"
    r_unit = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.inq.2",
            "timestamp": str(now + 1),
            "type": "interactive",
            "interactive": {
                "type": "list_reply",
                "list_reply": {"id": "target:TOW-B-3BHK-LUX", "title": "3BHK Luxury"},
            },
        },
    )
    p_unit = r_unit.json()["processed"][0]
    assert p_unit["outcome"] == "STATUS"
    assert "3BHK" in p_unit["reply"]
    _assert_meta_limits(p_unit["outbound_messages"], "+919999999999")

    # Pending, History, Help
    for idx, mid in enumerate(("menu:pending", "menu:history", "menu:help")):
        r_m = _post_meta(
            client,
            {
                "from": "+919999999999",
                "id": f"wamid.util.{idx}",
                "timestamp": str(now + 2 + idx),
                "type": "interactive",
                "interactive": {"type": "list_reply", "list_reply": {"id": mid, "title": mid}},
            },
        )
        p_m = r_m.json()["processed"][0]
        assert p_m["outcome"] in ("NO_PENDING", "PENDING_LIST", "HISTORY", "HELP")
        _assert_meta_limits(p_m["outbound_messages"], "+919999999999")


def test_twelve_minute_idle_and_cold_start_rehydration_succeeds(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMULATOR_MODE", "true")
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")

    t0 = 1_750_000_000.0
    monkeypatch.setattr(time, "time", lambda: t0)

    sid = str(uuid.uuid4())
    db1 = tmp_path / "cold1.db"
    store1 = TruthStore(db_path=db1)
    store1.seed_all_fixtures()
    ensure_webhook_schema(db1)
    set_store_getter(lambda: store1)

    client = TestClient(app_mod.app)

    # Select field:bsp & target:ALL before 12.5-min idle
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.idle.1",
            "timestamp": str(int(t0)),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "field:bsp", "title": "BSP"}},
        },
    )
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.idle.2",
            "timestamp": str(int(t0 + 1)),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "target:ALL", "title": "All Units"}},
        },
    )

    snap1 = export_session_snapshot(store1, sid)
    token1 = seal_session_snapshot(snap1, RAW_SECRET)

    # Cold start + 12.5 minutes idle (750s)
    t1 = t0 + 750.0
    monkeypatch.setattr(time, "time", lambda: t1)
    db2 = tmp_path / "cold2.db"
    store2 = TruthStore(db_path=db2)
    store2.seed_all_fixtures()
    unsealed1, expired1 = unseal_session_snapshot(token1, sid, [RAW_SECRET])
    assert not expired1 and unsealed1 is not None
    rehydrate_session_store(store2, unsealed1)
    set_store_getter(lambda: store2)

    # Enter rate 8950 -> must still know wizard state (field=bsp, target=ALL)
    r_stage = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.idle.3",
            "timestamp": str(int(t1)),
            "type": "text",
            "text": {"body": "8950"},
        },
    )
    p_stage = r_stage.json()["processed"][0]
    assert p_stage["outcome"] == "STAGED"
    pin = re.search(r"PIN:\s*(\d{4})", p_stage["reply"]).group(1)

    snap2 = export_session_snapshot(store2, sid)
    token2 = seal_session_snapshot(snap2, RAW_SECRET)

    # Another 12.5 minutes idle (total 25 mins < 30 mins TTL) + cold start
    t2 = t1 + 750.0
    monkeypatch.setattr(time, "time", lambda: t2)
    db3 = tmp_path / "cold3.db"
    store3 = TruthStore(db_path=db3)
    store3.seed_all_fixtures()
    unsealed2, expired2 = unseal_session_snapshot(token2, sid, [RAW_SECRET])
    assert not expired2 and unsealed2 is not None
    rehydrate_session_store(store3, unsealed2)
    set_store_getter(lambda: store3)

    r_conf = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.idle.4",
            "timestamp": str(int(t2)),
            "type": "text",
            "text": {"body": f"CONFIRM {pin}"},
        },
    )
    assert r_conf.json()["processed"][0]["outcome"] == "CONFIRMED"
    assert store3.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8950
    set_store_getter(lambda: app_mod.store)


def test_commercial_unit_specific_update_and_meta_limit_clamping(interactive_client):
    from backend.whatsapp_webhook import _build_button_message, _build_list_message

    client, store = interactive_client
    now = int(time.time())

    # Unit-specific car parking update
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.comm.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "field:car_parking", "title": "Car Parking"}},
        },
    )
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.comm.2",
            "timestamp": str(now + 1),
            "type": "interactive",
            "interactive": {
                "type": "list_reply",
                "list_reply": {"id": "target:TOW-B-3BHK-LUX", "title": "3BHK Luxury"},
            },
        },
    )
    r_stage = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.comm.3",
            "timestamp": str(now + 2),
            "type": "text",
            "text": {"body": "450000"},
        },
    )
    assert r_stage.json()["processed"][0]["outcome"] == "STAGED"
    pin = re.search(r"PIN:\s*(\d{4})", r_stage.json()["processed"][0]["reply"]).group(1)

    r_conf = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.comm.4",
            "timestamp": str(now + 3),
            "type": "text",
            "text": {"body": f"CONFIRM {pin}"},
        },
    )
    assert r_conf.json()["processed"][0]["outcome"] == "CONFIRMED"
    unit_after = store.get_unit_pricing("PRJ-GGM-79", "TOW-B-3BHK-LUX")
    assert unit_after is not None
    assert unit_after["pricing"]["car_parking_total"] == 450000

    # Meta limit clamping checks
    btn_msg = _build_button_message(
        "+919999999999",
        "B" * 1500,
        [(f"id_{i}", f"Button Title Exceeding 20 Chars {i}") for i in range(5)],
        header="H" * 100,
        footer="F" * 100,
    )
    _assert_meta_limits([btn_msg], "+919999999999")

    list_msg = _build_list_message(
        "+919999999999",
        "B" * 1500,
        "Button Label Over 20 Chars",
        [
            {
                "title": "Section Title Over 24 Chars",
                "rows": [
                    {"id": f"row_{i}", "title": "Row Title Over 24 Chars", "description": "D" * 120} for i in range(15)
                ],
            }
        ],
    )
    _assert_meta_limits([list_msg], "+919999999999")


def test_price_history_formats_indian_currency_commas(interactive_client):
    client, _ = interactive_client
    now = int(time.time())

    # Stage BSP 8900 and confirm so price_history has a committed entry
    r_stage = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.hist.1",
            "timestamp": str(now),
            "type": "text",
            "text": {"body": "BSP 8900"},
        },
    )
    pin = re.search(r"PIN:\s*(\d{4})", r_stage.json()["processed"][0]["reply"]).group(1)
    r_conf = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.hist.2",
            "timestamp": str(now + 1),
            "type": "text",
            "text": {"body": f"CONFIRM {pin}"},
        },
    )
    assert r_conf.json()["processed"][0]["outcome"] == "CONFIRMED"

    r_hist = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.hist.3",
            "timestamp": str(now + 2),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:history", "title": "Price History"}},
        },
    )
    p_hist = r_hist.json()["processed"][0]
    assert p_hist["outcome"] == "HISTORY"
    assert "₹8,900" in p_hist["reply"]
    assert "₹8,600 -> ₹8,900" in p_hist["reply"]


def test_hmac_sha256_does_not_fabricate_delivered_when_simulator_mode_false(interactive_client, monkeypatch):
    """High 2: When SIMULATOR_MODE=false, hmac_sha256 must NOT fabricate delivered receipts."""
    monkeypatch.setenv("SIMULATOR_MODE", "false")
    client, _ = interactive_client
    now = int(time.time())

    # Stage a small (<20%) change so bare CONFIRM would succeed IF delivery were confirmed
    r_stage = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.nodeliv.1",
            "timestamp": str(now),
            "type": "text",
            "text": {"body": "BSP 8900"},
        },
    )
    assert r_stage.json()["processed"][0]["outcome"] == "STAGED"

    # Bare CONFIRM must be blocked with DELIVERY_UNCONFIRMED_CODE_REQUIRED
    r_bare = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.nodeliv.2",
            "timestamp": str(now + 1),
            "type": "text",
            "text": {"body": "CONFIRM"},
        },
    )
    assert r_bare.json()["processed"][0]["outcome"] == "DELIVERY_UNCONFIRMED_CODE_REQUIRED"


def test_events_endpoint_redacts_punctuation_wrapped_pins(interactive_client):
    """High 3: /api/v1/webhooks/whatsapp/events redacts *CONFIRM* 1234, CONFIRM: 1234, CANCEL-1234, and *1234*."""
    client, _ = interactive_client
    now = int(time.time())
    samples = [
        ("wamid.red.1", "*CONFIRM* 1234"),
        ("wamid.red.2", "CONFIRM: 5678"),
        ("wamid.red.3", "CANCEL-4321"),
        ("wamid.red.4", "*9876*"),
    ]
    for idx, (mid, txt) in enumerate(samples):
        r = _post_meta(
            client,
            {
                "from": "+919999999999",
                "id": mid,
                "timestamp": str(now + idx),
                "type": "text",
                "text": {"body": txt},
            },
        )
        assert r.status_code == 200

    ev = client.get("/api/v1/webhooks/whatsapp/events?limit=10")
    assert ev.status_code == 200
    raw_texts = {e["message_id"]: e["raw_text"] for e in ev.json()["events"]}
    for secret_digits in ("1234", "5678", "4321", "9876"):
        assert all(secret_digits not in (rt or "") for rt in raw_texts.values())
    assert "••••" in raw_texts["wamid.red.1"]
    assert "••••" in raw_texts["wamid.red.2"]
    assert "••••" in raw_texts["wamid.red.3"]
    assert raw_texts["wamid.red.4"] == "••••"


def test_wizard_numeric_rejects_multi_number_ambiguous_inputs(interactive_client):
    """Medium 1: _parse_wizard_numeric rejects '3BHK 250000' and 'tower 2 9000'."""
    client, _ = interactive_client
    now = int(time.time())

    # Select Car Parking -> ALL -> send '3BHK 250000'
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.wiznum.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "field:car_parking", "title": "Car Parking"}},
        },
    )
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.wiznum.2",
            "timestamp": str(now + 1),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "target:ALL", "title": "All Units"}},
        },
    )
    r_bad1 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.wiznum.3",
            "timestamp": str(now + 2),
            "type": "text",
            "text": {"body": "3BHK 250000"},
        },
    )
    assert r_bad1.json()["processed"][0]["outcome"] == "REJECTED"
    assert "Multiple numbers" in r_bad1.json()["processed"][0]["reply"]

    r_bad2 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.wiznum.4",
            "timestamp": str(now + 3),
            "type": "text",
            "text": {"body": "tower 2 9000"},
        },
    )
    assert r_bad2.json()["processed"][0]["outcome"] == "REJECTED"
    assert "Multiple numbers" in r_bad2.json()["processed"][0]["reply"]


def test_bare_four_digit_pin_confirms_directly_after_staging(interactive_client):
    """Typing the 4-digit PIN directly after staging (without tapping Confirm) must apply the update."""
    client, store = interactive_client
    now = int(time.time())

    r_stage = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.barepin.1",
            "timestamp": str(now),
            "type": "text",
            "text": {"body": "BSP 8900"},
        },
    )
    p_stage = r_stage.json()["processed"][0]
    assert p_stage["outcome"] == "STAGED"
    assert "Sector 79 Heights" in p_stage["reply"]
    assert "All units" in p_stage["reply"]
    m_pin = re.search(r"PIN:\s*(\d{4})", p_stage["reply"])
    assert m_pin is not None
    pin = m_pin.group(1)

    r_conf = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.barepin.2",
            "timestamp": str(now + 1),
            "type": "text",
            "text": {"body": pin},
        },
    )
    p_conf = r_conf.json()["processed"][0]
    assert p_conf["outcome"] == "CONFIRMED"
    assert "Updated!" in p_conf["reply"]
    assert "Sector 79 Heights" in p_conf["reply"]
    assert store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 8900


def test_switch_project_and_full_check_price_breakdown(interactive_client):
    """menu:switch_project -> PRJ-NOI-150 -> menu:check_price shows RERA ID, possession, and full breakdown."""
    client, _ = interactive_client
    now = int(time.time())

    # 1. Open switch project menu
    r_sw = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.sw.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {
                "type": "list_reply",
                "list_reply": {"id": "menu:switch_project", "title": "Switch Project"},
            },
        },
    )
    p_sw = r_sw.json()["processed"][0]
    assert p_sw["outcome"] == "WIZARD_STEP"
    _assert_meta_limits(p_sw["outbound_messages"], "+919999999999")
    proj_ids = [r["id"] for s in p_sw["outbound_messages"][0]["interactive"]["action"]["sections"] for r in s["rows"]]
    assert "project:PRJ-GGM-79" in proj_ids
    assert "project:PRJ-NOI-150" in proj_ids

    # 2. Select PRJ-NOI-150
    r_sel = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.sw.2",
            "timestamp": str(now + 1),
            "type": "interactive",
            "interactive": {
                "type": "list_reply",
                "list_reply": {"id": "project:PRJ-NOI-150", "title": "Green Meadows"},
            },
        },
    )
    p_sel = r_sel.json()["processed"][0]
    assert p_sel["outcome"] == "HELP"
    assert "Green Meadows" in p_sel["reply"]

    # 3. Check price -> target:ALL shows RERA ID, possession date, and unit breakdown
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.sw.3",
            "timestamp": str(now + 2),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:check_price", "title": "Check Price"}},
        },
    )
    r_all = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.sw.4",
            "timestamp": str(now + 3),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "target:ALL", "title": "Project Summary"}},
        },
    )
    p_all = r_all.json()["processed"][0]
    assert p_all["outcome"] == "STATUS"
    _assert_meta_limits(p_all["outbound_messages"], "+919999999999")
    assert "Green Meadows" in p_all["reply"]
    assert "UPRERA/150/2023/88" in p_all["reply"]
    assert "Possession" in p_all["reply"]

    # 4. Check price -> single unit shows full breakdown
    r_cp2 = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.sw.5",
            "timestamp": str(now + 4),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:check_price", "title": "Check Price"}},
        },
    )
    unit_row_ids = [
        r["id"]
        for s in r_cp2.json()["processed"][0]["outbound_messages"][0]["interactive"]["action"]["sections"]
        for r in s["rows"]
        if not r["id"].endswith(":ALL")
    ]
    assert len(unit_row_ids) >= 1
    r_u = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.sw.6",
            "timestamp": str(now + 5),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": unit_row_ids[0], "title": "Unit"}},
        },
    )
    p_u = r_u.json()["processed"][0]
    assert p_u["outcome"] == "STATUS"
    _assert_meta_limits(p_u["outbound_messages"], "+919999999999")
    for expected_token in (
        "Green Meadows",
        "UPRERA/150/2023/88",
        "Possession",
        "Carpet",
        "Super",
        "BSP",
        "EDC",
        "Parking",
        "Club",
        "IFMS",
        "PLC",
        "All-Inclusive",
    ):
        assert expected_token in p_u["reply"]

    # 5. Free-text switch back to Sector 79 Heights
    r_txt_sw = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.sw.7",
            "timestamp": str(now + 6),
            "type": "text",
            "text": {"body": "Sector 79"},
        },
    )
    assert r_txt_sw.json()["processed"][0]["outcome"] == "HELP"
    assert "Sector 79 Heights" in r_txt_sw.json()["processed"][0]["reply"]


def test_free_text_edc_and_commercial_fields_staging(interactive_client):
    """Typing 'EDC 350', 'parking 450000', etc. stages the corresponding commercial field."""
    client, _ = interactive_client
    now = int(time.time())

    r_edc = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.edc.1",
            "timestamp": str(now),
            "type": "text",
            "text": {"body": "EDC 350"},
        },
    )
    p_edc = r_edc.json()["processed"][0]
    assert p_edc["outcome"] == "STAGED"
    assert "EDC / IDC Rate" in p_edc["reply"]
    assert "₹350" in p_edc["reply"]
    m_pin = re.search(r"PIN:\s*(\d{4})", p_edc["reply"])
    assert m_pin is not None

    r_conf = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.edc.2",
            "timestamp": str(now + 1),
            "type": "text",
            "text": {"body": m_pin.group(1)},
        },
    )
    assert r_conf.json()["processed"][0]["outcome"] == "CONFIRMED"
    assert "EDC / IDC Rate" in r_conf.json()["processed"][0]["reply"]


def test_events_include_project_name_and_simulator_mirrors_redacted_events_without_bsp_bleed(tmp_path, monkeypatch):
    """Events API includes project_name; simulator mode mirrors redacted webhook events to canonical without BSP/PIN bleed."""
    from backend.whatsapp_webhook import _get_db_conn, set_request_store_getter

    canonical_db = tmp_path / "canonical.db"
    session_db = tmp_path / "session_a.db"
    canonical_store = TruthStore(db_path=canonical_db)
    canonical_store.seed_all_fixtures()
    ensure_webhook_schema(canonical_db)

    session_store = TruthStore(db_path=session_db)
    session_store.seed_all_fixtures()
    ensure_webhook_schema(session_db)

    sid = str(uuid.uuid4())
    canonical_bsp_before = canonical_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"]
    conn_pre = _get_db_conn(canonical_db)
    try:
        canonical_hist_before = conn_pre.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
    finally:
        conn_pre.close()

    set_store_getter(lambda: canonical_store)
    set_request_store_getter(lambda req: session_store if req.headers.get("x-session-id") == sid else canonical_store)
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", RAW_SECRET)
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    monkeypatch.setenv("SIMULATOR_MODE", "true")

    try:
        client = TestClient(app_mod.app)
        now = int(time.time())

        # Stage BSP 9100 in session_store
        r_stage = _post_meta(
            client,
            {
                "from": "+919999999999",
                "id": "wamid.mirror.1",
                "timestamp": str(now),
                "type": "text",
                "text": {"body": "BSP 9100"},
            },
            headers_extra={"X-Session-ID": sid},
        )
        assert r_stage.status_code == 200
        p_stage = r_stage.json()["processed"][0]
        assert p_stage["outcome"] == "STAGED"
        m_pin = re.search(r"PIN:\s*(\d{4})", p_stage["reply"])
        assert m_pin is not None
        pin = m_pin.group(1)

        # Confirm with PIN in session_store
        r_conf = _post_meta(
            client,
            {
                "from": "+919999999999",
                "id": "wamid.mirror.2",
                "timestamp": str(now + 1),
                "type": "text",
                "text": {"body": pin},
            },
            headers_extra={"X-Session-ID": sid},
        )
        assert r_conf.status_code == 200
        assert r_conf.json()["processed"][0]["outcome"] == "CONFIRMED"

        # 1. Session store updated, canonical store BSP untouched (zero cross-session bleed)
        assert session_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == 9100
        assert canonical_store.get_project("PRJ-GGM-79")["active_bsp_rate_sqft"] == canonical_bsp_before

        # 2. Canonical DB has mirrored redacted webhook events, but NO pending actions or price_history
        conn = _get_db_conn(canonical_db)
        try:
            mirrored_rows = conn.execute(
                "SELECT message_id, sender_e164, project_id, raw_text, reply_preview, outcome FROM whatsapp_webhook_events ORDER BY received_at ASC"
            ).fetchall()
            pend_cnt = conn.execute("SELECT COUNT(*) FROM whatsapp_pending_actions").fetchone()[0]
            hist_cnt = conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
        finally:
            conn.close()

        assert pend_cnt == 0
        assert hist_cnt == canonical_hist_before
        assert len(mirrored_rows) == 2
        for row in mirrored_rows:
            assert row["sender_e164"] == "+91••••••9999"
            assert pin not in row["raw_text"]
            assert pin not in row["reply_preview"]
        assert mirrored_rows[1]["raw_text"] == "••••"

        # 3. Events API includes project_name at top-level and on events, pending_actions, and recent_history
        ev_resp = client.get(
            "/api/v1/webhooks/whatsapp/events?limit=10&project_id=PRJ-GGM-79", headers={"X-Session-ID": sid}
        )
        assert ev_resp.status_code == 200
        ev_data = ev_resp.json()
        assert ev_data["project_name"] == "Sector 79 Heights, Gurugram"
        assert len(ev_data["events"]) >= 2
        assert all(
            e["project_name"] == "Sector 79 Heights, Gurugram"
            for e in ev_data["events"]
            if e.get("project_id") == "PRJ-GGM-79"
        )
        assert len(ev_data["recent_history"]) >= 1
        assert ev_data["recent_history"][0]["project_name"] == "Sector 79 Heights, Gurugram"
    finally:
        set_store_getter(lambda: app_mod.store)
        set_request_store_getter(app_mod._webhook_request_store)


def test_multi_property_target_menu_and_event_summaries(interactive_client):
    client, _ = interactive_client
    now = int(time.time())

    # 1. Check Price menu includes BOTH PRJ-GGM-79 and PRJ-NOI-150 across 2 sections (6 rows total)
    r_cp = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.multi.1",
            "timestamp": str(now),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:check_price", "title": "Check Price"}},
        },
    )
    assert r_cp.status_code == 200
    p_cp = r_cp.json()["processed"][0]
    assert p_cp["outcome"] == "WIZARD_STEP"
    _assert_meta_limits(p_cp["outbound_messages"], "+919999999999")
    sections = p_cp["outbound_messages"][0]["interactive"]["action"]["sections"]
    assert len(sections) == 2
    row_ids = [r["id"] for s in sections for r in s["rows"]]
    assert len(row_ids) == 6
    assert "target:PRJ-GGM-79:ALL" in row_ids
    assert "target:PRJ-NOI-150:ALL" in row_ids
    assert "target:PRJ-NOI-150:TOW-A-2BHK-COMP" in row_ids

    # 2. Pick Noida unit directly without switching project first -> auto-switches to PRJ-NOI-150
    r_noi = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.multi.2",
            "timestamp": str(now + 1),
            "type": "interactive",
            "interactive": {
                "type": "list_reply",
                "list_reply": {"id": "target:PRJ-NOI-150:TOW-A-2BHK-COMP", "title": "2BHK Compact"},
            },
        },
    )
    assert r_noi.status_code == 200
    p_noi = r_noi.json()["processed"][0]
    assert p_noi["outcome"] == "STATUS"
    assert "Green Meadows" in p_noi["reply"]
    assert "UPRERA/150/2023/88" in p_noi["reply"]

    # 3. Update Rate -> field:bsp -> select PRJ-GGM-79 unit directly -> auto-switches back to PRJ-GGM-79
    _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.multi.3",
            "timestamp": str(now + 2),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:update_rate", "title": "Update Rate"}},
        },
    )
    r_f = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.multi.4",
            "timestamp": str(now + 3),
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "field:bsp", "title": "Base Price"}},
        },
    )
    f_row_ids = [
        r["id"]
        for s in r_f.json()["processed"][0]["outbound_messages"][0]["interactive"]["action"]["sections"]
        for r in s["rows"]
    ]
    assert "target:PRJ-GGM-79:TOW-B-3BHK-LUX" in f_row_ids
    assert "target:PRJ-NOI-150:TOW-A-2BHK-COMP" in f_row_ids

    r_ggm = _post_meta(
        client,
        {
            "from": "+919999999999",
            "id": "wamid.multi.5",
            "timestamp": str(now + 4),
            "type": "interactive",
            "interactive": {
                "type": "list_reply",
                "list_reply": {"id": "target:PRJ-GGM-79:TOW-B-3BHK-LUX", "title": "3BHK Luxury"},
            },
        },
    )
    p_ggm = r_ggm.json()["processed"][0]
    assert p_ggm["outcome"] == "WIZARD_STEP"
    assert "Sector 79 Heights" in p_ggm["reply"]

    # 4. Events API returns clean human-readable outcome_label and summary
    ev_resp = client.get("/api/v1/webhooks/whatsapp/events?limit=10")
    assert ev_resp.status_code == 200
    events = ev_resp.json()["events"]
    assert len(events) >= 5
    for ev in events:
        assert isinstance(ev.get("outcome_label"), str) and ev["outcome_label"]
        assert isinstance(ev.get("summary"), str) and ev["summary"]
    noi_status_ev = next(e for e in events if e["message_id"] == "wamid.multi.2")
    assert noi_status_ev["project_id"] == "PRJ-NOI-150"
    assert noi_status_ev["outcome_label"] == "Checked"
    assert "Green Meadows" in noi_status_ev["summary"]
    assert "Checked" in noi_status_ev["summary"]
    ggm_step_ev = next(e for e in events if e["message_id"] == "wamid.multi.5")
    assert ggm_step_ev["project_id"] == "PRJ-GGM-79"
    assert ggm_step_ev["outcome_label"] == "Menu Step"
