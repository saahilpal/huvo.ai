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
        assert gib["intent"] == "unknown"
        assert gib["is_blocked"] is False
        assert gib["answer"] == UNKNOWN_ANSWER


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
