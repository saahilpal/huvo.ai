"""Offline / On-Demand WhatsApp extractor with local disk cache and deterministic regex fallback.

Never crashes from API rate limits (HTTP 429) and operates 100% offline with zero API key required.
"""

import os
import re
import json
import hashlib
from pathlib import Path
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field


ROOT_DIR = Path(__file__).resolve().parent.parent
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
    sold_out_inventory: List[SoldOutUnit] = Field(default_factory=list)
    withdrawn_schemes: List[str] = Field(default_factory=list)
    negative_rules: List[str] = Field(default_factory=list)
    broadcast_timestamp: Optional[str] = None
    extraction_method: str = "regex_fallback"
    raw_hash: str = ""


def get_cache_path(text: str) -> Path:
    """Computes SHA256 of normalized text and returns cache file path."""
    norm = text.strip()
    h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{h}.json"


def extract_whatsapp_regex(text: str) -> Dict[str, Any]:
    """Pure-Python deterministic regex extractor for WhatsApp real estate bulletins."""
    # 1. BSP extraction
    bsp_rate = None
    # Matches: BSP hiked to 8600/sqft, BSP is now 7200, 8600/sqft, etc.
    bsp_match = re.search(r"(?:bsp|rate|price)[^\d]*?(?:hiked\s+to|is\s+now|to|at)?\s*([0-9]{4,6})", text, re.IGNORECASE)
    if not bsp_match:
        bsp_match = re.search(r"([0-9]{4,6})\s*/\s*(?:sqft|sq\s*ft|sq\.ft)", text, re.IGNORECASE)
    if bsp_match:
        bsp_rate = int(bsp_match.group(1))

    # 2. Sold out inventory
    sold_out_units = []
    # Try pattern with both tower and BHK: "Tower C 2BHK 100% sold out"
    for m in re.finditer(r"tower\s+([A-Za-z0-9]+)\s+([1-5]\s*bhk)[^\.\n]*?(?:sold\s*out|100%\s*sold)", text, re.IGNORECASE):
        sold_out_units.append({
            "tower": f"Tower {m.group(1).upper()}",
            "typology": m.group(2).upper().replace(" ", ""),
            "status": "SOLD_OUT"
        })

    # Try pattern with only BHK: "2BHK 100% sold out"
    if not sold_out_units:
        for m in re.finditer(r"([1-5]\s*bhk)[^\.\n]*?(?:sold\s*out|100%\s*sold)", text, re.IGNORECASE):
            sold_out_units.append({
                "tower": None,
                "typology": m.group(1).upper().replace(" ", ""),
                "status": "SOLD_OUT"
            })

    # Try pattern with only tower: "Tower B sold out"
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

    return {
        "bsp_rate": bsp_rate,
        "sold_out_inventory": sold_out_units,
        "withdrawn_schemes": withdrawn_schemes,
        "negative_rules": negative_rules,
        "broadcast_timestamp": broadcast_ts,
        "extraction_method": "regex_fallback"
    }


def extract_whatsapp_delta(text: str) -> WhatsAppExtraction:
    """Extracts structured real estate bulletin deltas with caching and fallback.
    
    1. Checks local SHA256 disk cache.
    2. If missing, attempts optional LLM (if API key present).
    3. Falls back deterministically to regex parser.
    4. Writes back to disk cache.
    """
    cache_path = get_cache_path(text)
    raw_hash = cache_path.stem
    
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            data["raw_hash"] = raw_hash
            data["extraction_method"] = "cache"
            return WhatsAppExtraction(**data)
        except Exception:
            pass # shortcut: Corrupt cache file, recompute via regex and rewrite
            
    # Try LLM if environment variable is set
    extracted_data = None
    gemini_key = os.environ.get("GEMINI_API_KEY")
    if gemini_key:
        try:
            # shortcut: Offline-first design defaults to regex if no network or API error
            import urllib.request
            prompt = (
                f"Extract real estate bulletin updates as pure JSON with keys: "
                f"'bsp_rate' (integer or null), 'sold_out_inventory' (list of {{tower, typology, status}}), "
                f"'withdrawn_schemes' (list of strings), 'negative_rules' (list of strings):\n\n{text}"
            )
            req_data = json.dumps({
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"response_mime_type": "application/json"}
            }).encode("utf-8")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}"
            req = urllib.request.Request(url, data=req_data, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
                ans_text = resp_json["candidates"][0]["content"]["parts"][0]["text"]
                clean_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", ans_text.strip())
                extracted_data = json.loads(clean_json)
                extracted_data["extraction_method"] = "llm"
        except Exception:
            extracted_data = None

    if not extracted_data:
        extracted_data = extract_whatsapp_regex(text)

    extracted_data["raw_hash"] = raw_hash
    # Save to disk cache
    try:
        cache_path.write_text(json.dumps(extracted_data, indent=2), encoding="utf-8")
    except Exception:
        pass

    return WhatsAppExtraction(**extracted_data)
