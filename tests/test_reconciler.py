"""Tests for Split-Type Authority Cascade Reconciler."""

from pathlib import Path

from backend.reconciler import Reconciler


def test_reconciler_gurugram_fixture():
    prj_dir = Path("data/fixtures/PRJ-GGM-79")
    reconciler = Reconciler(prj_dir)
    data = reconciler.reconcile()

    # Statutory fact checks
    assert data["rera_registration_number"] == "GGM/79/2024/01"
    assert data["sanctioned_completion_date"] == "2028-12-31"

    # Commercial fact checks: WhatsApp ₹8,600 overrode Cost Sheet ₹8,200
    assert data["active_bsp_rate_sqft"] == 8600

    # Diff ledger checks
    diff_fields = [d["field_name"] for d in data["reconciliation_diffs"]]
    assert any("Base Sale Price" in f for f in diff_fields)
    assert any("Handover" in f or "Completion" in f for f in diff_fields)
    assert any("Open Car Parking" in f for f in diff_fields)
    assert any("Area Quoted" in f for f in diff_fields)

    # Typologies checks
    units = {u["unit_id"]: u for u in data["units"]}
    unit_3bhk = units["TOW-B-3BHK-LUX"]
    assert unit_3bhk["carpet_area_sqft"] == 1180.0
    assert unit_3bhk["super_area_sqft"] == 1850.0
    assert unit_3bhk["loading_percentage"] == 56.8
    assert unit_3bhk["carpet_efficiency_percentage"] == 63.8
    assert unit_3bhk["pricing"]["total_all_inclusive"] == 19677550
    assert (
        unit_3bhk["pricing"]["phonetic_speech_text"]
        == "1 crore 96 lakh 78 thousand rupees"
    )

    # Tower C 2BHK should be marked SOLD_OUT per WhatsApp
    unit_2bhk = units["TOW-C-2BHK"]
    assert unit_2bhk["status"] == "SOLD_OUT"


def test_recompile_with_live_whatsapp_override():
    prj_dir = Path("data/fixtures/PRJ-GGM-79")
    reconciler = Reconciler(prj_dir)
    live_broadcast = "Price revision: BSP hiked to 9100/sqft for all towers. Tower B 3BHK 100% sold out."
    data = reconciler.reconcile(live_whatsapp_text=live_broadcast)

    assert data["active_bsp_rate_sqft"] == 9100
    units = {u["unit_id"]: u for u in data["units"]}
    unit_3bhk = units["TOW-B-3BHK-LUX"]
    assert unit_3bhk["status"] == "SOLD_OUT"
    assert unit_3bhk["pricing"]["bsp_rate_sqft"] == 9100
    # Total price recalculates dynamically
    assert unit_3bhk["pricing"]["total_all_inclusive"] > 19686800
    assert "2 crore" in unit_3bhk["pricing"]["phonetic_speech_text"]
