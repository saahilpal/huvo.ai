"""Tests for offline WhatsApp extractor and disk cache."""

import json
import time
from pathlib import Path
from unittest.mock import MagicMock

from backend.whatsapp_extractor import (
    extract_whatsapp_delta,
    extract_whatsapp_regex,
    get_cache_path,
)


def test_regex_extraction_gurugram():
    text = (
        "[16/02/26, 9:30:15 AM] Sales Head - Apex Developers:\n"
        "URGENT UPDATE - Sector 79 Heights Gurugram:\n"
        "Pls note Sec 79 BSP hiked to 8600/sqft for all towers with immediate effect.\n"
        "Tower C 2BHK 100% sold out.\n"
        "No subvention schemes active (all 10:90 / 20:80 schemes withdrawn).\n"
        "Strictly do not quote old 8200 BSP or promise open parking slots."
    )
    res = extract_whatsapp_regex(text)
    assert res["bsp_rate"] == 8600
    assert len(res["sold_out_inventory"]) > 0
    assert res["sold_out_inventory"][0]["tower"] == "Tower C"
    assert res["sold_out_inventory"][0]["typology"] == "2BHK"
    assert len(res["withdrawn_schemes"]) > 0
    assert "withdrawn" in res["withdrawn_schemes"][0].lower()


def test_cache_mechanism(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    text = "BSP hiked to 9350/sqft for Tower B. Tower B 3BHK sold out. No subventions."
    # Run once
    res1 = extract_whatsapp_delta(text)
    assert res1.bsp_rate == 9350
    cache_file = Path("data/cache") / f"{res1.raw_hash}.json"
    assert cache_file.exists()

    # Run second time -> should hit cache
    res2 = extract_whatsapp_delta(text)
    assert res2.bsp_rate == 9350
    assert res2.extraction_method == "cache"
    assert res2.extractor_used == "cache"
    assert res2.extraction_ms >= 0


def test_groq_llm_mocked(monkeypatch):
    from unittest.mock import MagicMock

    import httpx

    # Set mock key
    monkeypatch.setenv("GROQ_API_KEY", "gsk_mock_test_key_123")

    mock_response_payload = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "bsp_rate": 8950,
                            "sold_out_inventory": [
                                {
                                    "tower": "Tower D",
                                    "typology": "3BHK",
                                    "status": "SOLD_OUT",
                                }
                            ],
                            "withdrawn_schemes": ["All festive discounts withdrawn"],
                            "negative_rules": ["Do not promise open parking"],
                            "broadcast_timestamp": "21/02/26, 10:00 AM",
                        }
                    )
                }
            }
        ]
    }

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = mock_response_payload

    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = mock_resp

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: mock_client)

    from backend.whatsapp_extractor import get_cache_path

    unique_text = f"Unique Groq test bulletin 8950 Tower D 3BHK sold out {time.time()}"
    cache_file = get_cache_path(unique_text)
    if cache_file.exists():
        cache_file.unlink()

    res = extract_whatsapp_delta(unique_text)
    assert res.extractor_used == "groq_llm"
    assert res.bsp_rate == 8950
    assert len(res.sold_out_inventory) == 1
    assert res.sold_out_inventory[0].tower == "Tower D"


def test_groq_llm_timeout_fallback(monkeypatch):
    import httpx

    monkeypatch.setenv("GROQ_API_KEY", "gsk_mock_test_key_123")

    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.side_effect = httpx.TimeoutException(
        "Connection timed out after 8.0s"
    )
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: mock_client)

    fallback_text = f"Fallback test timeout text {time.time()} 8700/sqft"
    cache_file = get_cache_path(fallback_text)
    if cache_file.exists():
        cache_file.unlink()

    res = extract_whatsapp_delta(fallback_text)
    assert res.extractor_used == "regex_fallback"
    assert res.fallback_reason == "Fallback used (Groq timeout/429)"
    assert res.bsp_rate == 8700
