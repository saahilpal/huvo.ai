"""Tests for financial math calculations."""

from decimal import Decimal
import pytest
from backend.financial_math import (
    calculate_loading_percentage,
    calculate_carpet_efficiency,
    calculate_unit_pricing
)


def test_loading_percentage_standard():
    # 1,180 carpet -> 1,850 super = 56.8% loading
    loading = calculate_loading_percentage(Decimal("1180"), Decimal("1850"))
    assert loading == Decimal("56.8")


def test_carpet_efficiency_standard():
    # 1,180 carpet -> 1,850 super = 63.8% efficiency
    efficiency = calculate_carpet_efficiency(Decimal("1180"), Decimal("1850"))
    assert efficiency == Decimal("63.8")


def test_invalid_areas_raise():
    with pytest.raises(ValueError, match="ERR_CARPET_AREA_MISSING"):
        calculate_loading_percentage(Decimal("0"), Decimal("1850"))
        
    with pytest.raises(ValueError, match="ERR_SUPER_AREA_MISSING"):
        calculate_carpet_efficiency(Decimal("1180"), Decimal("0"))


def test_exact_all_inclusive_pricing():
    """Verify exact formula matches spec:
    Super: 1850 sqft, Carpet: 1180 sqft, BSP: 8600
    BSP Total: 1850 * 8600 = 1,59,10,000
    EDC/IDC: 1850 * 450 = 8,32,500
    Covered Parking: 4,00,000
    Club: 2,50,000
    IFMS: 1850 * 100 = 1,85,000
    Mandatory Additions: 16,67,500
    Subtotal: 1,75,77,500
    GST (5%): 8,78,875
    Stamp Duty (7%): 12,30,425
    Total Taxes: 21,09,300
    Total All-Inclusive: 1,96,86,800
    """
    pricing = calculate_unit_pricing(
        super_area_sqft=Decimal("1850"),
        carpet_area_sqft=Decimal("1180"),
        bsp_rate_sqft=Decimal("8600"),
        edc_idc_rate_sqft=Decimal("450"),
        car_parking_charge=Decimal("400000"),
        club_membership_charge=Decimal("250000"),
        ifms_rate_sqft=Decimal("100"),
        gst_rate_pct=Decimal("5.0"),
        stamp_duty_pct=Decimal("7.0")
    )
    
    assert pricing["bsp_total"] == Decimal("15910000.00")
    assert pricing["edc_idc_total"] == Decimal("832500.00")
    assert pricing["car_parking_total"] == Decimal("400000.00")
    assert pricing["club_total"] == Decimal("250000.00")
    assert pricing["ifms_total"] == Decimal("185000.00")
    assert pricing["mandatory_additions_total"] == Decimal("1667500.00")
    assert pricing["subtotal_before_tax"] == Decimal("17577500.00")
    assert pricing["gst_amount"] == Decimal("878875.00")
    assert pricing["stamp_duty_amount"] == Decimal("1230425.00")
    assert pricing["total_taxes"] == Decimal("2109300.00")
    assert pricing["total_all_inclusive"] == Decimal("19686800.00")
    assert pricing["open_parking_status"] == "UNAVAILABLE_BY_LAW"
    assert pricing["open_parking_amount"] == Decimal("0")
    assert pricing["status"] == "STATUS_COMPLETE"


def test_zero_silent_defaults_flagged():
    """Missing mandatory charges flag status STATUS_UNSPECIFIED_ITEMS_PENDING."""
    pricing = calculate_unit_pricing(
        super_area_sqft=Decimal("1850"),
        carpet_area_sqft=Decimal("1180"),
        bsp_rate_sqft=Decimal("8600"),
        edc_idc_rate_sqft=None, # Missing EDC/IDC
        car_parking_charge=Decimal("400000")
    )
    assert pricing["status"] == "STATUS_UNSPECIFIED_ITEMS_PENDING"
    assert "EDC/IDC" in pricing["unspecified_items"]
