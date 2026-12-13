"""Phonetic Indian currency formatter for conversational voice agents.

Converts raw integer amounts (e.g. 19686800) into natural, phonetically unambiguous
speech strings (e.g. "1 crore 97 lakhs rupees") compliant with the Indian numbering system.
"""

from decimal import Decimal


def format_indian_currency_commas(amount: float | Decimal) -> str:
    """Formats a number into standard Indian comma separation: ₹1,96,86,800."""
    amt = int(round(Decimal(str(amount))))
    s = str(abs(amt))
    if len(s) <= 3:
        res = s
    else:
        last3 = s[-3:]
        remaining = s[:-3]
        groups = []
        while len(remaining) > 2:
            groups.append(remaining[-2:])
            remaining = remaining[:-2]
        if remaining:
            groups.append(remaining)
        res = ",".join(reversed(groups)) + "," + last3
    
    prefix = "-" if amt < 0 else ""
    return f"{prefix}₹{res}"


def format_indian_crore_decimal(amount: float | Decimal) -> str:
    """Formats amount as decimal Crore or Lakh: ₹1.97 Cr or ₹75.00 L."""
    amt = Decimal(str(amount))
    if abs(amt) >= Decimal(10000000):
        cr = amt / Decimal(10000000)
        return f"₹{cr:.2f} Cr"
    elif abs(amt) >= Decimal(100000):
        lakh = amt / Decimal(100000)
        return f"₹{lakh:.2f} L"
    return format_indian_currency_commas(amount)


def format_indian_currency_phonetic(amount: float | Decimal) -> str:
    """Converts raw integer amount into natural phonetic Indian speech.
    
    Examples:
    - 19686800 -> "1 crore 96 lakh 87 thousand rupees"
    - 13314000 -> "1 crore 33 lakh 14 thousand rupees"
    - 20600000 -> "2 crore 6 lakh rupees"
    - 16400000 -> "1 crore 64 lakh rupees"
    - 8500000  -> "85 lakh rupees"
    - 400000   -> "4 lakh rupees"
    - 75000    -> "75 thousand rupees"
    """
    amt = int(round(Decimal(str(amount))))
    if amt == 0:
        return "zero rupees"
    
    is_negative = amt < 0
    amt = abs(amt)
    
    parts = []
    
    # Crores (>= 10,000,000)
    if amt >= 10000000:
        crores = amt // 10000000
        remainder = amt % 10000000
        lakhs = remainder // 100000
        rem_thousands = remainder % 100000
        thousands = int(round(Decimal(rem_thousands) / Decimal(1000)))
        if thousands >= 100:
            lakhs += 1
            thousands = 0
        if lakhs >= 100:
            crores += 1
            lakhs = 0

        parts.append(f"{crores} crore")
        if lakhs > 0:
            parts.append(f"{lakhs} lakh")
        if thousands > 0:
            parts.append(f"{thousands} thousand")
    elif amt >= 100000:
        # Lakhs (>= 100,000)
        lakhs = amt // 100000
        remainder = amt % 100000
        thousands = int(round(Decimal(remainder) / Decimal(1000)))
        if thousands >= 100:
            lakhs += 1
            thousands = 0
        if lakhs >= 100:
            parts.append(f"{lakhs // 100} crore")
            lakhs = lakhs % 100
        if lakhs > 0:
            parts.append(f"{lakhs} lakh")
        if thousands > 0:
            parts.append(f"{thousands} thousand")
    elif amt >= 1000:
        # Thousands
        thousands = amt // 1000
        remainder = amt % 1000
        parts.append(f"{thousands} thousand")
        if remainder > 0:
            parts.append(f"{remainder}")
    else:
        parts.append(str(amt))
        
    result = " ".join(parts) + " rupees"
    return f"minus {result}" if is_negative else result
