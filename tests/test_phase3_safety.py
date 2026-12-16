"""Phase 3 Red-Green tests for safety, session isolation, CORS, 500s, and caching."""

from fastapi.testclient import TestClient

from app import app, store
from backend.whatsapp_extractor import extract_whatsapp_delta, get_cache_path

client = TestClient(app)


def test_item10_per_session_isolation():
    sid_a = "11111111-1111-4111-8111-111111111111"
    sid_b = "22222222-2222-4222-8222-222222222222"
    r1 = client.post(
        "/api/v1/projects/PRJ-GGM-79/recompile",
        headers={"X-Session-ID": sid_a},
        json={"bulletin_text": "BSP hiked to 9500/sqft"},
    )
    assert r1.status_code == 200
    assert r1.json()["active_bsp_rate_sqft"] == 9500

    r2 = client.get("/api/v1/projects/PRJ-GGM-79", headers={"X-Session-ID": sid_b})
    assert r2.status_code == 200
    assert r2.json()["project"]["active_bsp_rate_sqft"] == 8600

    r_bad = client.get(
        "/api/v1/projects/PRJ-GGM-79",
        headers={"X-Session-ID": "../../etc/passwd"},
    )
    assert r_bad.status_code == 400
    assert r_bad.json()["error_code"] == "ERR_INVALID_SESSION_ID"


def test_item10_db_export_admin_token(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "topsecret-99")
    r_no_auth = client.get("/api/v1/db/export")
    assert r_no_auth.status_code in (401, 403)

    r_bad = client.get("/api/v1/db/export", headers={"X-Admin-Token": "wrong"})
    assert r_bad.status_code in (401, 403)

    r_ok = client.get("/api/v1/db/export", headers={"X-Admin-Token": "topsecret-99"})
    assert r_ok.status_code == 200


def test_item12_query_max_length_and_no_500_leak(monkeypatch):
    r_long = client.post(
        "/api/v1/projects/PRJ-GGM-79/query", json={"question": "x" * 501}
    )
    assert r_long.status_code == 422

    def boom(_pid):
        raise RuntimeError("SECRET_INTERNAL_SQL_PATH_LEAK")

    monkeypatch.setattr(store, "get_project", boom)
    c_no_raise = TestClient(app, raise_server_exceptions=False)
    r_err = c_no_raise.get("/api/v1/projects/PRJ-GGM-79")
    assert r_err.status_code == 500
    assert "SECRET_INTERNAL_SQL_PATH_LEAK" not in r_err.text


def test_item13_no_cache_when_groq_fails(monkeypatch):
    import httpx

    text = "BSP hiked to 9420/sqft unique-groq-fail-test"
    cache_file = get_cache_path(text)
    if cache_file.exists():
        cache_file.unlink()

    monkeypatch.setenv("GROQ_API_KEY", "gsk_fake_key")

    class FakeFailClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **kw):
            raise httpx.ConnectError("simulated outage")

    monkeypatch.setattr(httpx, "Client", FakeFailClient)
    res = extract_whatsapp_delta(text)
    assert res.fallback_reason is not None
    assert not cache_file.exists()
