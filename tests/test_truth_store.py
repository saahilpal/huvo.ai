"""Tests for SQLite Canonical Truth Store."""

import time

from backend.truth_store import TruthStore


def test_truth_store_init_and_seeding(tmp_path):
    db_file = tmp_path / "facts_test.db"
    store = TruthStore(db_path=db_file)
    store.seed_all_fixtures()

    projects = store.get_projects()
    assert len(projects) >= 2
    proj_ids = [p["project_id"] for p in projects]
    assert "PRJ-GGM-79" in proj_ids
    assert "PRJ-NOI-150" in proj_ids


def test_unit_pricing_sub_5ms_query(tmp_path):
    db_file = tmp_path / "facts_perf.db"
    store = TruthStore(db_path=db_file)
    store.seed_all_fixtures()

    # Warmup
    _ = store.get_unit_pricing("PRJ-GGM-79", "TOW-B-3BHK-LUX")

    # Measure latency across 20 iterations
    latencies = []
    for _ in range(20):
        t0 = time.perf_counter()
        unit = store.get_unit_pricing("PRJ-GGM-79", "TOW-B-3BHK-LUX")
        t1 = time.perf_counter()
        latencies.append((t1 - t0) * 1000)

    avg_ms = sum(latencies) / len(latencies)
    assert unit is not None
    assert unit["pricing"]["total_all_inclusive"] == 19677550
    assert (
        unit["pricing"]["phonetic_speech_text"] == "1 crore 96 lakh 78 thousand rupees"
    )
    # Guaranteed sub-5ms SLA
    assert avg_ms < 5.0, f"Average read latency was {avg_ms:.2f}ms, expected < 5ms"


def test_recompile_and_export(tmp_path):
    db_file = tmp_path / "facts_recompile.db"
    store = TruthStore(db_path=db_file)
    store.seed_all_fixtures()

    # Recompile with new BSP
    store.recompile_project("PRJ-GGM-79", "Urgent notice: BSP hiked to 9500/sqft.")
    unit = store.get_unit_pricing("PRJ-GGM-79", "TOW-B-3BHK-LUX")
    assert unit["pricing"]["bsp_rate_sqft"] == 9500

    # Test database snapshot export
    snapshot = store.export_db_snapshot()
    assert "tables" in snapshot
    assert len(snapshot["tables"]["projects"]) >= 2
    assert len(snapshot["tables"]["typologies"]) >= 2
