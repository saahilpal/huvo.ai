"""Tests for Indian phonetic currency speech formatter."""

from backend.phonetic_currency import (
    format_indian_crore_decimal,
    format_indian_currency_commas,
    format_indian_currency_phonetic,
)


def test_commas_formatting():
    assert format_indian_currency_commas(19686800) == "₹1,96,86,800"
    assert format_indian_currency_commas(400000) == "₹4,00,000"
    assert format_indian_currency_commas(8600) == "₹8,600"


def test_crore_decimal_formatting():
    assert format_indian_crore_decimal(19686800) == "₹1.97 Cr"
    assert format_indian_crore_decimal(20600000) == "₹2.06 Cr"
    assert format_indian_crore_decimal(8500000) == "₹85.00 L"


def test_phonetic_currency_speech():
    assert format_indian_currency_phonetic(19686800) == "1 crore 96 lakh 87 thousand rupees"
    assert format_indian_currency_phonetic(20308400) == "2 crore 3 lakh 8 thousand rupees"
    assert format_indian_currency_phonetic(13314000) == "1 crore 33 lakh 14 thousand rupees"
    assert format_indian_currency_phonetic(20600000) == "2 crore 6 lakh rupees"
    assert format_indian_currency_phonetic(16400000) == "1 crore 64 lakh rupees"
    assert format_indian_currency_phonetic(8500000) == "85 lakh rupees"
    assert format_indian_currency_phonetic(400000) == "4 lakh rupees"
    assert format_indian_currency_phonetic(75000) == "75 thousand rupees"
    assert format_indian_currency_phonetic(0) == "zero rupees"
