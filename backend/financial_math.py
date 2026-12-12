"""Pure Python decimal financial math engine for real estate pricing and area metrics.

Zero floating-point inaccuracies, zero LLM hallucination risk.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

TWO_PLACES = Decimal("0.01")
ZERO = Decimal(0)


def to_decimal(val: Any) -> Decimal:
    """Safely convert any numeric input or string to a finite Decimal."""
    if val is None or val == "":
        return ZERO
    d = Decimal(str(val))
    if not d.is_finite():
        raise ValueError(
            "ERR_NON_FINITE_DECIMAL: Non-finite numeric value is not allowed."
        )
    return d


def round_curr(val: Decimal) -> Decimal:
    """Round to 2 decimal places for financial calculations."""
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def calculate_loading_percentage(
    carpet_area_sqft: Decimal, super_area_sqft: Decimal
) -> Decimal:
    """Loading % = ((super - carpet) / carpet) * 100.

    Example: 1180 carpet -> 1850 super = 56.8% loading.
    Raises ValueError if carpet_area is zero or negative.
    """
    if carpet_area_sqft <= ZERO:
        raise ValueError(
            "ERR_CARPET_AREA_MISSING: Carpet area must be greater than zero."
        )
    loading = ((super_area_sqft - carpet_area_sqft) / carpet_area_sqft) * Decimal(100)
    return loading.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def calculate_carpet_efficiency(
    carpet_area_sqft: Decimal, super_area_sqft: Decimal
) -> Decimal:
    """Carpet Efficiency % = (carpet / super) * 100.

    Example: 1180 carpet -> 1850 super = 63.8% efficiency.
    Raises ValueError if super_area is zero or negative.
    """
    if super_area_sqft <= ZERO:
        raise ValueError(
            "ERR_SUPER_AREA_MISSING: Super area must be greater than zero."
        )
    eff = (carpet_area_sqft / super_area_sqft) * Decimal(100)
    return eff.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def calculate_unit_pricing(
    super_area_sqft: Decimal,
    carpet_area_sqft: Decimal,
    bsp_rate_sqft: Decimal,
    edc_idc_rate_sqft: Decimal | None = None,
    car_parking_charge: Decimal | None = None,
    club_membership_charge: Decimal | None = None,
    ifms_rate_sqft: Decimal | None = None,
    plc_charge: Decimal | None = None,
    gst_rate_pct: Decimal | None = Decimal("5.0"),
    stamp_duty_pct: Decimal | None = Decimal("7.0"),
    open_parking_requested: bool = False,
) -> dict[str, Any]:
    """Calculates all-inclusive unit price breakdown with zero silent 0 defaults.

    Formula matching locked spec:
    - Base Sale Price (BSP) = super_area * bsp_rate
    - Mandatory Additions: EDC/IDC + Covered Parking + Club + IFMS (+ PLC)
    - Total Out of Pocket = Base Price + Mandatory Additions + GST + Stamp Duty
    """
    if not bsp_rate_sqft.is_finite() or bsp_rate_sqft <= ZERO:
        raise ValueError(
            "ERR_BSP_INVALID: BSP rate per sqft must be a finite number greater than zero."
        )
    if not super_area_sqft.is_finite() or not carpet_area_sqft.is_finite():
        raise ValueError("ERR_AREA_INVALID: Area values must be finite.")
    for label, opt_val in (
        ("edc_idc_rate_sqft", edc_idc_rate_sqft),
        ("car_parking_charge", car_parking_charge),
        ("club_membership_charge", club_membership_charge),
        ("ifms_rate_sqft", ifms_rate_sqft),
        ("plc_charge", plc_charge),
        ("gst_rate_pct", gst_rate_pct),
        ("stamp_duty_pct", stamp_duty_pct),
    ):
        if opt_val is not None and (not opt_val.is_finite() or opt_val < ZERO):
            raise ValueError(
                f"ERR_NEGATIVE_OR_NON_FINITE: {label} must be finite and non-negative."
            )

    # Open parking is permanently non-saleable by law
    open_parking_status = "UNAVAILABLE_BY_LAW"
    open_parking_amount = ZERO

    bsp_total = round_curr(super_area_sqft * bsp_rate_sqft)

    edc_idc_total = (
        round_curr(super_area_sqft * (edc_idc_rate_sqft or ZERO))
        if edc_idc_rate_sqft is not None
        else None
    )
    car_parking_total = (
        round_curr(car_parking_charge) if car_parking_charge is not None else None
    )
    club_total = (
        round_curr(club_membership_charge)
        if club_membership_charge is not None
        else None
    )
    ifms_total = (
        round_curr(super_area_sqft * (ifms_rate_sqft or ZERO))
        if ifms_rate_sqft is not None
        else None
    )
    plc_total = round_curr(plc_charge) if plc_charge is not None else ZERO

    # Check for unspecified mandatory items
    unspecified_items = []
    if edc_idc_total is None:
        unspecified_items.append("EDC/IDC")
    if car_parking_total is None:
        unspecified_items.append("Covered Car Parking")
    if club_total is None:
        unspecified_items.append("Club Membership")
    if ifms_total is None:
        unspecified_items.append("IFMS")

    # shortcut: If any mandatory charge is missing, flag STATUS_UNSPECIFIED for sales desk verification
    mandatory_additions = (
        (edc_idc_total or ZERO)
        + (car_parking_total or ZERO)
        + (club_total or ZERO)
        + (ifms_total or ZERO)
        + plc_total
    )

    subtotal_before_tax = bsp_total + mandatory_additions

    # GST applies on BSP + EDC/IDC + Covered Parking + Club (+ PLC), excluding refundable IFMS.
    # Assumption: Same GST base applied to Noida (whose cost_sheet.csv does not specify IFMS exclusion).
    gst_taxable_base = subtotal_before_tax - (ifms_total or ZERO)
    carpet_sq_m = carpet_area_sqft / Decimal("10.7639")
    if gst_rate_pct is None:
        gst_rate = (
            Decimal("1.0")
            if (gst_taxable_base <= Decimal(4500000) and carpet_sq_m <= Decimal(60))
            else Decimal("5.0")
        )
    else:
        gst_rate = gst_rate_pct

    stamp_rate = stamp_duty_pct if stamp_duty_pct is not None else Decimal("7.0")

    gst_amount = round_curr((gst_taxable_base * gst_rate) / Decimal(100))
    # TODO: Confirm whether state stamp duty base should exclude IFMS/EDC or apply to conveyance value only.
    stamp_duty_amount = round_curr((subtotal_before_tax * stamp_rate) / Decimal(100))
    total_taxes = gst_amount + stamp_duty_amount

    total_all_inclusive = subtotal_before_tax + total_taxes

    loading_pct = calculate_loading_percentage(carpet_area_sqft, super_area_sqft)
    efficiency_pct = calculate_carpet_efficiency(carpet_area_sqft, super_area_sqft)

    return {
        "bsp_rate_sqft": bsp_rate_sqft,
        "super_area_sqft": super_area_sqft,
        "carpet_area_sqft": carpet_area_sqft,
        "carpet_sq_m": round(carpet_sq_m, 2),
        "loading_percentage": loading_pct,
        "carpet_efficiency_percentage": efficiency_pct,
        "bsp_total": bsp_total,
        "edc_idc_total": edc_idc_total,
        "car_parking_total": car_parking_total,
        "open_parking_status": open_parking_status,
        "open_parking_amount": open_parking_amount,
        "club_total": club_total,
        "ifms_total": ifms_total,
        "plc_total": plc_total,
        "mandatory_additions_total": mandatory_additions,
        "subtotal_before_tax": subtotal_before_tax,
        "gst_rate_pct": gst_rate,
        "gst_amount": gst_amount,
        "stamp_duty_pct": stamp_rate,
        "stamp_duty_amount": stamp_duty_amount,
        "total_taxes": total_taxes,
        "total_all_inclusive": total_all_inclusive,
        "unspecified_items": unspecified_items,
        "status": "STATUS_COMPLETE"
        if not unspecified_items
        else "STATUS_UNSPECIFIED_ITEMS_PENDING",
    }
