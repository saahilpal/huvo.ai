"""Tests for offline WhatsApp extractor and disk cache."""

import shutil
from pathlib import Path
from backend.whatsapp_extractor import (
    extract_whatsapp_regex,
    extract_whatsapp_delta,
    CACHE_DIR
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


def test_cache_mechanism(tmp_path):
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
