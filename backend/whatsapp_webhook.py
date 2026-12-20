"""$0-cost deterministic inbound WhatsApp builder-update webhook.

Supports:
- Standard Webhooks (application/json + webhook-id, webhook-timestamp, webhook-signature)
- HMAC-SHA256 Webhooks (application/json + X-Hub-Signature-256)
- Audit visibility via GET /api/v1/webhooks/whatsapp/events

Zero LLM calls on the webhook path. Fail-closed signature verification.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import time
import unicodedata
import uuid
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse

from backend.financial_math import calculate_unit_pricing
from backend.phonetic_currency import (
    format_indian_currency_commas,
    format_indian_currency_phonetic,
)
from backend.structured_logger import log_webhook_event
from backend.truth_store import TruthStore
from backend.whatsapp_extractor import check_statutory_override

router = APIRouter(tags=["WhatsApp Webhooks"])
logger = logging.getLogger(__name__)

_store_getter: Callable[[], TruthStore] | None = None
_request_store_getter: Callable[[Request], TruthStore] | None = None


def is_simulator_mode() -> bool:
    """Return True only when server-side SIMULATOR_MODE env var is explicitly 'true'."""
    return os.environ.get("SIMULATOR_MODE", "false").strip().lower() == "true"


def set_store_getter(fn: Callable[[], TruthStore]) -> None:
    global _store_getter
    _store_getter = fn


def set_request_store_getter(fn: Callable[[Request], TruthStore]) -> None:
    global _request_store_getter
    _request_store_getter = fn


def _get_store(request: Request | None = None) -> TruthStore:
    if (
        request is not None
        and _request_store_getter is not None
        and (request.headers.get("x-session-id") or request.cookies.get("huvo_session_id"))
    ):
        return _request_store_getter(request)
    if _store_getter is not None:
        return _store_getter()
    from app import store

    return store


def _get_db_conn(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def ensure_webhook_schema(db_path: Path) -> None:
    """Creates webhook tables and seeds the authorized v1 builder sender."""
    conn = _get_db_conn(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS authorized_senders (
                phone_e164 TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                role TEXT NOT NULL,
                default_project TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS whatsapp_webhook_events (
                provider TEXT NOT NULL,
                message_id TEXT NOT NULL,
                sender_e164 TEXT NOT NULL,
                project_id TEXT,
                raw_text TEXT NOT NULL,
                outcome TEXT NOT NULL,
                http_status INTEGER NOT NULL,
                reply_preview TEXT NOT NULL,
                received_at REAL NOT NULL,
                outbound_wamid TEXT,
                reply_http_status INTEGER,
                reply_error TEXT,
                delivery_status TEXT,
                delivery_error_code INTEGER,
                delivery_error_detail TEXT,
                delivery_updated_at REAL,
                PRIMARY KEY (provider, message_id)
            );
            CREATE INDEX IF NOT EXISTS idx_webhook_events_wamid ON whatsapp_webhook_events(outbound_wamid);

            CREATE TABLE IF NOT EXISTS whatsapp_pending_actions (
                action_id TEXT PRIMARY KEY,
                sender_e164 TEXT NOT NULL,
                project_id TEXT NOT NULL,
                unit_type TEXT,
                field_name TEXT NOT NULL,
                old_value_dec TEXT NOT NULL,
                new_value_dec TEXT NOT NULL,
                expected_version INTEGER NOT NULL,
                confirm_code TEXT NOT NULL,
                is_fat_finger INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                resolved_at REAL,
                staging_message_id TEXT
            );

            CREATE TABLE IF NOT EXISTS whatsapp_wizard_state (
                sender_e164 TEXT PRIMARY KEY,
                step TEXT NOT NULL,
                project_id TEXT,
                field_name TEXT,
                target_unit TEXT,
                draft_value TEXT,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS price_history (
                history_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                unit_type TEXT,
                field_name TEXT NOT NULL,
                old_value_dec TEXT NOT NULL,
                new_value_dec TEXT NOT NULL,
                source TEXT NOT NULL,
                actor_masked TEXT NOT NULL,
                confirm_code TEXT,
                message_id TEXT,
                project_version INTEGER NOT NULL,
                created_at REAL NOT NULL
            );
            """
        )
        conn.execute("BEGIN IMMEDIATE")
        existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(whatsapp_webhook_events)").fetchall()}
        for col_name, col_type in (
            ("outbound_wamid", "TEXT"),
            ("reply_http_status", "INTEGER"),
            ("reply_error", "TEXT"),
            ("delivery_status", "TEXT"),
            ("delivery_error_code", "INTEGER"),
            ("delivery_error_detail", "TEXT"),
            ("delivery_updated_at", "REAL"),
        ):
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE whatsapp_webhook_events ADD COLUMN {col_name} {col_type}")
        pend_cols = {r[1] for r in conn.execute("PRAGMA table_info(whatsapp_pending_actions)").fetchall()}
        if "staging_message_id" not in pend_cols:
            conn.execute("ALTER TABLE whatsapp_pending_actions ADD COLUMN staging_message_id TEXT")
        now = time.time()
        env_senders = [s.strip() for s in os.environ.get("HUVO_AUTHORIZED_SENDERS", "").split(",") if s.strip()]
        if env_senders:
            normalized_senders = [n for s in env_senders if (n := normalize_phone_e164(s))]
            if normalized_senders:
                placeholders = ",".join("?" for _ in normalized_senders)
                conn.execute(
                    f"UPDATE authorized_senders SET is_active = 0 WHERE phone_e164 NOT IN ({placeholders})",
                    tuple(normalized_senders),
                )
            for e164 in normalized_senders:
                conn.execute(
                    """
                    INSERT INTO authorized_senders (phone_e164, display_name, role, default_project, is_active, created_at)
                    VALUES (?, ?, ?, ?, 1, ?)
                    ON CONFLICT(phone_e164) DO UPDATE SET is_active = 1
                    """,
                    (e164, "Authorized Builder", "builder_admin", "PRJ-GGM-79", now),
                )
        elif is_simulator_mode() or os.environ.get("PYTEST_CURRENT_TEST"):
            conn.execute(
                """
                INSERT INTO authorized_senders (phone_e164, display_name, role, default_project, is_active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(phone_e164) DO UPDATE SET is_active = 1
                """,
                ("+919999999999", "Authorized Builder", "builder_admin", "PRJ-GGM-79", now),
            )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def mask_phone_e164(phone: str) -> str:
    """Masks middle digits of E.164 phone number: +91••••••3210."""
    if not phone:
        return ""
    if len(phone) <= 7:
        return phone[:2] + "•" * max(0, len(phone) - 4) + phone[-2:]
    return f"{phone[:3]}{'•' * (len(phone) - 7)}{phone[-4:]}"


def normalize_phone_e164(raw_phone: str) -> str | None:
    """Normalizes WhatsApp phone strings to E.164 (+919999999999)."""
    s = (raw_phone or "").strip()
    if s.lower().startswith("whatsapp:"):
        s = s[9:].strip()
    digits = re.sub(r"[^\d+]", "", s)
    if not digits:
        return None
    if digits.startswith("+"):
        clean = "+" + re.sub(r"\D", "", digits[1:])
    elif len(digits) == 10 and digits[0] in "6789":
        clean = "+91" + digits
    else:
        clean = "+" + re.sub(r"\D", "", digits)
    if not re.fullmatch(r"\+[1-9]\d{7,14}", clean):
        return None
    return clean


def normalize_inbound_text(text: str) -> str:
    """Applies NFKC normalization and strips WhatsApp formatting/invisible chars."""
    t = unicodedata.normalize("NFKC", text or "")
    t = re.sub(r"[\u00a0\u200b-\u200d\ufeff\u202a-\u202e\u2066-\u2069]", " ", t)
    t = re.sub(r"[*_~`]", "", t)
    t = re.sub(r"/-", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _get_webhook_secrets() -> list[str]:
    raw = os.environ.get("HUVO_WEBHOOK_SECRETS", "")
    return [s.strip() for s in raw.split(",") if s.strip()]


def _detect_provider(request: Request) -> tuple[str, str]:
    """Enforces strict 1-to-1 (media_type, signature_header) binding."""
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    has_std = bool(
        request.headers.get("webhook-id")
        or request.headers.get("webhook-timestamp")
        or request.headers.get("webhook-signature")
    )
    has_hmac = bool(request.headers.get("x-hub-signature-256"))

    present = [name for name, flag in [("standard", has_std), ("hmac_sha256", has_hmac)] if flag]
    if len(present) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_MULTIPLE_SIGNATURES",
                "message": "Multiple provider signature headers are not allowed.",
            },
        )
    if len(present) == 0:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "status": "error",
                "error_code": "ERR_MISSING_SIGNATURE",
                "message": "Missing webhook signature header.",
            },
        )

    provider = present[0]
    if content_type != "application/json":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_MEDIA_TYPE_MISMATCH",
                "message": f"{provider} webhook requires application/json.",
            },
        )
    return provider, content_type


def _verify_standard_webhook(request: Request, raw_body: bytes, secrets_list: list[str]) -> None:
    wh_id = request.headers.get("webhook-id", "")
    wh_ts = request.headers.get("webhook-timestamp", "")
    wh_sig = request.headers.get("webhook-signature", "")
    if not wh_id or not wh_ts or not wh_sig:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing Standard Webhooks headers.")

    try:
        ts_int = int(wh_ts)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook-timestamp.")

    if abs(int(time.time()) - ts_int) > 300:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Stale Standard Webhooks timestamp.")

    try:
        body_text = raw_body.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UTF-8 request body.")

    signed_payload = f"{wh_id}.{wh_ts}.{body_text}".encode()
    tokens = [tok.strip() for tok in wh_sig.split(" ") if tok.strip()]

    matched = False
    for sec in secrets_list:
        if sec.startswith("whsec_"):
            try:
                key = base64.b64decode(sec.removeprefix("whsec_"), validate=True)
            except (binascii.Error, ValueError):
                continue
        else:
            key = sec.encode("utf-8")
        expected_b64 = base64.b64encode(hmac.new(key, signed_payload, hashlib.sha256).digest()).decode("ascii")
        expected_tok = f"v1,{expected_b64}"
        for tok in tokens:
            if hmac.compare_digest(tok, expected_tok):
                matched = True

    if not matched:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Standard Webhooks signature.")


def _verify_hmac_sha256_webhook(request: Request, raw_body: bytes, secrets_list: list[str]) -> None:
    sig_hdr = request.headers.get("x-hub-signature-256", "")
    if not sig_hdr.startswith("sha256="):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid X-Hub-Signature-256 format.")

    matched = False
    for sec in secrets_list:
        expected = "sha256=" + hmac.new(sec.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig_hdr, expected):
            matched = True

    if not matched:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook HMAC signature.")


def _parse_decimal_rate(text: str) -> tuple[Decimal | None, str | None]:
    """Parses a single BSP rate update from normalized text; rejects compound multi-unit updates."""
    field_id, val, err = _parse_free_text_update(text)
    if err:
        return None, err
    if field_id != "field:bsp":
        return None, None
    return val, None


def _parse_free_text_update(text: str) -> tuple[str | None, Decimal | None, str | None]:
    """Parses a single commercial field update (BSP, EDC, parking, club, IFMS, PLC) from normalized text."""
    has_sold_out = bool(re.search(r"\bsold\s*out\b", text, re.IGNORECASE))
    field_patterns: list[tuple[str, str]] = [
        ("field:bsp", r"(?:\bbsp(?=\s*[-0-9₹rs])|\bbsp\b|\bbase\s*(?:sale\s*)?price\b|\brate\b|\bprice\b)"),
        ("field:edc_idc", r"\b(?:edc\s*/?\s*idc|edc|idc)\b"),
        ("field:car_parking", r"\b(?:covered\s+)?(?:car\s+)?parking\b"),
        ("field:club", r"\bclub(?:\s+membership)?\b"),
        ("field:ifms", r"\bifms(?:\s+deposit)?\b"),
        ("field:plc", r"\bplc(?:\s+charge)?\b"),
    ]
    matched_fields = [fid for fid, pat in field_patterns if re.search(pat, text, re.IGNORECASE)]

    if has_sold_out and matched_fields:
        return None, None, "Compound multi-unit updates are not supported. Send one update at a time (e.g. 'BSP 9200')."
    if len(re.findall(r"\b[1-5]\s*bhk\b", text, re.IGNORECASE)) > 1 or re.search(
        r"\b[1-5]\s*&\s*[1-5]\s*bhk\b", text, re.IGNORECASE
    ):
        return None, None, "Multiple unit types in one message. Send one update per message."
    if len(matched_fields) > 1:
        return None, None, "Compound update with multiple fee types. Send one update at a time."
    if not matched_fields:
        return None, None, None

    field_id = matched_fields[0]
    fmeta = _FIELD_REGISTRY[field_id]
    if len(re.findall(_FIELD_PATTERNS[field_id], text, re.IGNORECASE)) > 1:
        return None, None, "Multiple rate directives in one message. Send one update per message."
    if re.search(r"\b(?:ignore|bypass|override|skip)\s+(?:rera|statutory|rules?)\b", text, re.IGNORECASE):
        return None, None, "Cannot ignore or override RERA statutory rules."
    if re.search(r"\b(?:nan|infinity|inf)\b", text, re.IGNORECASE):
        return (
            None,
            None,
            f"Invalid numeric value. {fmeta['label']} must be a finite number between ₹{int(fmeta['min_val']):,} and ₹{int(fmeta['max_val']):,}.",
        )
    if len(re.findall(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?k?\b", text, re.IGNORECASE)) > 1:
        return None, None, "Multiple numbers in one message. Send a single rate update (e.g. 'BSP 8900')."

    m = re.search(
        r"[₹rs\.\s]*(-?[0-9][0-9,]*(?:\.\d+)?)\s*(k|l|lakh|lakhs|cr|crore|crores)?(?:\s*/\s*sq\s*ft|\s*per\s*sq\s*ft|\s*sqft|\s*psf|\b)",
        text,
        re.IGNORECASE,
    )
    if not m:
        return None, None, None

    raw_num = m.group(1).replace(",", "")
    suffix = (m.group(2) or "").lower()
    try:
        val = Decimal(raw_num)
    except InvalidOperation:
        return None, None, "Invalid numeric rate."
    if suffix == "k":
        val *= Decimal(1000)
    elif suffix in ("l", "lakh", "lakhs"):
        val *= Decimal(100000)
    elif suffix in ("cr", "crore", "crores"):
        val *= Decimal(10000000)

    if not val.is_finite() or val < fmeta["min_val"] or val > fmeta["max_val"]:
        if field_id == "field:bsp":
            return (
                None,
                None,
                f"Rate {format_indian_currency_commas(val)}/sq ft is outside valid bounds (₹1,000 to ₹2,00,000/sq ft).",
            )
        return (
            None,
            None,
            f"{fmeta['label']} {format_indian_currency_commas(val)} is outside valid bounds ({format_indian_currency_commas(fmeta['min_val'])} to {format_indian_currency_commas(fmeta['max_val'])}).",
        )
    if val != val.to_integral_value():
        return None, None, f"{fmeta['label']} must be a whole rupee amount (no fractional paise)."
    return field_id, val, None


_FIELD_PATTERNS: dict[str, str] = {
    "field:bsp": r"(?:\bbsp(?=\s*[-0-9₹rs])|\bbsp\b|\bbase\s*(?:sale\s*)?price\b|\brate\b|\bprice\b)",
    "field:edc_idc": r"\b(?:edc\s*/?\s*idc|edc|idc)\b",
    "field:car_parking": r"\b(?:covered\s+)?(?:car\s+)?parking\b",
    "field:club": r"\bclub(?:\s+membership)?\b",
    "field:ifms": r"\bifms(?:\s+deposit)?\b",
    "field:plc": r"\bplc(?:\s+charge)?\b",
}


def _truncate(text: str, limit: int) -> str:
    s = str(text or "")
    return s if len(s) <= limit else s[: max(0, limit - 1)] + "…"


def _build_text_message(to_e164: str, body: str) -> dict[str, Any]:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_e164,
        "type": "text",
        "text": {"preview_url": False, "body": _truncate(body, 4096)},
    }


def _build_button_message(
    to_e164: str,
    body: str,
    buttons: list[tuple[str, str]],
    header: str | None = None,
    footer: str | None = None,
) -> dict[str, Any]:
    inter: dict[str, Any] = {
        "type": "button",
        "body": {"text": _truncate(body, 1024)},
        "action": {
            "buttons": [
                {
                    "type": "reply",
                    "reply": {"id": _truncate(bid, 256), "title": _truncate(btitle, 20)},
                }
                for bid, btitle in buttons[:3]
            ]
        },
    }
    if header:
        inter["header"] = {"type": "text", "text": _truncate(header, 60)}
    if footer:
        inter["footer"] = {"text": _truncate(footer, 60)}
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_e164,
        "type": "interactive",
        "interactive": inter,
    }


def _build_list_message(
    to_e164: str,
    body: str,
    button_label: str,
    sections: list[dict[str, Any]],
    header: str | None = None,
    footer: str | None = None,
) -> dict[str, Any]:
    capped_sections: list[dict[str, Any]] = []
    remaining_rows = 10
    for sec in sections:
        if remaining_rows <= 0:
            break
        raw_rows = sec.get("rows", [])[:remaining_rows]
        if not raw_rows:
            continue
        remaining_rows -= len(raw_rows)
        clean_rows = []
        for r in raw_rows:
            row_obj: dict[str, str] = {
                "id": _truncate(r["id"], 200),
                "title": _truncate(r["title"], 24),
            }
            if r.get("description"):
                row_obj["description"] = _truncate(r["description"], 72)
            clean_rows.append(row_obj)
        sec_obj: dict[str, Any] = {"rows": clean_rows}
        if sec.get("title"):
            sec_obj["title"] = _truncate(sec["title"], 24)
        capped_sections.append(sec_obj)

    inter: dict[str, Any] = {
        "type": "list",
        "body": {"text": _truncate(body, 1024)},
        "action": {
            "button": _truncate(button_label, 20),
            "sections": capped_sections,
        },
    }
    if header:
        inter["header"] = {"type": "text", "text": _truncate(header, 60)}
    if footer:
        inter["footer"] = {"text": _truncate(footer, 60)}
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_e164,
        "type": "interactive",
        "interactive": inter,
    }


_FIELD_REGISTRY: dict[str, dict[str, Any]] = {
    "field:bsp": {
        "field_name": "active_bsp_rate_sqft",
        "label": "Base Price (BSP)",
        "basis": "INR/sq ft",
        "min_val": Decimal(1000),
        "max_val": Decimal(200000),
        "override_key": "BSP",
    },
    "field:edc_idc": {
        "field_name": "edc_idc_rate_sqft",
        "label": "EDC / IDC Rate",
        "basis": "INR/sq ft",
        "min_val": Decimal(0),
        "max_val": Decimal(50000),
        "override_key": "EDC_IDC",
    },
    "field:car_parking": {
        "field_name": "car_parking_charge",
        "label": "Covered Car Parking",
        "basis": "Fixed INR",
        "min_val": Decimal(0),
        "max_val": Decimal(5000000),
        "override_key": "PARKING",
    },
    "field:club": {
        "field_name": "club_membership_charge",
        "label": "Club Membership",
        "basis": "Fixed INR",
        "min_val": Decimal(0),
        "max_val": Decimal(5000000),
        "override_key": "CLUB",
    },
    "field:ifms": {
        "field_name": "ifms_rate_sqft",
        "label": "IFMS Deposit",
        "basis": "INR/sq ft",
        "min_val": Decimal(0),
        "max_val": Decimal(10000),
        "override_key": "IFMS",
    },
    "field:plc": {
        "field_name": "plc_charge",
        "label": "PLC Charge",
        "basis": "Fixed INR",
        "min_val": Decimal(0),
        "max_val": Decimal(10000000),
        "override_key": "PLC",
    },
}

_FIELD_BY_NAME: dict[str, dict[str, Any]] = {v["field_name"]: v for v in _FIELD_REGISTRY.values()}


def _parse_wizard_numeric(text: str, field_meta: dict[str, Any]) -> tuple[Decimal | None, str | None]:
    """Parse a single numeric value for wizard ENTER_VALUE step."""
    if re.search(r"\b(?:nan|infinity|inf)\b", text, re.IGNORECASE):
        return None, "Invalid numeric value. Enter a finite whole number."
    if len(re.findall(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?", text)) > 1:
        return None, f"Multiple numbers in one message. Enter a single numeric value for {field_meta['label']}."
    m = re.search(r"(-?[0-9][0-9,]*(?:\.\d+)?)\s*(k|l|lakh|lakhs|cr|crore|crores)?\b", text, re.IGNORECASE)
    if not m:
        return None, f"Please enter a numeric value for {field_meta['label']} (e.g. 8900)."
    raw_num = m.group(1).replace(",", "")
    suffix = (m.group(2) or "").lower()
    try:
        val = Decimal(raw_num)
    except InvalidOperation:
        return None, "Invalid numeric value."
    if suffix == "k":
        val *= Decimal(1000)
    elif suffix in ("l", "lakh", "lakhs"):
        val *= Decimal(100000)
    elif suffix in ("cr", "crore", "crores"):
        val *= Decimal(10000000)
    if not val.is_finite() or val < field_meta["min_val"] or val > field_meta["max_val"]:
        return (
            None,
            f"{field_meta['label']} {format_indian_currency_commas(val)} is outside valid bounds ({format_indian_currency_commas(field_meta['min_val'])} to {format_indian_currency_commas(field_meta['max_val'])}).",
        )
    if val != val.to_integral_value():
        return None, f"{field_meta['label']} must be a whole rupee amount (no fractional paise)."
    return val, None


def _get_current_field_value(conn: sqlite3.Connection, project_id: str, unit_type: str, field_name: str) -> Decimal:
    if field_name == "active_bsp_rate_sqft":
        if unit_type != "ALL":
            row = conn.execute(
                "SELECT bsp_rate_sqft FROM typologies WHERE project_id = ? AND unit_id = ?", (project_id, unit_type)
            ).fetchone()
            if row and row["bsp_rate_sqft"] is not None:
                return Decimal(str(row["bsp_rate_sqft"]))
        prow = conn.execute("SELECT active_bsp_rate_sqft FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        return (
            Decimal(str(prow["active_bsp_rate_sqft"]))
            if prow and prow["active_bsp_rate_sqft"] is not None
            else Decimal(0)
        )

    if unit_type != "ALL":
        row = conn.execute(
            "SELECT * FROM typologies WHERE project_id = ? AND unit_id = ?", (project_id, unit_type)
        ).fetchone()
    else:
        row = conn.execute("SELECT * FROM typologies WHERE project_id = ? LIMIT 1", (project_id,)).fetchone()
    if not row:
        return Decimal(0)
    super_area = Decimal(str(row["super_area_sqft"] or 1))
    if field_name == "edc_idc_rate_sqft":
        return (Decimal(str(row["edc_idc_total"] or 0)) / super_area).quantize(Decimal(1))
    if field_name == "ifms_rate_sqft":
        return (Decimal(str(row["ifms_total"] or 0)) / super_area).quantize(Decimal(1))
    if field_name == "car_parking_charge":
        return Decimal(str(row["car_parking_total"] or 0))
    if field_name == "club_membership_charge":
        return Decimal(str(row["club_total"] or 0))
    if field_name == "plc_charge":
        return Decimal(str(row["plc_total"] or 0))
    return Decimal(0)


def _apply_unit_field_update(
    conn: sqlite3.Connection,
    project_id: str,
    unit_id: str,
    field_name: str,
    new_val: Decimal,
) -> None:
    """Recalculates and updates a single typology row deterministically."""
    row = conn.execute(
        "SELECT * FROM typologies WHERE project_id = ? AND unit_id = ?", (project_id, unit_id)
    ).fetchone()
    if not row:
        return
    super_area = Decimal(str(row["super_area_sqft"] or 1))
    carpet_area = Decimal(str(row["carpet_area_sqft"] or 1))
    bsp_rate = new_val if field_name == "active_bsp_rate_sqft" else Decimal(str(row["bsp_rate_sqft"] or 0))
    edc_rate = new_val if field_name == "edc_idc_rate_sqft" else Decimal(str(row["edc_idc_total"] or 0)) / super_area
    parking = new_val if field_name == "car_parking_charge" else Decimal(str(row["car_parking_total"] or 0))
    club = new_val if field_name == "club_membership_charge" else Decimal(str(row["club_total"] or 0))
    ifms_rate = new_val if field_name == "ifms_rate_sqft" else Decimal(str(row["ifms_total"] or 0)) / super_area
    plc = new_val if field_name == "plc_charge" else Decimal(str(row["plc_total"] or 0))

    calc = calculate_unit_pricing(
        super_area_sqft=super_area,
        carpet_area_sqft=carpet_area,
        bsp_rate_sqft=bsp_rate,
        edc_idc_rate_sqft=edc_rate,
        car_parking_charge=parking,
        club_membership_charge=club,
        ifms_rate_sqft=ifms_rate,
        plc_charge=plc,
        gst_rate_pct=Decimal(str(row["gst_rate_pct"] or 5.0)),
        stamp_duty_pct=Decimal(str(row["stamp_duty_pct"] or 7.0)),
    )
    fmt_inr = format_indian_currency_commas(calc["total_all_inclusive"])
    fmt_cr = f"₹{(calc['total_all_inclusive'] / Decimal('10000000')):.2f} Cr"
    speech = format_indian_currency_phonetic(calc["total_all_inclusive"])
    conn.execute(
        """
        UPDATE typologies SET
            bsp_rate_sqft = ?, bsp_total = ?, edc_idc_total = ?, car_parking_total = ?,
            club_total = ?, ifms_total = ?, plc_total = ?, mandatory_additions_total = ?,
            subtotal_before_tax = ?, gst_amount = ?, stamp_duty_amount = ?, total_taxes = ?,
            total_all_inclusive = ?, formatted_inr = ?, formatted_crores = ?, phonetic_speech_text = ?
        WHERE project_id = ? AND unit_id = ?
        """,
        (
            int(bsp_rate),
            int(calc["bsp_total"]),
            int(calc["edc_idc_total"] or 0),
            int(calc["car_parking_total"] or 0),
            int(calc["club_total"] or 0),
            int(calc["ifms_total"] or 0),
            int(calc["plc_total"] or 0),
            int(calc["mandatory_additions_total"]),
            int(calc["subtotal_before_tax"]),
            int(calc["gst_amount"]),
            int(calc["stamp_duty_amount"]),
            int(calc["total_taxes"]),
            int(calc["total_all_inclusive"]),
            fmt_inr,
            fmt_cr,
            speech,
            project_id,
            unit_id,
        ),
    )


def _get_project_name(conn: sqlite3.Connection, project_id: str) -> str:
    row = conn.execute("SELECT project_name FROM projects WHERE project_id = ?", (project_id,)).fetchone()
    return str(row["project_name"]) if row and row["project_name"] else project_id


def _get_unit_label(conn: sqlite3.Connection, project_id: str, unit_type: str | None) -> str:
    if not unit_type or unit_type == "ALL":
        return "All units"
    row = conn.execute(
        "SELECT name FROM typologies WHERE project_id = ? AND unit_id = ?", (project_id, unit_type)
    ).fetchone()
    return str(row["name"]) if row and row["name"] else unit_type


def _resolve_project_from_text(store: TruthStore, text: str) -> dict[str, Any] | None:
    """Matches a project ID, name, or location city from free text."""
    q = re.sub(r"^(?:switch(?:\s+to)?|project|select)\s+", "", text, flags=re.IGNORECASE).strip().lower()
    if len(q) < 3:
        return None
    if re.search(r"\b(?:bsp|edc|idc|parking|club|ifms|plc|confirm|cancel|status|help|menu|hi|hello|yes)\b", q):
        return None
    matches: list[dict[str, Any]] = []
    for proj in store.get_projects():
        pid = str(proj.get("project_id") or "").lower()
        pname = str(proj.get("project_name") or "").lower()
        loc = str(proj.get("location") or "").lower()
        if q == pid or q in pname or q in loc:
            matches.append(proj)
    return matches[0] if len(matches) == 1 else None


def _build_main_menu_outbound(to_e164: str, project_id: str, project_name: str | None = None) -> dict[str, Any]:
    display_name = project_name or project_id
    return _build_list_message(
        to_e164=to_e164,
        header="Huvo Fact Engine",
        body=f"Active project: {display_name}\nChoose an action or type a command (e.g. 'BSP 8900').",
        button_label="Open Menu",
        sections=[
            {
                "title": "Builder Actions",
                "rows": [
                    {
                        "id": "menu:update_rate",
                        "title": "Update Rate / Fee",
                        "description": "Stage a BSP or commercial fee update",
                    },
                    {
                        "id": "menu:check_price",
                        "title": "Check Unit Price",
                        "description": "View verified all-inclusive pricing",
                    },
                    {
                        "id": "menu:pending",
                        "title": "Pending Updates",
                        "description": "Review or confirm staged changes",
                    },
                    {"id": "menu:history", "title": "Price History", "description": "Recent committed rate changes"},
                    {"id": "menu:switch_project", "title": "Switch Project", "description": "Change active project"},
                    {"id": "menu:help", "title": "Help & Commands", "description": "Quick command reference"},
                ],
            }
        ],
    )


def _build_project_menu_outbound(to_e164: str, store: TruthStore, active_project_id: str) -> dict[str, Any]:
    projects = store.get_projects()
    rows = [
        {
            "id": f"project:{p['project_id']}",
            "title": str(p.get("project_name") or p["project_id"]),
            "description": f"{p.get('location', '')} · BSP ₹{int(p.get('active_bsp_rate_sqft') or 0):,}/sq ft",
        }
        for p in projects[:10]
    ]
    active_name = next((p["project_name"] for p in projects if p["project_id"] == active_project_id), active_project_id)
    return _build_list_message(
        to_e164=to_e164,
        header="Switch Project",
        body=f"Current project: {active_name}\nSelect a project to switch:",
        button_label="Choose Project",
        sections=[{"title": "Projects", "rows": rows}],
    )


def _build_field_menu_outbound(to_e164: str, project_id: str, project_name: str | None = None) -> dict[str, Any]:
    display_name = project_name or project_id
    return _build_list_message(
        to_e164=to_e164,
        header="Select Rate / Fee",
        body=f"{display_name}: Which commercial field would you like to update?",
        button_label="Choose Field",
        sections=[
            {
                "title": "Commercial Fields",
                "rows": [
                    {"id": "field:bsp", "title": "Base Price (BSP)", "description": "INR per sq ft super area"},
                    {"id": "field:edc_idc", "title": "EDC / IDC Rate", "description": "INR per sq ft super area"},
                    {"id": "field:car_parking", "title": "Covered Car Parking", "description": "Fixed INR charge"},
                    {"id": "field:club", "title": "Club Membership", "description": "Fixed INR charge"},
                    {"id": "field:ifms", "title": "IFMS Deposit", "description": "INR per sq ft (GST exempt)"},
                    {"id": "field:plc", "title": "PLC Charge", "description": "Fixed INR preferential charge"},
                ],
            },
            {
                "title": "Statutory (RERA)",
                "rows": [
                    {"id": "field:open_parking", "title": "Open Parking", "description": "RERA-locked statutory field"},
                ],
            },
        ],
    )


def _build_target_menu_outbound(
    to_e164: str,
    store: TruthStore,
    project_id: str,
    purpose: str = "update",
    project_name: str | None = None,
) -> dict[str, Any]:
    all_projects = store.get_projects()
    ordered = sorted(all_projects, key=lambda p: 0 if p["project_id"] == project_id else 1)
    if not ordered:
        single = store.get_project(project_id)
        if single:
            ordered = [single]

    sections: list[dict[str, Any]] = []
    for ps in ordered:
        pid = ps["project_id"]
        proj = store.get_project(pid)
        if not proj:
            continue
        display_name = (project_name if pid == project_id and project_name else None) or proj.get("project_name") or pid
        units = proj.get("units", [])
        rows: list[dict[str, str]] = []
        if purpose == "update":
            rows.append(
                {
                    "id": f"target:{pid}:ALL",
                    "title": "All Units (Project)",
                    "description": f"Apply to all units in {display_name}",
                }
            )
        else:
            rows.append(
                {
                    "id": f"target:{pid}:ALL",
                    "title": "Project Summary",
                    "description": f"Overview of all units in {display_name}",
                }
            )
        for u in units:
            uid = u["unit_id"]
            price_str = (u.get("pricing") or {}).get("formatted_inr") or ""
            desc = f"{u.get('tower', '')} · {int(u.get('super_area_sqft', 0))} sq ft"
            if price_str:
                desc = f"{desc} · {price_str}"
            rows.append(
                {
                    "id": f"target:{pid}:{uid}",
                    "title": f"{u.get('name', uid)}",
                    "description": desc,
                }
            )
        sections.append({"title": display_name, "rows": rows})

    body = (
        "Select a property and target unit(s):"
        if purpose == "update"
        else "Select a property or unit to check verified pricing:"
    )
    return _build_list_message(
        to_e164=to_e164,
        header="Select Target",
        body=body,
        button_label="Choose Target",
        sections=sections,
    )


def _compute_dry_run_preview(store: TruthStore, project_id: str, new_bsp: Decimal) -> str:
    proj = store.get_project(project_id)
    if not proj or not proj.get("units"):
        return f"New BSP: ₹{int(new_bsp):,}/sq ft"
    u = next((x for x in proj["units"] if "3bhk" in x.get("name", "").lower()), proj["units"][0])
    p = u.get("pricing", {})
    super_area = Decimal(str(u["super_area_sqft"])) or Decimal(1)
    edc_rate = Decimal(str(p.get("edc_idc_total", 0))) / super_area
    ifms_rate = Decimal(str(p.get("ifms_total", 0))) / super_area
    calc = calculate_unit_pricing(
        super_area_sqft=super_area,
        carpet_area_sqft=Decimal(str(u["carpet_area_sqft"])),
        bsp_rate_sqft=new_bsp,
        edc_idc_rate_sqft=edc_rate,
        car_parking_charge=Decimal(str(p.get("car_parking_total", 0))),
        club_membership_charge=Decimal(str(p.get("club_total", 0))),
        ifms_rate_sqft=ifms_rate,
        gst_rate_pct=Decimal(str(p.get("gst_rate_pct", 5.0))),
        stamp_duty_pct=Decimal(str(p.get("stamp_duty_pct", 7.0))),
    )
    total_fmt = format_indian_currency_commas(calc["total_all_inclusive"])
    return f"{u['name']} total: {total_fmt}"


def _process_single_message(
    store: TruthStore,
    provider: str,
    message_id: str,
    raw_sender: str,
    raw_text: str,
    msg_type: str = "text",
    correlation_id: str | None = None,
    interactive_id: str | None = None,
) -> tuple[int, str, str, list[dict[str, Any]]]:
    """Executes idempotency claim + state machine inside BEGIN IMMEDIATE ... COMMIT/ROLLBACK."""
    corr_id = correlation_id or message_id[:12]
    ensure_webhook_schema(store.db_path)
    sender_e164 = normalize_phone_e164(raw_sender) or (raw_sender or "unknown")
    now = time.time()

    conn = _get_db_conn(store.db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        # 1. Atomic idempotency claim
        cur = conn.execute(
            """
            INSERT INTO whatsapp_webhook_events (
                provider, message_id, sender_e164, project_id, raw_text, outcome, http_status, reply_preview, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, message_id) DO NOTHING
            """,
            (provider, message_id, sender_e164, None, raw_text, "PROCESSING", 200, "", now),
        )
        if cur.rowcount == 0:
            row = conn.execute(
                "SELECT http_status, outcome, reply_preview FROM whatsapp_webhook_events WHERE provider = ? AND message_id = ?",
                (provider, message_id),
            ).fetchone()
            conn.execute("COMMIT")
            dup_reply = row["reply_preview"] or "Duplicate message."
            return int(row["http_status"]), "DUPLICATE", dup_reply, [_build_text_message(sender_e164, dup_reply)]

        def finish(
            http_code: int,
            outcome: str,
            reply: str,
            project_id: str | None = None,
            outbound_messages: list[dict[str, Any]] | None = None,
        ) -> tuple[int, str, str, list[dict[str, Any]]]:
            conn.execute(
                """
                UPDATE whatsapp_webhook_events
                SET project_id = ?, outcome = ?, http_status = ?, reply_preview = ?
                WHERE provider = ? AND message_id = ?
                """,
                (project_id, outcome, http_code, reply, provider, message_id),
            )
            conn.execute("COMMIT")
            log_webhook_event(
                "pin_transition",
                corr_id,
                message_id=message_id,
                provider=provider,
                outcome=outcome,
                project_id=project_id,
            )
            out_msgs = outbound_messages if outbound_messages is not None else [_build_text_message(sender_e164, reply)]
            return http_code, outcome, reply, out_msgs

        # 2. Supported message types guard (text or interactive)
        if msg_type not in ("text", "interactive"):
            return finish(
                200,
                "UNSUPPORTED_MEDIA",
                "Text-only in v1 (or interactive replies). Please send a plain text price update.",
            )

        # 3. Sender authorization check
        sender_row = conn.execute(
            "SELECT * FROM authorized_senders WHERE phone_e164 = ? AND is_active = 1",
            (sender_e164,),
        ).fetchone()
        if not sender_row:
            return finish(200, "UNAUTHORIZED_SENDER", "Unauthorized sender. Contact admin to whitelist this number.")

        # 4. Lazily expire stale pending rows & wizard state for this sender
        conn.execute(
            "UPDATE whatsapp_pending_actions SET status = 'EXPIRED', resolved_at = ? WHERE sender_e164 = ? AND status = 'PENDING' AND expires_at <= ?",
            (now, sender_e164, now),
        )
        conn.execute(
            "DELETE FROM whatsapp_wizard_state WHERE sender_e164 = ? AND expires_at <= ?",
            (sender_e164, now),
        )

        wiz_row = conn.execute(
            "SELECT * FROM whatsapp_wizard_state WHERE sender_e164 = ?",
            (sender_e164,),
        ).fetchone()
        project_id = (wiz_row["project_id"] if wiz_row and wiz_row["project_id"] else None) or sender_row[
            "default_project"
        ]
        if not project_id:
            return finish(200, "AWAITING_PROJECT", "No default project mapped. Reply with project ID first.")

        def _set_wizard(
            step: str,
            proj_id: str,
            field_name: str | None = None,
            target_unit: str | None = None,
            draft_value: str | None = None,
        ) -> None:
            conn.execute(
                """
                INSERT INTO whatsapp_wizard_state (
                    sender_e164, step, project_id, field_name, target_unit, draft_value, updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sender_e164) DO UPDATE SET
                    step = excluded.step,
                    project_id = excluded.project_id,
                    field_name = excluded.field_name,
                    target_unit = excluded.target_unit,
                    draft_value = excluded.draft_value,
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at
                """,
                (sender_e164, step, proj_id, field_name, target_unit, draft_value, now, now + 1800),
            )

        def _clear_wizard() -> None:
            conn.execute("DELETE FROM whatsapp_wizard_state WHERE sender_e164 = ?", (sender_e164,))

        norm_text = normalize_inbound_text(raw_text)
        upper_text = norm_text.upper()
        inter_id = (interactive_id or "").strip()
        proj_name = _get_project_name(conn, project_id)

        # 5. Interactive & Command Routing: HI/MENU, HELP, STATUS, CANCEL, CONFIRM
        if upper_text in {"HI", "HELLO", "MENU", "START"} or inter_id in ("action:menu", "action:back"):
            _clear_wizard()
            menu_reply = (
                f"Huvo Fact Engine ({proj_name}).\n"
                "Send 'BSP 8900' to stage a rate, 'MENU' for options, or 'HELP' for commands."
            )
            return finish(
                200,
                "HELP",
                menu_reply,
                project_id,
                [_build_main_menu_outbound(sender_e164, project_id, proj_name)],
            )

        if inter_id == "menu:switch_project":
            _set_wizard("SWITCH_PROJECT", project_id)
            return finish(
                200,
                "WIZARD_STEP",
                f"Current project: {proj_name}. Select a project to switch:",
                project_id,
                [_build_project_menu_outbound(sender_e164, store, project_id)],
            )

        if inter_id.startswith("project:"):
            new_proj = inter_id.split(":", 1)[1].strip()
            p_exists = conn.execute(
                "SELECT project_id, project_name FROM projects WHERE project_id = ?", (new_proj,)
            ).fetchone()
            if p_exists:
                project_id = p_exists["project_id"]
                proj_name = p_exists["project_name"] or project_id
                conn.execute(
                    "UPDATE authorized_senders SET default_project = ? WHERE phone_e164 = ?", (project_id, sender_e164)
                )
                _clear_wizard()
                return finish(
                    200,
                    "HELP",
                    f"Switched active project to {proj_name}.",
                    project_id,
                    [_build_main_menu_outbound(sender_e164, project_id, proj_name)],
                )
            return finish(200, "PROJECT_NOT_FOUND", f"Project {new_proj} not found.", project_id)

        if not inter_id and not (wiz_row and wiz_row["step"] == "ENTER_VALUE"):
            matched_proj = _resolve_project_from_text(store, norm_text)
            if matched_proj:
                project_id = matched_proj["project_id"]
                proj_name = matched_proj["project_name"] or project_id
                conn.execute(
                    "UPDATE authorized_senders SET default_project = ? WHERE phone_e164 = ?", (project_id, sender_e164)
                )
                _clear_wizard()
                return finish(
                    200,
                    "HELP",
                    f"Switched active project to {proj_name}.",
                    project_id,
                    [_build_main_menu_outbound(sender_e164, project_id, proj_name)],
                )

        if inter_id == "menu:update_rate":
            _set_wizard("CHOOSE_FIELD", project_id)
            return finish(
                200,
                "WIZARD_STEP",
                f"Select a field to update for {proj_name}.",
                project_id,
                [_build_field_menu_outbound(sender_e164, project_id, proj_name)],
            )

        if inter_id == "menu:check_price":
            _set_wizard("CHECK_PRICE_TARGET", project_id)
            return finish(
                200,
                "WIZARD_STEP",
                f"Select a unit in {proj_name} to check verified pricing.",
                project_id,
                [
                    _build_target_menu_outbound(
                        sender_e164, store, project_id, purpose="check_price", project_name=proj_name
                    )
                ],
            )

        if inter_id == "menu:pending":
            pend_rows = conn.execute(
                "SELECT * FROM whatsapp_pending_actions WHERE sender_e164 = ? AND project_id = ? AND status = 'PENDING' ORDER BY created_at DESC",
                (sender_e164, project_id),
            ).fetchall()
            if not pend_rows:
                return finish(
                    200,
                    "NO_PENDING",
                    "No pending updates.",
                    project_id,
                    [
                        _build_button_message(
                            sender_e164,
                            "No pending updates.",
                            [("action:menu", "Back to Menu")],
                            header="Pending Updates",
                        )
                    ],
                )
            p0 = pend_rows[0]
            fmeta = _FIELD_BY_NAME.get(p0["field_name"], {"label": p0["field_name"], "basis": ""})
            p0_proj_name = _get_project_name(conn, p0["project_id"])
            p0_unit_label = _get_unit_label(conn, p0["project_id"], p0["unit_type"])
            unit_sfx = "/sq ft" if fmeta.get("basis") == "INR/sq ft" else ""
            body = (
                f"Pending: {p0_proj_name} ({p0_unit_label})\n"
                f"{fmeta['label']}: ₹{int(Decimal(p0['old_value_dec'])):,} -> ₹{int(Decimal(p0['new_value_dec'])):,}{unit_sfx}"
            )
            return finish(
                200,
                "PENDING_LIST",
                body,
                project_id,
                [
                    _build_button_message(
                        sender_e164,
                        body,
                        [("action:confirm", "Confirm"), ("action:cancel", "Cancel"), ("action:menu", "Menu")],
                        header="Pending Update",
                    )
                ],
            )

        if inter_id == "menu:history":
            hist_rows = conn.execute(
                "SELECT unit_type, field_name, old_value_dec, new_value_dec, project_version FROM price_history WHERE project_id = ? ORDER BY created_at DESC LIMIT 5",
                (project_id,),
            ).fetchall()
            if not hist_rows:
                hist_body = f"No committed price changes yet for {proj_name}."
            else:
                lines = [f"Recent updates ({proj_name}):"]
                for h in hist_rows:
                    fmeta = _FIELD_BY_NAME.get(h["field_name"], {"label": h["field_name"]})
                    unit_lbl = _get_unit_label(conn, project_id, h["unit_type"])
                    old_fmt = format_indian_currency_commas(Decimal(str(h["old_value_dec"])))
                    new_fmt = format_indian_currency_commas(Decimal(str(h["new_value_dec"])))
                    lines.append(f"• v{h['project_version']} {fmeta['label']} ({unit_lbl}): {old_fmt} -> {new_fmt}")
                hist_body = "\n".join(lines)
            return finish(
                200,
                "HISTORY",
                hist_body,
                project_id,
                [
                    _build_button_message(
                        sender_e164, hist_body, [("action:menu", "Back to Menu")], header="Price History"
                    )
                ],
            )

        if inter_id == "menu:help" or upper_text == "HELP":
            help_body = (
                "Send a command like 'BSP 8900', 'EDC 350', or 'parking 4.5L' to stage a change.\n"
                "Reply with the 4-digit PIN (or tap Confirm) to apply it.\n"
                "Send 'MENU' to switch projects, check prices, or view history."
            )
            return finish(
                200,
                "HELP",
                help_body,
                project_id,
                [
                    _build_button_message(
                        sender_e164, help_body, [("action:menu", "Back to Menu")], header="Help & Commands"
                    )
                ],
            )

        if inter_id == "field:open_parking":
            _clear_wizard()
            log_webhook_event(
                "rera_decision",
                corr_id,
                message_id=message_id,
                project_id=project_id,
                blocked=True,
                reason="statutory_override_interactive",
            )
            rera_msg = "Blocked by RERA: Open parking is a statutory common-area rule and cannot be sold or altered via WhatsApp."
            return finish(
                200,
                "STATUTORY_BLOCKED",
                rera_msg,
                project_id,
                [
                    _build_button_message(
                        sender_e164, rera_msg, [("action:menu", "Back to Menu")], header="RERA Statutory Block"
                    )
                ],
            )

        if inter_id in _FIELD_REGISTRY:
            fmeta = _FIELD_REGISTRY[inter_id]
            _set_wizard("CHOOSE_TARGET", project_id, field_name=fmeta["field_name"])
            return finish(
                200,
                "WIZARD_STEP",
                f"Selected {fmeta['label']}. Choose target unit(s) in {proj_name}.",
                project_id,
                [_build_target_menu_outbound(sender_e164, store, project_id, purpose="update", project_name=proj_name)],
            )

        if inter_id.startswith("target:"):
            raw_target = inter_id.split(":", 1)[1].strip()
            if ":" in raw_target:
                target_proj_id, target_unit = raw_target.split(":", 1)
                target_proj_id = target_proj_id.strip()
                target_unit = target_unit.strip()
                p_exists = conn.execute(
                    "SELECT project_id, project_name FROM projects WHERE project_id = ?", (target_proj_id,)
                ).fetchone()
                if not p_exists:
                    return finish(200, "PROJECT_NOT_FOUND", f"Project {target_proj_id} not found.", project_id)
                if target_proj_id != project_id:
                    project_id = p_exists["project_id"]
                    proj_name = p_exists["project_name"] or project_id
                    conn.execute(
                        "UPDATE authorized_senders SET default_project = ? WHERE phone_e164 = ?",
                        (project_id, sender_e164),
                    )
            else:
                target_unit = raw_target
            if wiz_row and wiz_row["step"] == "CHECK_PRICE_TARGET":
                _clear_wizard()
                proj = store.get_project(project_id)
                if not proj:
                    return finish(200, "PROJECT_NOT_FOUND", f"Project {project_id} not found.", project_id)
                rera_id = proj.get("rera_registration_number") or "N/A"
                possession = proj.get("sanctioned_completion_date") or "N/A"
                if target_unit == "ALL":
                    lines = [
                        f"{proj['project_name']}",
                        f"RERA: {rera_id} | Possession: {possession}",
                        f"BSP: ₹{int(proj['active_bsp_rate_sqft'] or 0):,}/sq ft",
                    ]
                    for u in proj.get("units", []):
                        p = u.get("pricing", {})
                        lines.append(
                            f"• {u['name']} ({u.get('tower', '')} · Carpet {int(u.get('carpet_area_sqft', 0)):,} / Super {int(u.get('super_area_sqft', 0)):,} sq ft)\n"
                            f"  EDC: {format_indian_currency_commas(p.get('edc_idc_total', 0))} | Parking: {format_indian_currency_commas(p.get('car_parking_total', 0))} | Club: {format_indian_currency_commas(p.get('club_total', 0))}\n"
                            f"  IFMS: {format_indian_currency_commas(p.get('ifms_total', 0))} | PLC: {format_indian_currency_commas(p.get('plc_total', 0))} | Total: {p.get('formatted_inr', 'N/A')}"
                        )
                    summary = "\n".join(lines)
                else:
                    up = store.get_unit_pricing(project_id, target_unit)
                    if not up:
                        return finish(
                            200,
                            "UNIT_NOT_FOUND",
                            f"Unit {target_unit} not found in {proj['project_name']}.",
                            project_id,
                        )
                    p = up["pricing"]
                    summary = (
                        f"{proj['project_name']}\n"
                        f"RERA: {rera_id} | Possession: {possession}\n"
                        f"{up['name']} ({up['tower']} · {up.get('status', 'AVAILABLE')})\n"
                        f"Carpet: {int(up['carpet_area_sqft']):,} sq ft | Super: {int(up['super_area_sqft']):,} sq ft\n"
                        f"BSP: ₹{int(p['bsp_rate_sqft']):,}/sq ft | EDC/IDC: {format_indian_currency_commas(p['edc_idc_total'])}\n"
                        f"Parking: {format_indian_currency_commas(p['car_parking_total'])} | Club: {format_indian_currency_commas(p['club_total'])}\n"
                        f"IFMS: {format_indian_currency_commas(p['ifms_total'])} | PLC: {format_indian_currency_commas(p['plc_total'])}\n"
                        f"All-Inclusive: {p['formatted_inr']}"
                    )
                return finish(
                    200,
                    "STATUS",
                    summary,
                    project_id,
                    [
                        _build_button_message(
                            sender_e164, summary, [("action:menu", "Back to Menu")], header="Verified Pricing"
                        )
                    ],
                )

            field_name = (
                wiz_row["field_name"] if wiz_row and wiz_row["field_name"] else None
            ) or "active_bsp_rate_sqft"
            fmeta = _FIELD_BY_NAME.get(field_name, _FIELD_REGISTRY["field:bsp"])
            cur_val = _get_current_field_value(conn, project_id, target_unit, field_name)
            unit_lbl = _get_unit_label(conn, project_id, target_unit)
            _set_wizard("ENTER_VALUE", project_id, field_name=field_name, target_unit=target_unit)
            prompt_msg = (
                f"Enter new {fmeta['label']} ({fmeta['basis']}) for {unit_lbl} in {proj_name}.\n"
                f"Current value: ₹{int(cur_val):,}"
            )
            return finish(
                200,
                "WIZARD_STEP",
                prompt_msg,
                project_id,
                [
                    _build_button_message(
                        sender_e164, prompt_msg, [("action:menu", "Back to Menu")], header=fmeta["label"]
                    )
                ],
            )

        if inter_id == "action:confirm":
            pending_rows = conn.execute(
                "SELECT * FROM whatsapp_pending_actions WHERE sender_e164 = ? AND project_id = ? AND status = 'PENDING' ORDER BY created_at DESC",
                (sender_e164, project_id),
            ).fetchall()
            if not pending_rows:
                return finish(
                    200,
                    "NO_PENDING",
                    "No active pending update found (it may have expired).",
                    project_id,
                    [
                        _build_button_message(
                            sender_e164, "No active pending update found.", [("action:menu", "Back to Menu")]
                        )
                    ],
                )
            _set_wizard("AWAITING_PIN", project_id)
            pin_prompt = "Enter the 4-digit PIN shown above to apply this update."
            return finish(
                200,
                "AWAITING_PIN",
                pin_prompt,
                project_id,
                [
                    _build_button_message(
                        sender_e164,
                        pin_prompt,
                        [("action:cancel", "Cancel"), ("action:menu", "Menu")],
                        header="PIN Verification",
                    )
                ],
            )

        if upper_text == "STATUS":
            proj_row = conn.execute(
                "SELECT active_bsp_rate_sqft, version FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            pend_cnt = conn.execute(
                "SELECT COUNT(*) AS cnt FROM whatsapp_pending_actions WHERE sender_e164 = ? AND project_id = ? AND status = 'PENDING'",
                (sender_e164, project_id),
            ).fetchone()["cnt"]
            bsp_now = proj_row["active_bsp_rate_sqft"] if proj_row else 0
            status_msg = f"{proj_name}: Active BSP ₹{bsp_now:,}/sq ft (v{proj_row['version'] if proj_row else 1}). Pending confirmations: {pend_cnt}."
            return finish(
                200,
                "STATUS",
                status_msg,
                project_id,
                [
                    _build_button_message(
                        sender_e164, status_msg, [("action:menu", "Back to Menu")], header="Project Status"
                    )
                ],
            )

        if inter_id == "action:cancel" or re.fullmatch(r"CANCEL(?:\s+\d{4})?", upper_text):
            _clear_wizard()
            parts = norm_text.split()
            if len(parts) > 1 and parts[0].upper() == "CANCEL":
                c_res = conn.execute(
                    "UPDATE whatsapp_pending_actions SET status = 'CANCELLED', resolved_at = ? WHERE sender_e164 = ? AND project_id = ? AND confirm_code = ? AND status = 'PENDING'",
                    (now, sender_e164, project_id, parts[1]),
                )
            else:
                c_res = conn.execute(
                    "UPDATE whatsapp_pending_actions SET status = 'CANCELLED', resolved_at = ? WHERE sender_e164 = ? AND project_id = ? AND status = 'PENDING'",
                    (now, sender_e164, project_id),
                )
            if c_res.rowcount > 0:
                return finish(
                    200,
                    "CANCELLED",
                    "Pending update cancelled.",
                    project_id,
                    [
                        _build_button_message(
                            sender_e164, "Pending update cancelled.", [("action:menu", "Back to Menu")]
                        )
                    ],
                )
            return finish(
                200,
                "NO_PENDING",
                "No pending update to cancel.",
                project_id,
                [_build_button_message(sender_e164, "No pending update to cancel.", [("action:menu", "Back to Menu")])],
            )

        # CONFIRM <code>, bare CONFIRM / YES, or 4-digit PIN when wizard is AWAITING_PIN or sender has active PENDING row(s)
        m_conf = re.fullmatch(r"(?:CONFIRM\s+(\d{4})|CONFIRM|YES)", upper_text)
        has_pending_actions = False
        if not (wiz_row and wiz_row["step"] == "ENTER_VALUE"):
            has_pending_actions = bool(
                conn.execute(
                    "SELECT 1 FROM whatsapp_pending_actions WHERE sender_e164 = ? AND project_id = ? AND status = 'PENDING' LIMIT 1",
                    (sender_e164, project_id),
                ).fetchone()
            )
        m_pin_only = (
            re.fullmatch(r"(\d{4})", norm_text)
            if ((wiz_row and wiz_row["step"] == "AWAITING_PIN") or has_pending_actions)
            else None
        )
        if m_conf or m_pin_only:
            code_arg = m_pin_only.group(1) if m_pin_only else m_conf.group(1)  # type: ignore[union-attr]
            pending_rows = conn.execute(
                "SELECT * FROM whatsapp_pending_actions WHERE sender_e164 = ? AND project_id = ? AND status = 'PENDING' ORDER BY created_at DESC",
                (sender_e164, project_id),
            ).fetchall()
            if not pending_rows:
                _clear_wizard()
                return finish(200, "NO_PENDING", "No active pending update found (it may have expired).", project_id)

            target_row = None
            if code_arg:
                target_row = next(
                    (r for r in pending_rows if hmac.compare_digest(str(r["confirm_code"]), str(code_arg))),
                    None,
                )
                if not target_row:
                    # Increment attempts on ALL active pending rows for this sender to prevent brute-force against older rows
                    latest_attempts = int(pending_rows[0]["attempts"]) + 1
                    any_locked = False
                    for prow in pending_rows:
                        p_attempts = int(prow["attempts"]) + 1
                        if p_attempts >= 3:
                            any_locked = True
                            conn.execute(
                                "UPDATE whatsapp_pending_actions SET attempts = ?, status = 'LOCKED', resolved_at = ? WHERE action_id = ?",
                                (p_attempts, now, prow["action_id"]),
                            )
                        else:
                            conn.execute(
                                "UPDATE whatsapp_pending_actions SET attempts = ? WHERE action_id = ?",
                                (p_attempts, prow["action_id"]),
                            )
                    if any_locked:
                        _clear_wizard()
                        return finish(
                            200,
                            "LOCKED",
                            "Too many wrong confirmation codes (3/3). Action locked—stage a new update.",
                            project_id,
                            [
                                _build_button_message(
                                    sender_e164,
                                    "Too many wrong PINs (3/3). Action locked—stage a new update.",
                                    [("action:menu", "Back to Menu")],
                                )
                            ],
                        )
                    return finish(200, "INVALID_CODE", f"Invalid code. Attempt {latest_attempts}/3.", project_id)
            else:
                if len(pending_rows) > 1:
                    return finish(
                        200,
                        "AMBIGUOUS_CONFIRM",
                        "Multiple pending updates exist. Reply with CONFIRM <code>.",
                        project_id,
                    )
                only_row = pending_rows[0]
                staging_mid = only_row["staging_message_id"] if "staging_message_id" in list(only_row.keys()) else None
                if staging_mid:
                    staging_ev = conn.execute(
                        "SELECT provider, delivery_status FROM whatsapp_webhook_events WHERE provider = 'hmac_sha256' AND message_id = ?",
                        (staging_mid,),
                    ).fetchone()
                    if staging_ev and staging_ev["delivery_status"] not in ("delivered", "read"):
                        return finish(
                            200,
                            "DELIVERY_UNCONFIRMED_CODE_REQUIRED",
                            "Outbound preview delivery is not confirmed yet. Reply with explicit CONFIRM <code>.",
                            project_id,
                        )
                if int(only_row["is_fat_finger"]) == 1:
                    return finish(
                        200,
                        "FAT_FINGER_CODE_REQUIRED",
                        "Large (>20%) change requires explicit CONFIRM <code>.",
                        project_id,
                    )
                target_row = only_row

            # Apply optimistic lock update inside the same BEGIN IMMEDIATE transaction
            target_proj = target_row["project_id"]
            target_unit = target_row["unit_type"] or "ALL"
            target_field = target_row["field_name"] or "active_bsp_rate_sqft"
            new_val_dec = Decimal(target_row["new_value_dec"])
            new_val_int = int(new_val_dec)

            if target_field == "active_bsp_rate_sqft" and target_unit == "ALL":
                upd = conn.execute(
                    "UPDATE projects SET active_bsp_rate_sqft = ?, updated_at = ?, version = version + 1 WHERE project_id = ? AND version = ?",
                    (new_val_int, now, target_proj, target_row["expected_version"]),
                )
            else:
                upd = conn.execute(
                    "UPDATE projects SET updated_at = ?, version = version + 1 WHERE project_id = ? AND version = ?",
                    (now, target_proj, target_row["expected_version"]),
                )
            if upd.rowcount == 0:
                conn.execute(
                    "UPDATE whatsapp_pending_actions SET status = 'CONFLICT_STALE', resolved_at = ? WHERE action_id = ?",
                    (now, target_row["action_id"]),
                )
                _clear_wizard()
                return finish(
                    200,
                    "CONFLICT_STALE",
                    "Project was modified concurrently (version mismatch). Please re-stage your update.",
                    target_proj,
                )

            conn.execute(
                "UPDATE whatsapp_pending_actions SET status = 'CONFIRMED', resolved_at = ? WHERE action_id = ?",
                (now, target_row["action_id"]),
            )
            conn.execute(
                """
                INSERT INTO price_history (
                    history_id, project_id, unit_type, field_name, old_value_dec, new_value_dec,
                    source, actor_masked, confirm_code, message_id, project_version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    target_proj,
                    target_unit,
                    target_field,
                    target_row["old_value_dec"],
                    target_row["new_value_dec"],
                    "whatsapp_webhook",
                    mask_phone_e164(sender_e164),
                    target_row["confirm_code"],
                    message_id,
                    int(target_row["expected_version"]) + 1,
                    now,
                ),
            )

            fmeta = _FIELD_BY_NAME.get(target_field, _FIELD_REGISTRY["field:bsp"])
            if target_unit == "ALL" and target_field == "active_bsp_rate_sqft":
                store.recompile_project(
                    target_proj,
                    f"BSP hiked to {new_val_int}/sqft",
                    source="whatsapp_webhook_already_logged",
                    actor_masked=mask_phone_e164(sender_e164),
                    commit_conn=conn,
                    use_llm=False,
                )
                preview = _compute_dry_run_preview(store, target_proj, new_val_dec)
            elif target_unit == "ALL":
                store.recompile_project(
                    target_proj,
                    "",
                    cost_sheet_overrides={fmeta["override_key"]: new_val_dec},
                    source="whatsapp_webhook_already_logged",
                    actor_masked=mask_phone_e164(sender_e164),
                    commit_conn=conn,
                    use_llm=False,
                )
                preview = f"{fmeta['label']} updated project-wide."
            else:
                _apply_unit_field_update(conn, target_proj, target_unit, target_field, new_val_dec)
                urow = conn.execute(
                    "SELECT name, formatted_inr FROM typologies WHERE project_id = ? AND unit_id = ?",
                    (target_proj, target_unit),
                ).fetchone()
                preview = f"{urow['name']} All-Inclusive: {urow['formatted_inr']}" if urow else f"Updated {target_unit}"

            _clear_wizard()
            log_webhook_event(
                "db_write",
                corr_id,
                message_id=message_id,
                project_id=target_proj,
                old_bsp=int(Decimal(target_row["old_value_dec"])),
                new_bsp=new_val_int,
                project_version=int(target_row["expected_version"]) + 1,
            )
            target_proj_name = _get_project_name(conn, target_proj)
            unit_ctx = "" if target_unit == "ALL" else f" ({_get_unit_label(conn, target_proj, target_unit)})"
            unit_sfx = "/sq ft" if fmeta.get("basis") == "INR/sq ft" else ""
            reply = f"Updated!\n{target_proj_name}{unit_ctx} — {fmeta['label']}: ₹{new_val_int:,}{unit_sfx}\n{preview}"
            return finish(
                200,
                "CONFIRMED",
                reply,
                target_proj,
                [_build_button_message(sender_e164, reply, [("action:menu", "Back to Menu")], header="Update Applied")],
            )

        # 6. Statutory RERA check BEFORE staging
        if check_statutory_override(norm_text):
            _clear_wizard()
            log_webhook_event(
                "rera_decision",
                corr_id,
                message_id=message_id,
                project_id=project_id,
                blocked=True,
                reason="statutory_override",
            )
            rera_msg = "Blocked by RERA: statutory fields (carpet area, possession date, open parking) cannot be altered via WhatsApp."
            return finish(
                200,
                "STATUTORY_BLOCKED",
                rera_msg,
                project_id,
                [
                    _build_button_message(
                        sender_e164, rera_msg, [("action:menu", "Back to Menu")], header="RERA Statutory Block"
                    )
                ],
            )

        log_webhook_event(
            "rera_decision",
            corr_id,
            message_id=message_id,
            project_id=project_id,
            blocked=False,
            reason="commercial_update_allowed",
        )

        # 7. Parse rate & validate bounds (wizard ENTER_VALUE or free-text commercial field update)
        in_wizard_value = bool(wiz_row and wiz_row["step"] == "ENTER_VALUE")
        if in_wizard_value:
            target_field = wiz_row["field_name"] or "active_bsp_rate_sqft"  # type: ignore[index]
            target_unit = wiz_row["target_unit"] or "ALL"  # type: ignore[index]
            fmeta = _FIELD_BY_NAME.get(target_field, _FIELD_REGISTRY["field:bsp"])
            new_rate, parse_err = _parse_wizard_numeric(norm_text, fmeta)
        else:
            parsed_fid, new_rate, parse_err = _parse_free_text_update(norm_text)
            if parsed_fid and parsed_fid in _FIELD_REGISTRY:
                fmeta = _FIELD_REGISTRY[parsed_fid]
                target_field = fmeta["field_name"]
            else:
                fmeta = _FIELD_REGISTRY["field:bsp"]
                target_field = "active_bsp_rate_sqft"
            target_unit = "ALL"

        if parse_err:
            return finish(200, "REJECTED", parse_err, project_id)
        if new_rate is None:
            if not in_wizard_value and re.search(
                r"\b(?:price|rate|cost|kitna|kya\s+hai|all[\-\s]*inclusive)\b",
                norm_text,
                re.IGNORECASE,
            ):
                from backend.query_simulator import evaluate_buyer_query

                proj_full = store.get_project(project_id)
                if proj_full:
                    q_res = evaluate_buyer_query(proj_full, norm_text)
                    reply_body = (
                        q_res.get("answer")
                        or f"Active BSP for {proj_name} is ₹{proj_full.get('active_bsp_rate_sqft', 0):,}/sq ft."
                    )
                    return finish(
                        200,
                        "PRICE_QUERY",
                        reply_body,
                        project_id,
                        [
                            _build_button_message(
                                sender_e164,
                                reply_body,
                                [("menu:check_price", "Check Price"), ("action:menu", "Open Menu")],
                                header="Verified Price",
                            )
                        ],
                    )
            return finish(
                200,
                "UNRECOGNIZED",
                "Could not recognize a rate update. Example: 'BSP 8900' or 'HELP'.",
                project_id,
                [
                    _build_button_message(
                        sender_e164,
                        "Could not recognize a rate update. Example: 'BSP 8900'.",
                        [("action:menu", "Open Menu")],
                    )
                ],
            )

        proj_row = conn.execute(
            "SELECT active_bsp_rate_sqft, version FROM projects WHERE project_id = ?", (project_id,)
        ).fetchone()
        if not proj_row:
            return finish(200, "PROJECT_NOT_FOUND", f"Project {project_id} not found.", project_id)

        old_rate = _get_current_field_value(conn, project_id, target_unit, target_field)
        if new_rate == old_rate:
            unit_disp = "All units" if target_unit == "ALL" else _get_unit_label(conn, project_id, target_unit)
            unit_sfx = "/sq ft" if fmeta.get("basis") == "INR/sq ft" else ""
            return finish(
                200,
                "NO_CHANGE",
                f"{proj_name} ({unit_disp}) — {fmeta['label']} is already ₹{int(new_rate):,}{unit_sfx}. No change needed.",
                project_id,
            )
        plausibility_multiplier = Decimal(3)
        if old_rate > 0 and (
            new_rate > old_rate * plausibility_multiplier or new_rate * plausibility_multiplier < old_rate
        ):
            return finish(
                200,
                "REJECTED",
                f"Rate {format_indian_currency_commas(new_rate)} deviates >3x from current {format_indian_currency_commas(old_rate)} (plausibility guard).",
                project_id,
            )
        expected_version = int(proj_row["version"])
        is_fat_finger = 1 if (old_rate > 0 and abs(new_rate - old_rate) / old_rate > Decimal("0.20")) else 0
        code = str(secrets.randbelow(9000) + 1000)
        action_id = str(uuid.uuid4())
        preview = (
            _compute_dry_run_preview(store, project_id, new_rate)
            if target_field == "active_bsp_rate_sqft"
            else f"{fmeta['label']} ({target_unit})"
        )

        conn.execute(
            """
            INSERT INTO whatsapp_pending_actions (
                action_id, sender_e164, project_id, unit_type, field_name, old_value_dec, new_value_dec,
                expected_version, confirm_code, is_fat_finger, attempts, status, created_at, expires_at, resolved_at,
                staging_message_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'PENDING', ?, ?, NULL, ?)
            """,
            (
                action_id,
                sender_e164,
                project_id,
                target_unit,
                target_field,
                str(old_rate),
                str(new_rate),
                expected_version,
                code,
                is_fat_finger,
                now,
                now + 1800,
                message_id,
            ),
        )
        _clear_wizard()

        unit_disp = _get_unit_label(conn, project_id, target_unit)
        unit_sfx = "/sq ft" if fmeta.get("basis") == "INR/sq ft" else ""
        warn_line = "\nWARNING: >20% change!" if is_fat_finger else ""
        preview_line = f"\n{preview}" if preview else ""
        pin_suffix = " (Demo PIN — SMS disabled)" if is_simulator_mode() else ""
        reply = (
            f"{proj_name} ({unit_disp})\n"
            f"{fmeta['label']}: ₹{int(old_rate):,} -> ₹{int(new_rate):,}{unit_sfx}"
            f"{preview_line}{warn_line}\n\n"
            f"PIN: {code}{pin_suffix}\n"
            f"Reply {code} to apply (PIN required)."
        )
        review_msg = _build_button_message(
            sender_e164,
            reply,
            [("action:confirm", "Confirm"), ("action:cancel", "Cancel")],
            header="Review Staged Update",
            footer="Expires in 30 mins · PIN required",
        )
        return finish(200, "STAGED", reply, project_id, [review_msg])
    except Exception:
        with contextlib.suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _record_simulated_outbound(
    db_path: Path,
    message_id: str,
    outbound_id: str,
) -> None:
    conn = _get_db_conn(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = time.time()
        conn.execute(
            """
            UPDATE whatsapp_webhook_events
               SET outbound_wamid = ?,
                   reply_http_status = 200,
                   reply_error = NULL,
                   delivery_status = 'delivered',
                   delivery_updated_at = ?
             WHERE provider = 'hmac_sha256' AND message_id = ?
            """,
            (outbound_id, now, message_id),
        )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


MAX_WEBHOOK_BODY_BYTES = 262_144


def _maybe_rehydrate_session_snapshot(request: Request, store, secrets_list: list[str]):
    """Rehydrate a simulator session store from X-Huvo-Snapshot header or cookie if empty."""
    session_id = (request.headers.get("x-session-id") or "").strip()
    if not (is_simulator_mode() and session_id and secrets_list):
        return store, False
    from backend.session_store import SNAPSHOT_COOKIE_NAME, rehydrate_session_store, unseal_session_snapshot

    token = (request.headers.get("x-huvo-snapshot") or request.cookies.get(SNAPSHOT_COOKIE_NAME) or "").strip()
    if not token:
        return store, False
    snapshot, is_expired = unseal_session_snapshot(token, session_id, secrets_list)
    if is_expired:
        return store, True
    if not snapshot:
        return store, False
    from app import _get_session_store

    session_store = _get_session_store(request, create_if_missing=True)
    ensure_webhook_schema(session_store.db_path)
    conn = _get_db_conn(session_store.db_path)
    try:
        cnt = conn.execute("SELECT COUNT(*) AS c FROM whatsapp_webhook_events").fetchone()["c"]
    finally:
        conn.close()
    if cnt == 0:
        rehydrate_session_store(session_store, snapshot)
    return session_store, False


def _redact_raw_text(raw_text: str | None) -> str:
    if not raw_text:
        return ""
    redacted = re.sub(
        r"\b((?:CONFIRM|CANCEL)[\s*_:~\-.,!?;\"'`]*)\d{4}\b",
        r"\1••••",
        raw_text,
        flags=re.IGNORECASE,
    )
    return re.sub(r"^\s*[\W_]*\d{4}[\W_]*\s*$", "••••", redacted)


def _redact_reply_preview(reply_preview: str | None) -> str:
    if not reply_preview:
        return ""
    redacted = re.sub(
        r"\b(CONFIRM[\s*_:~\-.,!?;\"'`]*)\d{1,4}\b",
        r"\1••••",
        reply_preview,
        flags=re.IGNORECASE,
    )
    redacted = re.sub(
        r"\b(PIN:?\s*)\d{1,4}\b",
        r"\1••••",
        redacted,
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"\b(reply\s+)\d{1,4}\b",
        r"\1••••",
        redacted,
        flags=re.IGNORECASE,
    )


def _mirror_redacted_event_to_canonical(
    canonical_db_path: Path,
    source_db_path: Path,
    provider: str,
    message_id: str,
) -> None:
    """Mirrors a single redacted webhook event row to the canonical DB without touching prices or PINs."""
    with contextlib.suppress(Exception):
        src_conn = _get_db_conn(source_db_path)
        try:
            row = src_conn.execute(
                """
                SELECT provider, message_id, sender_e164, project_id, raw_text, outcome,
                       http_status, reply_preview, received_at, outbound_wamid,
                       reply_http_status, reply_error, delivery_status,
                       delivery_error_code, delivery_error_detail, delivery_updated_at
                  FROM whatsapp_webhook_events
                 WHERE provider = ? AND message_id = ?
                """,
                (provider, message_id),
            ).fetchone()
        finally:
            src_conn.close()
        if not row:
            return
        ensure_webhook_schema(canonical_db_path)
        dst_conn = _get_db_conn(canonical_db_path)
        try:
            dst_conn.execute("BEGIN IMMEDIATE")
            dst_conn.execute(
                """
                INSERT OR IGNORE INTO whatsapp_webhook_events (
                    provider, message_id, sender_e164, project_id, raw_text, outcome,
                    http_status, reply_preview, received_at, outbound_wamid,
                    reply_http_status, reply_error, delivery_status,
                    delivery_error_code, delivery_error_detail, delivery_updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["provider"],
                    row["message_id"],
                    mask_phone_e164(row["sender_e164"] or ""),
                    row["project_id"],
                    _redact_raw_text(row["raw_text"]),
                    row["outcome"],
                    row["http_status"],
                    _redact_reply_preview(row["reply_preview"]),
                    row["received_at"],
                    row["outbound_wamid"],
                    row["reply_http_status"],
                    row["reply_error"],
                    row["delivery_status"],
                    row["delivery_error_code"],
                    row["delivery_error_detail"],
                    row["delivery_updated_at"],
                ),
            )
            dst_conn.execute("COMMIT")
        except Exception:
            if dst_conn.in_transaction:
                dst_conn.execute("ROLLBACK")
            raise
        finally:
            dst_conn.close()


@router.post("/api/v1/webhooks/whatsapp")
async def receive_whatsapp_webhook(request: Request):
    """Unified inbound WhatsApp webhook (Standard Webhooks & HMAC-SHA256)."""
    corr_id = (request.headers.get("x-correlation-id") or uuid.uuid4().hex[:12])[:24]
    raw_body = await request.body()
    if len(raw_body) > MAX_WEBHOOK_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail={
                "status": "error",
                "error_code": "ERR_PAYLOAD_TOO_LARGE",
                "message": "Webhook body exceeds 256 KB limit.",
            },
        )
    provider, content_type = _detect_provider(request)
    log_webhook_event(
        "webhook_received",
        corr_id,
        provider=provider,
        content_type=content_type,
        body_bytes=len(raw_body),
        simulator_mode=is_simulator_mode(),
    )

    secrets_list = _get_webhook_secrets()
    if not secrets_list:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "error",
                "error_code": "ERR_WEBHOOK_UNCONFIGURED",
                "message": "HUVO_WEBHOOK_SECRETS is not configured.",
            },
        )

    store = _get_store(request)

    if provider == "standard":
        try:
            _verify_standard_webhook(request, raw_body, secrets_list)
        except HTTPException as exc:
            log_webhook_event("signature_checked", corr_id, provider="standard", valid=False, reason=str(exc.detail))
            raise
        log_webhook_event("signature_checked", corr_id, provider="standard", valid=True)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
        msg_id = request.headers.get("webhook-id") or payload.get("message_id")
        if not msg_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing webhook-id or message_id.")
        sender = payload.get("sender") or payload.get("from") or ""
        text = payload.get("text") or payload.get("body") or ""
        msg_type = payload.get("type", "text")
        try:
            code, outcome, reply, _ = _process_single_message(
                store, "standard", msg_id, sender, text, msg_type, correlation_id=corr_id
            )
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Transient database lock; please retry."
                )
            raise
        if is_simulator_mode():
            canonical_store = _get_store(None)
            if store.db_path != canonical_store.db_path:
                _mirror_redacted_event_to_canonical(canonical_store.db_path, store.db_path, "standard", msg_id)
        return JSONResponse(
            status_code=code, content={"status": "ok", "provider": "standard", "outcome": outcome, "reply": reply}
        )

    if provider == "hmac_sha256":
        try:
            _verify_hmac_sha256_webhook(request, raw_body, secrets_list)
        except HTTPException as exc:
            log_webhook_event("signature_checked", corr_id, provider="hmac_sha256", valid=False, reason=str(exc.detail))
            raise
        log_webhook_event("signature_checked", corr_id, provider="hmac_sha256", valid=True)
        store, session_expired = _maybe_rehydrate_session_snapshot(request, store, secrets_list)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")

        results: list[dict[str, Any]] = []
        now = time.time()
        for entry in payload.get("entry", []) or []:
            for change in entry.get("changes", []) or []:
                val = change.get("value", {}) or {}
                for msg in val.get("messages", []) or []:
                    msg_id = str(msg.get("id") or "").strip()
                    if not msg_id:
                        results.append({"outcome": "MISSING_MESSAGE_ID"})
                        continue
                    sender = str(msg.get("from") or "")
                    msg_type = str(msg.get("type") or "text")
                    ts_raw = msg.get("timestamp")
                    if ts_raw is None:
                        results.append({"message_id": msg_id, "outcome": "MISSING_TIMESTAMP"})
                        continue
                    try:
                        ts_val = float(ts_raw)
                        if not math.isfinite(ts_val) or abs(now - ts_val) > 300:
                            results.append(
                                {
                                    "message_id": msg_id,
                                    "outcome": "STALE_MESSAGE_REJECTED",
                                    "reply": "Stale or invalid message timestamp (>300s).",
                                }
                            )
                            continue
                    except (TypeError, ValueError):
                        results.append({"message_id": msg_id, "outcome": "INVALID_TIMESTAMP"})
                        continue
                    interactive_id: str | None = None
                    if msg_type == "text":
                        text = (msg.get("text") or {}).get("body", "")
                    elif msg_type == "interactive":
                        inter = msg.get("interactive") or {}
                        itype = inter.get("type")
                        if itype == "button_reply":
                            br = inter.get("button_reply") or {}
                            interactive_id = str(br.get("id") or "").strip()
                            text = interactive_id or str(br.get("title") or "")
                        elif itype == "list_reply":
                            lr = inter.get("list_reply") or {}
                            interactive_id = str(lr.get("id") or "").strip()
                            text = interactive_id or str(lr.get("title") or "")
                        else:
                            text = ""
                    else:
                        text = ""
                    try:
                        _, outcome, reply, outbound_messages = _process_single_message(
                            store,
                            "hmac_sha256",
                            msg_id,
                            sender,
                            text,
                            msg_type,
                            correlation_id=corr_id,
                            interactive_id=interactive_id,
                        )
                        results.append(
                            {
                                "message_id": msg_id,
                                "outcome": outcome,
                                "reply": reply,
                                "outbound_messages": outbound_messages,
                            }
                        )
                        if is_simulator_mode() and reply and outcome not in ("DUPLICATE", "UNAUTHORIZED_SENDER"):
                            sim_out_id = f"wamid.sim.out.{uuid.uuid4().hex[:12]}"
                            _record_simulated_outbound(store.db_path, msg_id, sim_out_id)
                            log_webhook_event(
                                "outbound_routed",
                                corr_id,
                                message_id=msg_id,
                                mode="simulated",
                                status="delivered",
                                outbound_wamid=sim_out_id,
                            )
                        if is_simulator_mode():
                            canonical_store = _get_store(None)
                            if store.db_path != canonical_store.db_path:
                                _mirror_redacted_event_to_canonical(
                                    canonical_store.db_path, store.db_path, "hmac_sha256", msg_id
                                )
                    except sqlite3.OperationalError as exc:
                        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                            raise HTTPException(
                                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="Transient database lock; please retry.",
                            )
                        raise
                    except Exception as exc:
                        logger.warning(
                            "Webhook inbound item error: msg_id=%s err=%s (%s)",
                            msg_id,
                            type(exc).__name__,
                            str(exc)[:200],
                        )
                        results.append({"message_id": msg_id, "outcome": "ITEM_ERROR", "error": type(exc).__name__})

        resp_headers: dict[str, str] = {}
        body_out: dict[str, Any] = {"status": "ok", "provider": "hmac_sha256", "processed": results}
        session_id = (request.headers.get("x-session-id") or "").strip()
        if is_simulator_mode() and session_id and secrets_list:
            from backend.session_store import export_session_snapshot, seal_session_snapshot

            snap = export_session_snapshot(store, session_id)
            resp_headers["X-Huvo-Snapshot"] = seal_session_snapshot(snap, secrets_list[0])
            proj = store.get_project("PRJ-GGM-79")
            body_out["session_expired"] = session_expired
            body_out["canonical_bsp_rate_sqft"] = proj["active_bsp_rate_sqft"] if proj else None
            body_out["project_version"] = proj["version"] if proj else None
        return JSONResponse(status_code=200, content=body_out, headers=resp_headers)

    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported webhook provider.")


_OUTCOME_LABELS: dict[str, str] = {
    "CONFIRMED": "Applied",
    "STAGED": "Pending PIN",
    "STATUTORY_BLOCKED": "RERA Blocked",
    "REJECTED": "Rejected",
    "CANCELLED": "Cancelled",
    "LOCKED": "Locked",
    "INVALID_CODE": "Wrong PIN",
    "STATUS": "Checked",
    "HISTORY": "History",
    "HELP": "Menu",
    "WIZARD_STEP": "Menu Step",
    "AWAITING_PIN": "PIN Prompt",
    "NO_PENDING": "No Pending",
    "UNAUTHORIZED_SENDER": "Unauthorized",
    "AWAITING_PROJECT": "Select Project",
    "PROJECT_NOT_FOUND": "Not Found",
    "UNIT_NOT_FOUND": "Unit Not Found",
}

_OUTCOME_SUMMARY_VERBS: dict[str, str] = {
    "CONFIRMED": "Applied rate update",
    "STAGED": "Staged update (awaiting PIN)",
    "STATUTORY_BLOCKED": "Blocked by RERA",
    "REJECTED": "Rejected invalid input",
    "CANCELLED": "Cancelled pending update",
    "LOCKED": "Locked after failed PIN attempts",
    "INVALID_CODE": "Invalid PIN entered",
    "STATUS": "Checked verified pricing",
    "HISTORY": "Viewed price history",
    "HELP": "Opened menu",
    "WIZARD_STEP": "Selected menu option",
    "AWAITING_PIN": "Prompted for PIN",
    "NO_PENDING": "No pending update",
    "UNAUTHORIZED_SENDER": "Unauthorized sender",
    "AWAITING_PROJECT": "Awaiting project selection",
    "PROJECT_NOT_FOUND": "Project not found",
    "UNIT_NOT_FOUND": "Unit not found",
}


def _format_event_summary(outcome: str | None, project_label: str | None) -> tuple[str, str]:
    key = (outcome or "").upper()
    label = _OUTCOME_LABELS.get(key, key.replace("_", " ").title() if key else "Event")
    verb = _OUTCOME_SUMMARY_VERBS.get(key, label)
    summary = f"{project_label} · {verb}" if project_label else verb
    return label, summary


@router.get("/api/v1/webhooks/whatsapp/events")
def list_whatsapp_webhook_events(
    request: Request,
    limit: int = Query(25, ge=1, le=100),
    project_id: str | None = Query(None),
    canonical: bool = Query(False),
):
    """Returns recent webhook events & pending actions with masked E.164 numbers."""
    store = _get_store(None) if canonical else _get_store(request)
    if not store.get_projects():
        store.seed_all_fixtures()
    ensure_webhook_schema(store.db_path)
    store, session_expired = _maybe_rehydrate_session_snapshot(request, store, _get_webhook_secrets())
    target_project_id = project_id or "PRJ-GGM-79"
    conn = _get_db_conn(store.db_path)
    try:
        ev_rows = conn.execute(
            """
            SELECT provider, message_id, sender_e164, project_id, raw_text, outcome,
                   http_status, reply_preview, received_at, outbound_wamid,
                   reply_http_status, reply_error, delivery_status,
                   delivery_error_code, delivery_error_detail, delivery_updated_at
              FROM whatsapp_webhook_events
             ORDER BY received_at DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        if project_id:
            pend_rows = conn.execute(
                "SELECT action_id, sender_e164, project_id, field_name, old_value_dec, new_value_dec, is_fat_finger, attempts, status, created_at, expires_at FROM whatsapp_pending_actions WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                (target_project_id, limit),
            ).fetchall()
        else:
            pend_rows = conn.execute(
                "SELECT action_id, sender_e164, project_id, field_name, old_value_dec, new_value_dec, is_fat_finger, attempts, status, created_at, expires_at FROM whatsapp_pending_actions ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        hist_rows = conn.execute(
            "SELECT history_id, project_id, unit_type, field_name, old_value_dec, new_value_dec, source, actor_masked, confirm_code, message_id, project_version, created_at FROM price_history ORDER BY project_version DESC, created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()

        target_project_name = _get_project_name(conn, target_project_id)

        events = []
        for r in ev_rows:
            d = dict(r)
            d["sender_masked"] = mask_phone_e164(d.pop("sender_e164", ""))
            d["project_name"] = _get_project_name(conn, d["project_id"]) if d.get("project_id") else None
            outcome_label, summary = _format_event_summary(d.get("outcome"), d["project_name"] or d.get("project_id"))
            d["outcome_label"] = outcome_label
            d["summary"] = summary
            if d.get("raw_text"):
                d["raw_text"] = _redact_raw_text(d["raw_text"])
            if d.get("reply_preview"):
                d["reply_preview"] = _redact_reply_preview(d["reply_preview"])
            events.append(d)

        recent_history = []
        for r in hist_rows:
            hd = dict(r)
            if hd.get("confirm_code"):
                hd["confirm_code"] = "••••"
            hd["project_name"] = _get_project_name(conn, hd["project_id"]) if hd.get("project_id") else None
            recent_history.append(hd)

        pending = []
        for r in pend_rows:
            d = dict(r)
            d["sender_masked"] = mask_phone_e164(d.pop("sender_e164", ""))
            d["project_name"] = _get_project_name(conn, d["project_id"]) if d.get("project_id") else None
            outcome_label, summary = _format_event_summary(d.get("outcome"), d["project_name"] or d.get("project_id"))
            d["outcome_label"] = outcome_label
            d["summary"] = summary
            pending.append(d)
    finally:
        conn.close()

    storage_mode = "ephemeral_tmp" if os.environ.get("VERCEL") == "1" else "local_sqlite"
    canonical_proj = store.get_project(target_project_id)
    return {
        "status": "success",
        "session_expired": session_expired,
        "project_id": target_project_id,
        "project_name": target_project_name,
        "storage_mode": storage_mode,
        "canonical_bsp_rate_sqft": canonical_proj["active_bsp_rate_sqft"] if canonical_proj else None,
        "events": events,
        "pending_actions": pending,
        "recent_history": recent_history,
    }
