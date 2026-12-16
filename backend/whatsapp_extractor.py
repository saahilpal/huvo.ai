"""Offline / On-Demand Price & Inventory Bulletin Extractor.

Supports:
1. Groq LLM with strict 8.0s timeout when GROQ_API_KEY is present.
2. Local SHA-256 disk cache (versioned by PARSER_VERSION; never caches failed Groq fallbacks).
3. Pure-Python deterministic regex fallback with zero external dependencies.
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import time
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger("whatsapp_extractor")

PARSER_VERSION = "v3"
ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_env_file():
    env_file = ROOT_DIR / ".env"
    if env_file.exists():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    if k and k not in os.environ:
                        os.environ[k] = v
        except Exception:
            pass


_load_env_file()

if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    CACHE_DIR = Path("/tmp/data/cache")
else:
    CACHE_DIR = ROOT_DIR / "data" / "cache"


class SoldOutUnit(BaseModel):
    tower: str | None = None
    typology: str | None = None
    status: str = "SOLD_OUT"


class WhatsAppExtraction(BaseModel):
    bsp_rate: int | None = Field(default=None, description="Updated Base Sale Price per sqft in INR")
    bsp_delta: int | None = Field(default=None, description="Relative BSP change (+/- INR/sqft)")
    invalid_bsp_rate: int | None = Field(default=None, description="Extracted rate violating ₹1,000 - ₹2,00,000 bounds")
    club_charge: int | None = None
    parking_charge: int | None = None
    edc_idc_rate: int | None = None
    ifms_rate: int | None = None
    gst_rate: float | None = None
    stamp_duty_rate: float | None = None
    sold_out_inventory: list[SoldOutUnit] = Field(default_factory=list)
    reopened_inventory: list[SoldOutUnit] = Field(default_factory=list)
    withdrawn_schemes: list[str] = Field(default_factory=list)
    negative_rules: list[str] = Field(default_factory=list)
    broadcast_timestamp: str | None = None
    extraction_method: str = "regex_fallback"
    extractor_used: str = "regex_fallback"
    extraction_ms: float = 0.0
    raw_hash: str = ""
    changes_detected: bool = True
    needs_review: bool = False
    statutory_override_attempted: bool = False
    statutory_warning: str | None = None
    fallback_reason: str | None = None


def get_cache_path(text: str) -> Path:
    """Computes SHA256 of PARSER_VERSION + normalized text."""
    norm = f"{PARSER_VERSION}:{text.strip()}"
    h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{h}.json"


STATUTORY_PATTERNS = [
    r"change\s*(?:rera\s*)?carpet(?:\s*area)?",
    r"carpet(?:\s*area)?\s*(?:(?::|is\s+now|to|is|=|as|hiked|increased|decreased|expanded|reduced|revised|change[d]?)\s*)?(?:to\s+)?[0-9,]+",
    r"sell\s*open\s*parking",
    r"open\s*parking\s*(?:(?::|for|at|charge|price|rate|cost|sold)\s*)?(?:[₹rs\.\s]*[0-9,\.]+\s*(?:l\b|lakh|lac|cr)|[₹rs\.\s]*[0-9,]+)",
    r"allot\s*open\s*parking",
    r"open\s*parking\s*available\s*for",
    r"rera\s*id\s*(?:changed|is|to|:)",
    r"(?:possession|handover|completion)\s*(?:date\s*)?(?::|moved|extended|preponed|advanced|deferred|changed|is|to)\s*(?:to\s+)?(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+)?20[2-3][0-9](?:-\d{2}-\d{2})?",
]


def _normalize_statutory_text(text: str) -> str:
    s = unicodedata.normalize("NFKC", text)
    s = re.sub(r"[\u00a0\u200b-\u200d\ufeff]", " ", s)
    return re.sub(r"[*_~`]", "", s)


def check_statutory_override(text: str) -> bool:
    """Detects attempts to alter statutory RERA facts (carpet area, possession, open parking)."""
    norm = _normalize_statutory_text(text)
    return any(re.search(pat, norm, re.IGNORECASE) for pat in STATUTORY_PATTERNS)


def _parse_num_token(raw: str) -> int | None:
    s = raw.strip().lower().replace(",", "")
    if s.endswith("k"):
        try:
            d = Decimal(s[:-1]) * Decimal(1000)
            return int(d.to_integral_value()) if d.is_finite() else None
        except InvalidOperation:
            return None
    try:
        d = Decimal(s)
        return int(d.to_integral_value()) if d.is_finite() else None
    except InvalidOperation:
        return None


def _extract_bsp(text: str) -> dict[str, Any]:
    bsp_rate = None
    bsp_delta = None
    invalid_bsp = None

    # Negative rate explicitly tied to BSP/rate/price
    neg_match = re.search(r"(?:bsp|base\s*(?:sale\s*)?price|rate|price)[^\d\-]*?(-[0-9,]+)", text, re.IGNORECASE)
    if neg_match:
        invalid_bsp = _parse_num_token(neg_match.group(1))
        return {"bsp_rate": None, "bsp_delta": None, "invalid_bsp_rate": invalid_bsp}

    # Relative delta: "hiked by 200", "increased by 500", "reduced by 200"
    rel_up = re.search(
        r"(?:bsp|rate|price)[^\.\n]*?(?:hiked|increased|raised|up)\s+by\s+([0-9][0-9,\.]*k?)", text, re.IGNORECASE
    )
    if rel_up:
        val = _parse_num_token(rel_up.group(1))
        if val is not None and 0 < val <= 50000:
            return {"bsp_rate": None, "bsp_delta": val, "invalid_bsp_rate": None}

    rel_down = re.search(
        r"(?:bsp|rate|price)[^\.\n]*?(?:reduced|decreased|cut|down)\s+by\s+([0-9][0-9,\.]*k?)", text, re.IGNORECASE
    )
    if rel_down:
        val = _parse_num_token(rel_down.group(1))
        if val is not None and 0 < val <= 50000:
            return {"bsp_rate": None, "bsp_delta": -val, "invalid_bsp_rate": None}

    # Range: "from 8600 to 8900" -> take target 8900
    from_to = re.search(
        r"(?:bsp|base\s*(?:sale\s*)?price|rate|price)[^\.\n]*?from\s+[₹rs\.\s]*([0-9][0-9,\.]*k?)\s+to\s+[₹rs\.\s]*([0-9][0-9,\.]*k?)",
        text,
        re.IGNORECASE,
    )
    if from_to:
        val = _parse_num_token(from_to.group(2))
        if val is not None:
            if val < 1000 or val > 200000:
                invalid_bsp = val
            else:
                bsp_rate = val
        return {"bsp_rate": bsp_rate, "bsp_delta": None, "invalid_bsp_rate": invalid_bsp}

    # Absolute rate: avoid matching "2 BHK" or ancillary fees (IFMS/EDC/club/parking) as BSP
    cleaned = re.sub(r"\b[1-5]\s*bhk\b", "", text, flags=re.IGNORECASE)
    cleaned = cleaned.replace("/-", " ")
    bsp_match = re.search(
        r"\b(?:bsp|base\s*(?:sale\s*)?price|rate|price)\s*(?:starting\s+at|hiked\s+to|revised\s+to|updated\s+to|is\s+now|is|to|at|:|=)?\s*[₹rs\.\s]*([0-9][0-9,\.]*k?)(?=\s*(?:/\s*sq|per\s*sq|sqft|psf|\b|$))",
        cleaned,
        re.IGNORECASE,
    )
    if not bsp_match and not re.search(r"\b(?:ifms|edc|idc|club|parking)\b", cleaned, re.IGNORECASE):
        bsp_match = re.search(
            r"([0-9][0-9,\.]*k?)\s*(?:(?:/|per)\s*(?:sqft|sq\s*ft|sq\.ft)|psf)\b", cleaned, re.IGNORECASE
        )

    if bsp_match:
        val = _parse_num_token(bsp_match.group(1))
        if val is not None:
            if val < 1000 or val > 200000:
                invalid_bsp = val
            else:
                bsp_rate = val

    return {"bsp_rate": bsp_rate, "bsp_delta": bsp_delta, "invalid_bsp_rate": invalid_bsp}


def extract_whatsapp_regex(text: str) -> dict[str, Any]:
    """Pure-Python deterministic regex extractor for real estate bulletins."""
    statutory_attempt = check_statutory_override(text)
    statutory_warning = (
        "RERA statutory facts (carpet area, possession date, open parking prohibition) cannot be altered "
        "by a commercial sales update. Statutory facts remain unchanged."
        if statutory_attempt
        else None
    )

    bsp_info = _extract_bsp(text)
    bsp_rate = bsp_info["bsp_rate"]
    bsp_delta = bsp_info["bsp_delta"]
    invalid_bsp = bsp_info["invalid_bsp_rate"]

    # Ancillary fees (Club, Covered Parking, EDC/IDC, IFMS, GST, Stamp Duty)
    club_charge = None
    m_club = re.search(r"club(?:\s*(?:fee|membership|charges?))?[^\d\n]{0,25}([0-9][0-9,]{3,8})", text, re.IGNORECASE)
    if m_club:
        club_charge = _parse_num_token(m_club.group(1))

    parking_charge = None
    m_park = re.search(r"covered\s*(?:car\s*)?parking[^\d\n]{0,25}([0-9][0-9,]{3,8})", text, re.IGNORECASE)
    if m_park:
        parking_charge = _parse_num_token(m_park.group(1))

    # Sold out vs reopened inventory (handle negations: "NOT sold out", "still available", "open for booking")
    sold_out_units: list[dict[str, Any]] = []
    reopened_units: list[dict[str, Any]] = []

    for sentence in re.split(r"[\.\n]+", text):
        s = sentence.strip()
        if not s:
            continue
        is_negated = bool(
            re.search(
                r"\b(?:not|no\s+longer|never)\s+sold\s*out\b|\bstill\s+available\b|\bopen\s+for\s+booking\b|\breopened\b",
                s,
                re.IGNORECASE,
            )
        )
        is_sold = bool(re.search(r"\bsold\s*out\b|\b100%\s*sold\b", s, re.IGNORECASE)) and not is_negated

        m_tt = re.search(r"tower\s+([A-Za-z0-9]+)\s+([1-5]\s*bhk)", s, re.IGNORECASE)
        m_t = re.search(r"tower\s+([A-Za-z0-9]+)", s, re.IGNORECASE)
        m_b = re.search(r"([1-5]\s*bhk)", s, re.IGNORECASE)

        if is_negated and (m_tt or m_t or m_b):
            reopened_units.append(
                {
                    "tower": f"Tower {m_tt.group(1).upper()}"
                    if m_tt
                    else (f"Tower {m_t.group(1).upper()}" if m_t else None),
                    "typology": m_tt.group(2).upper().replace(" ", "")
                    if m_tt
                    else (m_b.group(1).upper().replace(" ", "") if m_b else None),
                    "status": "AVAILABLE",
                }
            )
        elif is_sold and (m_tt or m_t or m_b):
            sold_out_units.append(
                {
                    "tower": f"Tower {m_tt.group(1).upper()}"
                    if m_tt
                    else (f"Tower {m_t.group(1).upper()}" if m_t else None),
                    "typology": m_tt.group(2).upper().replace(" ", "")
                    if m_tt
                    else (m_b.group(1).upper().replace(" ", "") if m_b else None),
                    "status": "SOLD_OUT",
                }
            )

    withdrawn_schemes = []
    if re.search(
        r"\bno\s+(?:[a-z]+\s+){0,4}subvention|subvention[^\.\n]*withdrawn|\b(?:10:90|20:80)\b[^\.\n]*(?:withdrawn|closed|inactive)",
        text,
        re.IGNORECASE,
    ):
        withdrawn_schemes.append("All subvention schemes (10:90 / 20:80) withdrawn")

    negative_rules = []
    if re.search(r"do\s+not\s+promise\s+open\s+parking|open\s+parking[^\.\n]*prohibited", text, re.IGNORECASE):
        negative_rules.append("Open parking sale strictly prohibited by law")
    if withdrawn_schemes:
        negative_rules.append("Zero subvention schemes active")
    if bsp_rate:
        negative_rules.append(f"Do not quote stale BSP below ₹{bsp_rate}/sq ft")

    ts_match = re.search(
        r"\[?(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4}[,\s]+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AP]M)?)\]?", text, re.IGNORECASE
    )
    broadcast_ts = ts_match.group(1) if ts_match else None

    changes_detected = (
        bsp_rate is not None
        or bsp_delta is not None
        or invalid_bsp is not None
        or club_charge is not None
        or parking_charge is not None
        or len(sold_out_units) > 0
        or len(reopened_units) > 0
        or len(withdrawn_schemes) > 0
        or statutory_attempt
    )

    # Ambiguous commercial text with rate/price/attached keywords but zero structured extraction
    needs_review = (not changes_detected) and bool(
        re.search(r"\b(?:rate|price|bsp|attached|revised|hike|updated)\b", text, re.IGNORECASE)
    )

    return {
        "bsp_rate": bsp_rate,
        "bsp_delta": bsp_delta,
        "invalid_bsp_rate": invalid_bsp,
        "club_charge": club_charge,
        "parking_charge": parking_charge,
        "sold_out_inventory": sold_out_units,
        "reopened_inventory": reopened_units,
        "withdrawn_schemes": withdrawn_schemes,
        "negative_rules": negative_rules,
        "broadcast_timestamp": broadcast_ts,
        "extraction_method": "regex_fallback",
        "extractor_used": "regex_fallback",
        "changes_detected": changes_detected,
        "needs_review": needs_review,
        "statutory_override_attempted": statutory_attempt,
        "statutory_warning": statutory_warning,
    }


def _call_groq_llm(text: str, api_key: str) -> dict[str, Any] | None:
    """Calls Groq API with strict JSON schema and 8s timeout."""
    try:
        import httpx

        url = "https://api.groq.com/openai/v1/chat/completions"
        system_prompt = (
            "You are a strict data extraction system for Indian real estate price revisions and inventory circulars. "
            "Extract updates into a single JSON object:\n"
            "- bsp_rate: integer or null (new absolute BSP per sqft in INR; if 'from X to Y', use Y; convert '9k' to 9000; never treat BHK count like '2 BHK' as a price)\n"
            "- bsp_delta: integer or null (relative change e.g. 'hiked by 200' -> 200, 'reduced by 200' -> -200)\n"
            "- club_charge: integer or null\n"
            "- parking_charge: integer or null (covered parking only; ignore open parking prices)\n"
            "- sold_out_inventory: list of {tower, typology, status='SOLD_OUT'} ONLY if explicitly sold out (never if 'NOT sold out' or 'still available')\n"
            "- reopened_inventory: list of {tower, typology, status='AVAILABLE'} if explicitly NOT sold out / open for booking\n"
            "- withdrawn_schemes: list of strings\n"
            "- negative_rules: list of strings\n"
            "- broadcast_timestamp: string or null\n"
            "- needs_review: boolean (true if text mentions rate/price/update ambiguously with no clear number)\n"
            "Return only valid JSON."
        )
        candidate_models = [
            m
            for m in [
                os.environ.get("GROQ_MODEL"),
                "qwen/qwen3.8-27b",
                "openai/gpt-oss-20b",
                "llama-3.3-70b-versatile",
            ]
            if m
        ]
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "HuvoFactEngine/1.0",
        }
        with httpx.Client(timeout=8.0) as client:
            for model_name in candidate_models:
                payload = {
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": text},
                    ],
                    "temperature": 0.0,
                    "response_format": {"type": "json_object"},
                }
                resp = client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    content = data["choices"][0]["message"]["content"]
                    parsed = json.loads(content)
                    parsed["extraction_method"] = "groq_llm"
                    parsed["extractor_used"] = "groq_llm"

                    for key in ("sold_out_inventory", "reopened_inventory"):
                        for item in parsed.get(key, []) or []:
                            if isinstance(item, dict):
                                tw = item.get("tower")
                                if tw and isinstance(tw, str) and not tw.lower().startswith("tower"):
                                    item["tower"] = f"Tower {tw.upper()}"

                    bsp = parsed.get("bsp_rate")
                    if bsp is not None:
                        try:
                            bsp = int(bsp)
                            if bsp < 1000 or bsp > 200000:
                                parsed["invalid_bsp_rate"] = bsp
                                parsed["bsp_rate"] = None
                        except Exception:
                            parsed["bsp_rate"] = None
                    if parsed.get("invalid_bsp_rate") is None:
                        neg_m = re.search(
                            r"(?:bsp|base\s*(?:sale\s*)?price|rate|price)[^\d\-]*?(-[0-9,]+)", text, re.IGNORECASE
                        )
                        if neg_m:
                            parsed["invalid_bsp_rate"] = _parse_num_token(neg_m.group(1))
                            parsed["bsp_rate"] = None

                    statutory_attempt = check_statutory_override(text)
                    parsed["statutory_override_attempted"] = statutory_attempt
                    if statutory_attempt:
                        parsed["statutory_warning"] = (
                            "RERA statutory facts (carpet area, possession date, open parking prohibition) cannot be altered "
                            "by a commercial sales update. Statutory facts remain unchanged."
                        )
                    parsed["changes_detected"] = (
                        parsed.get("bsp_rate") is not None
                        or parsed.get("bsp_delta") is not None
                        or parsed.get("invalid_bsp_rate") is not None
                        or parsed.get("club_charge") is not None
                        or parsed.get("parking_charge") is not None
                        or len(parsed.get("sold_out_inventory", []) or []) > 0
                        or len(parsed.get("reopened_inventory", []) or []) > 0
                        or len(parsed.get("withdrawn_schemes", []) or []) > 0
                        or statutory_attempt
                    )
                    if not parsed["changes_detected"] and not parsed.get("needs_review"):
                        parsed["needs_review"] = bool(
                            re.search(r"\b(?:rate|price|bsp|attached|revised|hike|updated)\b", text, re.IGNORECASE)
                        )
                    return parsed
                elif resp.status_code == 404:
                    continue
                else:
                    logger.warning(
                        "Groq API returned HTTP %s for model %s: %s", resp.status_code, model_name, resp.text
                    )
                    break
    except Exception as e:
        logger.warning("Groq API call exception: %s", repr(e))
    return None


def extract_whatsapp_delta(text: str, use_llm: bool = True) -> WhatsAppExtraction:
    """Extracts structured bulletin deltas with versioned cache, Groq LLM, and regex fallback."""
    t0 = time.perf_counter()
    if not text or not text.strip():
        return WhatsAppExtraction(
            extraction_method="regex_fallback", extractor_used="regex_fallback", extraction_ms=0.0
        )
    cache_path = get_cache_path(text)
    raw_hash = cache_path.stem

    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            data["raw_hash"] = raw_hash
            data["extraction_method"] = "cache"
            data["extractor_used"] = "cache"
            data["extraction_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            return WhatsAppExtraction(**data)
        except Exception:
            pass

    extracted_data = None
    fallback_reason = None
    groq_failed = False
    groq_key = os.environ.get("GROQ_API_KEY") if use_llm else None
    if groq_key and groq_key.strip():
        extracted_data = _call_groq_llm(text, groq_key.strip())
        if not extracted_data:
            groq_failed = True
            fallback_reason = "Fallback used (Groq timeout/429)"

    if not extracted_data:
        extracted_data = extract_whatsapp_regex(text)
        if fallback_reason:
            extracted_data["fallback_reason"] = fallback_reason

    extracted_data["raw_hash"] = raw_hash
    extracted_data["extraction_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    if "extractor_used" not in extracted_data:
        extracted_data["extractor_used"] = extracted_data.get("extraction_method", "regex_fallback")

    # Item 13: Never cache regex fallback when Groq call failed
    if not groq_failed:
        with contextlib.suppress(Exception):
            cache_path.write_text(json.dumps(extracted_data, indent=2), encoding="utf-8")

    return WhatsAppExtraction(**extracted_data)


extract_price_inventory_delta = extract_whatsapp_delta
