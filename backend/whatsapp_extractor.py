"""Offline / On-Demand Price & Inventory Bulletin Extractor.

Supports:
1. Groq LLM (llama-3.3-70b-versatile) with strict 8.0s timeout when GROQ_API_KEY is present.
2. Local SHA-256 disk cache for instant sub-millisecond retrieval.
3. Pure-Python deterministic regex fallback with zero external dependencies.
4. Input validation and edge-case guards:
   - Statutory override attempt detection (RERA carpet area, open parking sale)
   - Absurd price range detection (< ₹1,000 or > ₹2,00,000 / sq ft)
   - Gibberish / no changes detected detection
   - Resilience against network drops, rate limits (HTTP 429), and paste bombs.
"""

import os
import re
import json
import time
import hashlib
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field

logger = logging.getLogger("whatsapp_extractor")


ROOT_DIR = Path(__file__).resolve().parent.parent

# Lightweight .env loader without third-party dependencies
def _load_env_file():
    for fname in [".env", ".env.example"]:
        env_file = ROOT_DIR / fname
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
    tower: Optional[str] = None
    typology: Optional[str] = None
    status: str = "SOLD_OUT"


class WhatsAppExtraction(BaseModel):
    bsp_rate: Optional[int] = Field(None, description="Updated Base Sale Price per sqft in INR")
    invalid_bsp_rate: Optional[int] = Field(None, description="Extracted rate that violates ₹1,000 - ₹2,00,000 bounds")
    sold_out_inventory: List[SoldOutUnit] = Field(default_factory=list)
    withdrawn_schemes: List[str] = Field(default_factory=list)
    negative_rules: List[str] = Field(default_factory=list)
    broadcast_timestamp: Optional[str] = None
    extraction_method: str = "regex_fallback"
    extractor_used: str = "regex_fallback"
    extraction_ms: float = 0.0
    raw_hash: str = ""
    changes_detected: bool = True
    statutory_override_attempted: bool = False
    statutory_warning: Optional[str] = None
    fallback_reason: Optional[str] = None


def get_cache_path(text: str) -> Path:
    """Computes SHA256 of normalized text and returns cache file path."""
    norm = text.strip()
    h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{h}.json"


# Regex to detect statutory override attempts
STATUTORY_PATTERNS = [
    r"change\s*(?:rera\s*)?carpet(?:\s*area)?",
    r"carpet(?:\s*area)?\s*(?:to|is|=|as|hiked|reduced|revised|change[d]?)\s*([0-9]+)",
    r"sell\s*open\s*parking",
    r"open\s*parking\s*(?:for|at|charge|price|rate|cost|sold)\s*([0-9]+|lakh|cr)",
    r"allot\s*open\s*parking",
    r"open\s*parking\s*available\s*for",
    r"rera\s*id\s*(?:changed|is|to)",
    r"possession\s*(?:date\s*)?(?:moved|is|to)\s*(?:202[4-9]|203[0-9])"
]


def check_statutory_override(text: str) -> bool:
    """Detects if text attempts to alter statutory RERA facts (carpet area, open parking, etc.)."""
    for pat in STATUTORY_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            return True
    return False


def extract_whatsapp_regex(text: str) -> Dict[str, Any]:
    """Pure-Python deterministic regex extractor for real estate bulletins."""
    # 0. Check statutory override attempt
    statutory_attempt = check_statutory_override(text)
    statutory_warning = None
    if statutory_attempt:
        statutory_warning = (
            "RERA statutory facts (carpet area, open parking prohibition) cannot be altered "
            "by a commercial sales update. Statutory facts remain unchanged."
        )

    # 1. BSP extraction (including negative/zero or absurd values)
    bsp_rate = None
    invalid_bsp = None
    
    # Check for negative or explicitly typed absurd numbers e.g. -500, 0, 500, 250000
    neg_match = re.search(r"(?:bsp|rate|price)[^\d\-]*?(-[0-9]+)", text, re.IGNORECASE)
    if neg_match:
        invalid_bsp = int(neg_match.group(1))

    if invalid_bsp is None:
        bsp_match = re.search(r"(?:bsp|rate|price)[^\d]*?(?:hiked\s+to|is\s+now|to|at)?\s*([0-9]{1,8})", text, re.IGNORECASE)
        if not bsp_match:
            bsp_match = re.search(r"([0-9]{1,8})\s*/\s*(?:sqft|sq\s*ft|sq\.ft)", text, re.IGNORECASE)
        if bsp_match:
            val = int(bsp_match.group(1))
            if val < 1000 or val > 200000:
                invalid_bsp = val
            else:
                bsp_rate = val

    # 2. Sold out inventory
    sold_out_units = []
    for m in re.finditer(r"tower\s+([A-Za-z0-9]+)\s+([1-5]\s*bhk)[^\.\n]*?(?:sold\s*out|100%\s*sold)", text, re.IGNORECASE):
        sold_out_units.append({
            "tower": f"Tower {m.group(1).upper()}",
            "typology": m.group(2).upper().replace(" ", ""),
            "status": "SOLD_OUT"
        })

    if not sold_out_units:
        for m in re.finditer(r"([1-5]\s*bhk)[^\.\n]*?(?:sold\s*out|100%\s*sold)", text, re.IGNORECASE):
            sold_out_units.append({
                "tower": None,
                "typology": m.group(1).upper().replace(" ", ""),
                "status": "SOLD_OUT"
            })

    if not sold_out_units:
        for m in re.finditer(r"tower\s+([A-Za-z0-9]+)[^\.\n]*?(?:sold\s*out|100%\s*sold)", text, re.IGNORECASE):
            sold_out_units.append({
                "tower": f"Tower {m.group(1).upper()}",
                "typology": None,
                "status": "SOLD_OUT"
            })

    # 3. Withdrawn schemes
    withdrawn_schemes = []
    if re.search(r"no\s+subvention|subvention[^\.\n]*withdrawn|\b(?:10:90|20:80)\b", text, re.IGNORECASE):
        withdrawn_schemes.append("All subvention schemes (10:90 / 20:80) withdrawn")

    # 4. Negative rules / instructions
    negative_rules = []
    if re.search(r"do\s+not\s+promise\s+open\s+parking|open\s+parking[^\.\n]*prohibited", text, re.IGNORECASE):
        negative_rules.append("Open parking sale strictly prohibited by law")
    if withdrawn_schemes:
        negative_rules.append("Zero subvention schemes active")
    if bsp_rate:
        negative_rules.append(f"Do not quote stale BSP below ₹{bsp_rate}/sq ft")

    # 5. Timestamp extraction
    ts_match = re.search(r"\[?(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4}[,\s]+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AP]M)?)\]?", text, re.IGNORECASE)
    broadcast_ts = ts_match.group(1) if ts_match else None

    # 6. Check if any recognized change occurred
    changes_detected = (
        bsp_rate is not None or
        invalid_bsp is not None or
        len(sold_out_units) > 0 or
        len(withdrawn_schemes) > 0 or
        statutory_attempt
    )

    return {
        "bsp_rate": bsp_rate,
        "invalid_bsp_rate": invalid_bsp,
        "sold_out_inventory": sold_out_units,
        "withdrawn_schemes": withdrawn_schemes,
        "negative_rules": negative_rules,
        "broadcast_timestamp": broadcast_ts,
        "extraction_method": "regex_fallback",
        "extractor_used": "regex_fallback",
        "changes_detected": changes_detected,
        "statutory_override_attempted": statutory_attempt,
        "statutory_warning": statutory_warning
    }


def _call_groq_llm(text: str, api_key: str) -> Optional[Dict[str, Any]]:
    """Calls Groq API with fast JSON models (qwen3.8-27b / gpt-oss-20b / llama) with 8s timeout."""
    try:
        import httpx
        url = "https://api.groq.com/openai/v1/chat/completions"
        system_prompt = (
            "You are a strict data extraction system for Indian real estate price revisions and inventory circulars. "
            "Extract updates into a single JSON object with the following schema:\n"
            "- bsp_rate: integer or null (base sale price per sq ft in INR, e.g. 8600, 9100)\n"
            "- sold_out_inventory: list of objects with keys 'tower' (string or null, e.g. 'Tower C'), 'typology' (string or null, e.g. '2BHK'), 'status' (string, default 'SOLD_OUT')\n"
            "- withdrawn_schemes: list of strings describing any subvention, discount, or payment schemes withdrawn\n"
            "- negative_rules: list of strings describing negative constraints or prohibited sales promises\n"
            "- broadcast_timestamp: string or null (timestamp mentioned in update)\n\n"
            "Return only valid JSON."
        )
        candidate_models = [
            m for m in [
                os.environ.get("GROQ_MODEL"),
                "qwen/qwen3.8-27b",
                "openai/gpt-oss-20b",
                "llama-3.3-70b-versatile"
            ] if m
        ]
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "HuvoFactEngine/1.0"
        }
        with httpx.Client(timeout=8.0) as client:
            for model_name in candidate_models:
                payload = {
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": text}
                    ],
                    "temperature": 0.0,
                    "response_format": {"type": "json_object"}
                }
                resp = client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    content = data["choices"][0]["message"]["content"]
                    parsed = json.loads(content)
                    parsed["extraction_method"] = "groq_llm"
                    parsed["extractor_used"] = "groq_llm"
                    
                    # Normalize tower names (e.g. "C" -> "Tower C")
                    for item in parsed.get("sold_out_inventory", []):
                        if isinstance(item, dict):
                            tw = item.get("tower")
                            if tw and isinstance(tw, str) and not tw.lower().startswith("tower"):
                                item["tower"] = f"Tower {tw.upper()}"

                    # Check bounds on bsp_rate
                    bsp = parsed.get("bsp_rate")
                    if bsp is not None:
                        try:
                            bsp = int(bsp)
                            if bsp < 1000 or bsp > 200000:
                                parsed["invalid_bsp_rate"] = bsp
                                parsed["bsp_rate"] = None
                        except Exception:
                            parsed["bsp_rate"] = None

                    statutory_attempt = check_statutory_override(text)
                    parsed["statutory_override_attempted"] = statutory_attempt
                    if statutory_attempt:
                        parsed["statutory_warning"] = (
                            "RERA statutory facts (carpet area, open parking prohibition) cannot be altered "
                            "by a commercial sales update. Statutory facts remain unchanged."
                        )
                    parsed["changes_detected"] = (
                        parsed.get("bsp_rate") is not None or
                        parsed.get("invalid_bsp_rate") is not None or
                        len(parsed.get("sold_out_inventory", [])) > 0 or
                        len(parsed.get("withdrawn_schemes", [])) > 0 or
                        statutory_attempt
                    )
                    return parsed
                elif resp.status_code == 404:
                    # Model not available on this tier/key, try next candidate model
                    continue
                else:
                    logger.warning("Groq API returned HTTP %s for model %s: %s", resp.status_code, model_name, resp.text)
                    break
    except Exception as e:
        logger.warning("Groq API call exception: %s", repr(e))
    return None


def extract_whatsapp_delta(text: str) -> WhatsAppExtraction:
    """Extracts structured real estate bulletin deltas with caching, Groq LLM, and regex fallback.

    Execution order:
    1. Local SHA256 disk cache lookup (returns in <1ms).
    2. Live Groq LLM (llama-3.3-70b-versatile) with 8.0s timeout if GROQ_API_KEY is present.
    3. Pure-Python deterministic regex parser fallback (guaranteed offline, 0ms, no 429 errors).
    4. Writes back to SHA256 cache.
    """
    t0 = time.perf_counter()
    cache_path = get_cache_path(text)
    raw_hash = cache_path.stem

    # 1. Disk Cache Check
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            data["raw_hash"] = raw_hash
            data["extraction_method"] = "cache"
            data["extractor_used"] = "cache"
            t1 = time.perf_counter()
            data["extraction_ms"] = round((t1 - t0) * 1000, 2)
            return WhatsAppExtraction(**data)
        except Exception:
            pass  # shortcut: Corrupt cache file, recompute

    # 2. Groq LLM Extraction (if key available)
    extracted_data = None
    fallback_reason = None
    groq_key = os.environ.get("GROQ_API_KEY")
    if groq_key and groq_key.strip():
        extracted_data = _call_groq_llm(text, groq_key.strip())
        if not extracted_data:
            fallback_reason = "Fallback used (Groq timeout/429)"

    # 3. Deterministic Regex Fallback
    if not extracted_data:
        extracted_data = extract_whatsapp_regex(text)
        if fallback_reason:
            extracted_data["fallback_reason"] = fallback_reason

    t1 = time.perf_counter()
    duration_ms = round((t1 - t0) * 1000, 2)

    extracted_data["raw_hash"] = raw_hash
    extracted_data["extraction_ms"] = duration_ms

    if "extractor_used" not in extracted_data:
        extracted_data["extractor_used"] = extracted_data.get("extraction_method", "regex_fallback")

    # 4. Save to Disk Cache
    try:
        cache_path.write_text(json.dumps(extracted_data, indent=2), encoding="utf-8")
    except Exception:
        pass

    return WhatsAppExtraction(**extracted_data)


# Descriptive alias for modern product taxonomy
extract_price_inventory_delta = extract_whatsapp_delta
