"""Phase 1 Red-Green regression tests for core accuracy (Items 1-6)."""

from decimal import Decimal

from fastapi.testclient import TestClient

from app import app, store
from backend.financial_math import calculate_unit_pricing
from backend.phonetic_currency import format_indian_currency_phonetic
from backend.query_simulator import evaluate_buyer_query
from backend.whatsapp_extractor import extract_whatsapp_regex

client = TestClient(app)


def test_item1_incremental_state_preserves_bsp_and_ancillary():
    store.reset_project("PRJ-GGM-79")
    store.recompile_project("PRJ-GGM-79", "BSP hiked to 9000/sqft")
    r2 = store.recompile_project("PRJ-GGM-79", "Tower B 3BHK sold out")
    assert r2["active_bsp_rate_sqft"] == 9000

    r3 = store.recompile_project("PRJ-GGM-79", "No subvention schemes active")
    assert r3["active_bsp_rate_sqft"] == 9000

    r4 = store.recompile_project("PRJ-GGM-79", "Tower B 3BHK units open for booking")
    assert r4["active_bsp_rate_sqft"] == 9000
    u3 = next(u for u in r4["units"] if u["unit_id"] == "TOW-B-3BHK-LUX")
    assert u3["status"] == "AVAILABLE"


def test_item2_unit_and_tower_extraction_overrides_selected():
    store.reset_project("PRJ-GGM-79")
    proj = store.get_project("PRJ-GGM-79")
    assert proj is not None

    # 2BHK in PRJ-GGM-79 is SOLD_OUT by baseline whatsapp.txt -> must report sold out first
    r_2bhk = evaluate_buyer_query(proj, "price of 2BHK", unit_id="TOW-B-3BHK-LUX")
    assert "2BHK" in r_2bhk["answer"]
    assert "sold out" in r_2bhk["answer"].lower()

    r_area = evaluate_buyer_query(proj, "2 BHK carpet area", unit_id="TOW-B-3BHK-LUX")
    assert "820.0" in r_area["answer"]

    r_4bhk = evaluate_buyer_query(proj, "price of 4BHK", unit_id="TOW-B-3BHK-LUX")
    assert r_4bhk["intent"] == "unit_not_found"
    assert "4BHK" in r_4bhk["answer"]


def test_item3_whatsapp_parser_negations_formats_deltas_and_statutory():
    r_not = extract_whatsapp_regex("Tower B 3BHK is NOT sold out, still available")
    assert r_not["sold_out_inventory"] == []

    r_from_to = extract_whatsapp_regex("BSP reduced from 8600 to 8900")
    assert r_from_to["bsp_rate"] == 8900

    r_comma = extract_whatsapp_regex("BSP hiked to 9,000/sqft")
    assert r_comma["bsp_rate"] == 9000

    r_k = extract_whatsapp_regex("BSP is 9k per sqft")
    assert r_k["bsp_rate"] == 9000

    r_rel = extract_whatsapp_regex("Rate hiked by 200 per sqft")
    assert r_rel["bsp_delta"] == 200
    assert r_rel["invalid_bsp_rate"] is None

    r_2bhk = extract_whatsapp_regex("Rate card attached, 2 BHK")
    assert r_2bhk["invalid_bsp_rate"] is None
    assert r_2bhk["needs_review"] is True

    r_poss = extract_whatsapp_regex("Possession moved to December 2029")
    assert r_poss["statutory_override_attempted"] is True

    r_carpet = extract_whatsapp_regex("Carpet area is now 1400 sqft")
    assert r_carpet["statutory_override_attempted"] is True

    r_anc = extract_whatsapp_regex(
        "Club fee updated to 300000 and covered parking 500000"
    )
    assert r_anc["club_charge"] == 300000
    assert r_anc["parking_charge"] == 500000


def test_item4_gst_excludes_ifms():
    res = calculate_unit_pricing(
        super_area_sqft=Decimal(1850),
        carpet_area_sqft=Decimal(1180),
        bsp_rate_sqft=Decimal(8600),
        edc_idc_rate_sqft=Decimal(450),
        car_parking_charge=Decimal(400000),
        club_membership_charge=Decimal(250000),
        ifms_rate_sqft=Decimal(100),
        gst_rate_pct=Decimal("5.0"),
        stamp_duty_pct=Decimal("7.0"),
    )
    assert res["gst_amount"] == Decimal("869625.00")
    assert res["total_all_inclusive"] == Decimal("19677550.00")
    assert (
        format_indian_currency_phonetic(res["total_all_inclusive"])
        == "1 crore 96 lakh 78 thousand rupees"
    )


def test_item5_query_routing_unknown_hinglish_and_compound():
    store.reset_project("PRJ-GGM-79")
    proj = store.get_project("PRJ-GGM-79")
    assert proj is not None

    for q in [
        "Is there a swimming pool?",
        "home loan from SBI?",
        "asdfgh",
        "When can we do a site visit?",
    ]:
        res = evaluate_buyer_query(proj, q)
        assert res["intent"] == "unknown"
        assert (
            res["answer"]
            == "I don't have that information. Our sales executive will confirm it."
        )
        assert "Verified" not in res["status_label"]

    r_disc = evaluate_buyer_query(proj, "5% discount?")
    assert r_disc["intent"] != "subvention"

    r_comp = evaluate_buyer_query(proj, "I don't want open parking, what is the price?")
    assert "open" in r_comp["answer"].lower() and "1,96,77,550" in r_comp["answer"]

    r_hinglish = evaluate_buyer_query(proj, "Parking ke liye alag se paisa lagega?")
    assert r_hinglish["intent"] == "parking"
    assert r_hinglish["is_blocked"] is True


def test_item6_upload_validation_and_full_csv_application():
    store.reset_project("PRJ-GGM-79")

    r_bad = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=bad.csv",
        content=b"ColA,ColB\n1,2\n",
    )
    assert r_bad.status_code == 400

    r_empty = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=empty.csv", content=b""
    )
    assert r_empty.status_code == 400

    csv_body = b"Item,Category,Basis,Rate_INR,Remarks\nClub,CLUB,Fixed,350000,Hiked\nParking,PARKING,Fixed,500000,Hiked\n"
    r_ok = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=club.csv", content=csv_body
    )
    assert r_ok.status_code == 200
    u3 = next(
        u for u in r_ok.json()["project"]["units"] if u["unit_id"] == "TOW-B-3BHK-LUX"
    )
    assert u3["pricing"]["club_total"] == 350000
    assert u3["pricing"]["car_parking_total"] == 500000

    # Text with 2026 but NO Diwali must not fabricate Diwali 2026
    r_txt = client.post(
        "/api/v1/projects/PRJ-GGM-79/upload?filename=note.txt",
        content=b"Updated Q2 2026 circular: BSP is 8800/sqft",
    )
    assert r_txt.status_code == 200
    assert not any("Diwali 2026" in b for b in r_txt.json()["blocked_changes"])
