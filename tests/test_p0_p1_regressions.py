"""Regression tests for P0/P1 audit fixes."""

from fastapi.testclient import TestClient

from app import app, store
from backend.audit_runner import AuditRunner
from backend.query_simulator import evaluate_buyer_query

client = TestClient(app)


def test_sequential_updates_preserve_inventory_freeze():
    """P0 #2: Rate hike after a sold-out notice must preserve INVENTORY_FREEZE."""
    store.reset_project("PRJ-GGM-79")
    store.recompile_project(
        "PRJ-GGM-79", "BSP hiked to 8600/sqft. Tower C 2BHK 100% sold out."
    )
    store.recompile_project(
        "PRJ-GGM-79", "BSP hiked to 9100/sqft across all residential towers."
    )

    proj = store.get_project("PRJ-GGM-79")
    assert proj is not None
    constraints = [c["rule_text"] for c in proj["negative_constraints"]]
    assert any("TOWER C 2BHK" in r and "SOLD OUT" in r for r in constraints)
    unit_2bhk = next(u for u in proj["units"] if u["unit_id"] == "TOW-C-2BHK")
    assert unit_2bhk["status"] == "SOLD_OUT"


def test_open_for_booking_lifts_inventory_freeze():
    """P0 #2 Option A: Explicit 'open for booking' lifts prior INVENTORY_FREEZE."""
    store.reset_project("PRJ-GGM-79")
    store.recompile_project("PRJ-GGM-79", "Tower C 2BHK 100% sold out.")
    store.recompile_project("PRJ-GGM-79", "Tower C 2BHK units open for booking.")

    proj = store.get_project("PRJ-GGM-79")
    assert proj is not None
    constraints = [c["rule_text"] for c in proj["negative_constraints"]]
    assert not any("TOWER C 2BHK" in r and "SOLD OUT" in r for r in constraints)
    unit_2bhk = next(u for u in proj["units"] if u["unit_id"] == "TOW-C-2BHK")
    assert unit_2bhk["status"] == "AVAILABLE"


def test_audit_runner_noida_parameterized_no_sector79_leak():
    """P0 #1: Noida audit must not leak Sector 79 / HARERA / Diwali 2026 / ₹8,000 literals."""
    store.reset_project("PRJ-NOI-150")
    runner = AuditRunner(store)
    res = runner.run_benchmark("PRJ-NOI-150")
    assert res["passed"] == 20
    q06 = next(t for t in res["tests"] if t["id"] == "Q06")
    q13 = next(t for t in res["tests"] if t["id"] == "Q13")
    assert "8,000" not in q06["emitted_response"]
    assert "HARERA" not in q13["legal_reference"]
    assert "Order 38/2023" not in q13["legal_reference"]


def test_query_simulator_no_double_rupee_and_dynamic_authority():
    """P1 #3 & #4: Single ₹ prefix and UP RERA citation for Noida."""
    store.reset_project("PRJ-NOI-150")
    proj = store.get_project("PRJ-NOI-150")
    assert proj is not None
    res = evaluate_buyer_query(proj, "What is the all-inclusive price?")
    assert "₹₹" not in res["answer"]
    assert "HARERA" not in res["citation"]


def test_query_simulator_itemized_charges():
    """P1 #5: Itemized charge queries must return exact charge values, not generic summary."""
    store.reset_project("PRJ-GGM-79")
    proj = store.get_project("PRJ-GGM-79")
    assert proj is not None
    club_res = evaluate_buyer_query(proj, "What is the club membership fee?")
    assert club_res["intent"] == "itemized_charge"
    assert "2,50,000" in club_res["answer"]

    edc_res = evaluate_buyer_query(proj, "How much is EDC/IDC?")
    assert edc_res["intent"] == "itemized_charge"
    assert "8,32,500" in edc_res["answer"]


def test_rera_domain_expert_edge_cases():
    from backend.phonetic_currency import format_indian_currency_phonetic
    from backend.query_simulator import evaluate_buyer_query
    from backend.truth_store import TruthStore
    from backend.whatsapp_extractor import (
        check_statutory_override,
        extract_whatsapp_regex,
    )

    # 1. Statutory override edge phrases must all be blocked
    assert check_statutory_override("Possession preponed to Dec 2027") is True
    assert check_statutory_override("Open parking ₹3L") is True
    assert check_statutory_override("RERA carpet area increased to 1300") is True

    # 2. Messy builder circulars: psf shorthand + IFMS not misparsed as invalid BSP
    psf_res = extract_whatsapp_regex("9,200/- psf")
    assert psf_res["bsp_rate"] == 9200
    assert psf_res["invalid_bsp_rate"] is None

    ifms_res = extract_whatsapp_regex("IFMS ₹150/sqft")
    assert ifms_res["invalid_bsp_rate"] is None

    # 3. Phonetic currency rollover at 99,99,999 -> "1 crore rupees" (not "100 lakh rupees")
    assert format_indian_currency_phonetic(9999999) == "1 crore rupees"

    # 4. Buyer query traps: booking amount, GST on IFMS, agreement value vs all-inclusive
    store = TruthStore()
    proj = store.get_project("PRJ-GGM-79")

    book_res = evaluate_buyer_query(proj, "booking amount?")
    assert book_res["intent"] == "unknown"
    assert "sales executive will confirm" in book_res["answer"].lower()

    gst_ifms = evaluate_buyer_query(proj, "GST on IFMS lagega kya?")
    assert gst_ifms["intent"] == "itemized_charge"
    assert "excluded" in gst_ifms["answer"].lower()

    agree_res = evaluate_buyer_query(proj, "all-inclusive vs agreement value?")
    assert agree_res["intent"] == "pricing"
    assert "agreement" in agree_res["answer"].lower()
    assert "1,75,77,500" in agree_res["answer"] or "1,96,77,550" in agree_res["answer"]
