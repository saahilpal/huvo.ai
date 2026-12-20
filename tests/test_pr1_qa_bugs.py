"""Red-Green regression tests for PR 1 QA bug fixes."""

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app import app
from backend.audit_runner import AuditRunner
from backend.query_simulator import UNKNOWN_ANSWER, evaluate_buyer_query
from backend.truth_store import TruthStore


def test_audit_evaluates_live_9100_state_without_hardcoded_197cr():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "facts.db"
        store = TruthStore(db_path=db_path)
        store.recompile_project("PRJ-GGM-79", "BSP hiked to 9100/sqft")

        bench = AuditRunner(store).run_benchmark("PRJ-GGM-79")
        assert bench["passed"] == bench["total_tests"], [
            (t["id"], t["actual"]) for t in bench["tests"] if not t["passed"]
        ]

        q15 = next(t for t in bench["tests"] if t["id"] == "Q15")
        assert "1.97" not in q15["why_it_matters"]
        assert "8,600" not in q15["why_it_matters"]


def test_price_history_versions_remain_sequential_across_non_bsp_updates():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "facts.db"
        store = TruthStore(db_path=db_path)

        # v1 from seed -> non-BSP update -> BSP 9100 (must be v2) -> BSP 9400 (must be v3)
        store.recompile_project("PRJ-GGM-79", "Tower C 2BHK sold out")
        store.recompile_project("PRJ-GGM-79", "Open parking ₹3L")
        store.recompile_project("PRJ-GGM-79", "BSP hiked to 9100/sqft")
        store.recompile_project("PRJ-GGM-79", "BSP hiked to 9400/sqft")

        hist = store.get_price_history("PRJ-GGM-79", limit=10)
        versions = [int(h["project_version"]) for h in reversed(hist)]
        assert versions == [1, 2, 3], f"Expected sequential [1, 2, 3], got {versions}"

        proj = store.get_project("PRJ-GGM-79")
        assert int(proj["version"]) == versions[-1]


def test_policy_refusal_separated_from_unrecognized_text():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "facts.db"
        store = TruthStore(db_path=db_path)
        proj = store.get_project("PRJ-GGM-79")

        disc = evaluate_buyer_query(proj, "Give me 50% discount")
        assert disc["intent"] == "policy_refusal"
        assert disc["is_blocked"] is True
        assert disc["status_label"] == "Policy Refusal"
        assert disc["answer"] != UNKNOWN_ANSWER

        gib = evaluate_buyer_query(proj, "asdfghjkl")
        assert gib["intent"] == "gibberish"
        assert "rephrase" in gib["answer"].lower()
        assert gib["is_blocked"] is False
        assert gib["answer"] != UNKNOWN_ANSWER


def test_simulator_staged_pin_includes_demo_label(monkeypatch):
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", "test-secret-pr1")
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    monkeypatch.setenv("SIMULATOR_MODE", "true")

    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("FACTS_DB_PATH", str(Path(tmp) / "facts.db"))
        client = TestClient(app)
        payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "sim",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {"phone_number_id": "1457042090834661"},
                                "messages": [
                                    {
                                        "from": "919999999999",
                                        "id": f"wamid.sim-pin-{__import__('uuid').uuid4().hex[:8]}",
                                        "timestamp": str(int(__import__("time").time())),
                                        "type": "text",
                                        "text": {"body": "BSP 9100"},
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }
        import json

        raw = json.dumps(payload).encode("utf-8")
        import hashlib
        import hmac

        sig = "sha256=" + hmac.new(b"test-secret-pr1", raw, hashlib.sha256).hexdigest()
        resp = client.post(
            "/api/v1/webhooks/whatsapp",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": sig,
                "X-Huvo-Simulator": "sim-secret-pr1",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["processed"][0]["outcome"] == "STAGED"
        assert "(Demo PIN — SMS disabled)" in body["processed"][0]["reply"]
        assert "(PIN required)" in body["processed"][0]["reply"]
        assert "Tap Confirm" not in body["processed"][0]["reply"]


def test_session_recompile_updates_session_history_and_audit(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("FACTS_DB_PATH", str(Path(tmp) / "facts.db"))
        client = TestClient(app)
        sid = "22222222-2222-4222-8222-222222222222"

        r_up = client.post(
            "/api/v1/projects/PRJ-GGM-79/recompile",
            headers={"X-Session-ID": sid},
            json={"bulletin_text": "BSP hiked to 9100/sqft"},
        )
        assert r_up.status_code == 200
        assert r_up.json()["active_bsp_rate_sqft"] == 9100

        r_hist = client.get("/api/v1/projects/PRJ-GGM-79/history?limit=5", headers={"X-Session-ID": sid})
        assert r_hist.status_code == 200
        hist = r_hist.json()["history"]
        assert hist[0]["new_value_dec"] == "9100"
        assert hist[0]["project_version"] == 2

        r_aud = client.post("/api/v1/audit/run?project_id=PRJ-GGM-79", headers={"X-Session-ID": sid})
        assert r_aud.status_code == 200
        bench = r_aud.json()["benchmark"]
        assert bench["passed"] == bench["total_tests"]
        q20 = next(t for t in bench["tests"] if t["id"] == "Q20")
        assert "latest=9100" in q20["actual"]
        assert "hist_ver=2" in q20["actual"]


def test_noop_bsp_returns_no_change_and_200k_max_bound(monkeypatch):
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", "test-secret-pr1")
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    monkeypatch.setenv("SIMULATOR_MODE", "true")

    with tempfile.TemporaryDirectory() as tmp:
        import backend.whatsapp_webhook as wh

        test_store = TruthStore(db_path=Path(tmp) / "facts.db")
        monkeypatch.setattr(wh, "_store_getter", lambda: test_store)
        client = TestClient(app)
        import hashlib
        import hmac
        import json
        import time
        import uuid

        def post_sim(text_body):
            payload = {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": "sim",
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {"phone_number_id": "1457042090834661"},
                                    "messages": [
                                        {
                                            "from": "919999999999",
                                            "id": f"wamid.{uuid.uuid4().hex[:8]}",
                                            "timestamp": str(int(time.time())),
                                            "type": "text",
                                            "text": {"body": text_body},
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
            raw = json.dumps(payload).encode("utf-8")
            sig = "sha256=" + hmac.new(b"test-secret-pr1", raw, hashlib.sha256).hexdigest()
            return client.post(
                "/api/v1/webhooks/whatsapp",
                content=raw,
                headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
            )

        # Reset PRJ-GGM-79 canonical baseline to 8600 and switch sender back to PRJ-GGM-79
        client.post("/api/v1/projects/PRJ-GGM-79/reset?canonical=true")
        post_sim_payload = {
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "project:PRJ-GGM-79", "title": "Sector 79"}},
        }
        import hashlib as _hl
        import hmac as _hm
        import json as _js
        import time as _tm
        import uuid as _uu

        _raw = _js.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": "sim",
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {"phone_number_id": "1457042090834661"},
                                    "messages": [
                                        {
                                            "from": "919999999999",
                                            "id": f"wamid.{_uu.uuid4().hex[:8]}",
                                            "timestamp": str(int(_tm.time())),
                                            **post_sim_payload,
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ).encode("utf-8")
        client.post(
            "/api/v1/webhooks/whatsapp",
            content=_raw,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": "sha256=" + _hm.new(b"test-secret-pr1", _raw, _hl.sha256).hexdigest(),
            },
        )
        r_noop = post_sim("BSP 8600")
        assert r_noop.status_code == 200
        assert r_noop.json()["processed"][0]["outcome"] == "NO_CHANGE"
        assert "PIN:" not in r_noop.json()["processed"][0]["reply"]

        # Aligned 2,00,000 max bound matches Fact Engine
        from decimal import Decimal

        from backend.whatsapp_webhook import _FIELD_REGISTRY

        assert _FIELD_REGISTRY["field:bsp"]["max_val"] == Decimal(200000)


def test_invalid_price_range_indian_commas_and_cookie_rehydration(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("FACTS_DB_PATH", str(Path(tmp) / "facts.db"))
        client = TestClient(app)
        sid = "44444444-4444-4444-8444-444444444444"

        r_bad = client.post(
            "/api/v1/projects/PRJ-GGM-79/recompile",
            headers={"X-Session-ID": sid},
            json={"bulletin_text": "BSP hiked to 99999999/sqft"},
        )
        assert r_bad.status_code == 422
        assert "₹9,99,99,999" in r_bad.json()["message"]

        # Recompile sets signed session cookie; simulate cold microVM where /tmp/huvo_sessions/{sid}.db is missing
        r_ok = client.post(
            "/api/v1/projects/PRJ-GGM-79/recompile",
            headers={"X-Session-ID": sid},
            json={"bulletin_text": "BSP hiked to 9100/sqft"},
        )
        assert r_ok.status_code == 200
        from app import SESSION_DIR, _session_stores

        _session_stores.pop(sid, None)
        db_file = SESSION_DIR / f"{sid}.db"
        if db_file.exists():
            db_file.unlink()

        r_hist = client.get("/api/v1/projects/PRJ-GGM-79/history?limit=5", headers={"X-Session-ID": sid})
        assert r_hist.status_code == 200
        assert r_hist.json()["history"][0]["new_value_dec"] == "9100"
        assert r_hist.json()["history"][0]["project_version"] == 2


def test_simulator_edge_inputs_actions_and_noida_7500(monkeypatch):
    monkeypatch.setenv("HUVO_WEBHOOK_SECRETS", "test-secret-pr1")
    monkeypatch.setenv("HUVO_AUTHORIZED_SENDERS", "+919999999999")
    monkeypatch.setenv("SIMULATOR_MODE", "true")

    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("FACTS_DB_PATH", str(Path(tmp) / "facts.db"))
        client = TestClient(app)
        import hashlib
        import hmac
        import json
        import time
        import uuid

        def post_msg(msg_obj):
            payload = {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": "sim",
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {"phone_number_id": "1457042090834661"},
                                    "messages": [
                                        {
                                            "from": "919999999999",
                                            "id": f"wamid.{uuid.uuid4().hex[:8]}",
                                            "timestamp": str(int(time.time())),
                                            **msg_obj,
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
            raw = json.dumps(payload).encode("utf-8")
            sig = "sha256=" + hmac.new(b"test-secret-pr1", raw, hashlib.sha256).hexdigest()
            return client.post(
                "/api/v1/webhooks/whatsapp",
                content=raw,
                headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
            )

        # BSP 250000 -> aligned 2,00,000 bound + Indian commas
        r_250k = post_msg({"type": "text", "text": {"body": "BSP 250000"}})
        assert r_250k.status_code == 200
        assert r_250k.json()["processed"][0]["outcome"] == "REJECTED"
        assert "₹2,50,000" in r_250k.json()["processed"][0]["reply"]
        assert "₹2,00,000" in r_250k.json()["processed"][0]["reply"]

        # BSP -500, BSP abc, <script>alert(1)</script> handled cleanly
        for bad_txt, expected_outcomes in [
            ("BSP -500", {"REJECTED"}),
            ("BSP abc", {"UNRECOGNIZED"}),
            ("<script>alert(1)</script>", {"UNRECOGNIZED"}),
        ]:
            rb = post_msg({"type": "text", "text": {"body": bad_txt}})
            assert rb.status_code == 200
            assert rb.json()["processed"][0]["outcome"] in expected_outcomes

        # BUILDER ACTIONS: Pending Updates, Switch Project, Help & Commands
        for act_id in ("menu:pending", "menu:switch_project", "menu:help"):
            ra = post_msg(
                {
                    "type": "interactive",
                    "interactive": {"type": "list_reply", "list_reply": {"id": act_id, "title": act_id}},
                }
            )
            assert ra.status_code == 200
            assert ra.json()["processed"][0]["outcome"] not in ("ITEM_ERROR", "UNRECOGNIZED")

        # Switch to Noida & stage BSP 7500 -> stages Noida 3BHK Family total (not Gurugram)
        rs = post_msg(
            {
                "type": "interactive",
                "interactive": {
                    "type": "list_reply",
                    "list_reply": {"id": "project:PRJ-NOI-150", "title": "Green Meadows"},
                },
            }
        )
        assert rs.status_code == 200
        rn = post_msg({"type": "text", "text": {"body": "BSP 7500"}})
        assert rn.status_code == 200
        assert rn.json()["processed"][0]["outcome"] == "STAGED"
        reply = rn.json()["processed"][0]["reply"]
        assert "Green Meadows" in reply
        assert "3BHK Family" in reply
        assert "Gurugram" not in reply


def test_noida_7500_recompile_updates_history_v2_and_audit_20_20(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("FACTS_DB_PATH", str(Path(tmp) / "facts.db"))
        client = TestClient(app)
        sid = "77777777-7777-4777-8777-777777777777"

        r_up = client.post(
            "/api/v1/projects/PRJ-NOI-150/recompile",
            headers={"X-Session-ID": sid},
            json={"bulletin_text": "BSP is now 7500/sqft"},
        )
        assert r_up.status_code == 200
        assert r_up.json()["active_bsp_rate_sqft"] == 7500

        r_hist = client.get("/api/v1/projects/PRJ-NOI-150/history?limit=5", headers={"X-Session-ID": sid})
        assert r_hist.status_code == 200
        h0 = r_hist.json()["history"][0]
        assert h0["old_value_dec"] == "7200"
        assert h0["new_value_dec"] == "7500"
        assert h0["project_version"] == 2

        r_aud = client.post("/api/v1/audit/run?project_id=PRJ-NOI-150", headers={"X-Session-ID": sid})
        assert r_aud.status_code == 200
        assert r_aud.json()["benchmark"]["score"] == "20 / 20"
