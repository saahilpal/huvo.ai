"""$0-cost deterministic inbound WhatsApp builder-update webhook.

Supports:
- Standard Webhooks (application/json + webhook-id, webhook-timestamp, webhook-signature)
- Meta WhatsApp Cloud API (GET verify handshake + POST X-Hub-Signature-256 + 2-way reply)
- Audit visibility via GET /api/v1/webhooks/whatsapp/events

Zero LLM calls on the webhook path. Fail-closed signature verification.
"""

from __future__ import annotations

import base64
import binascii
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

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse

from backend.financial_math import calculate_unit_pricing
from backend.phonetic_currency import (
    format_indian_currency_commas,
    format_indian_currency_phonetic,
)
from backend.truth_store import TruthStore
from backend.whatsapp_extractor import check_statutory_override

router = APIRouter(tags=["WhatsApp Webhooks"])
logger = logging.getLogger(__name__)

_store_getter: Callable[[], TruthStore] | None = None


def set_store_getter(fn: Callable[[], TruthStore]) -> None:
    global _store_getter
    _store_getter = fn


def _get_store() -> TruthStore:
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
        existing_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(whatsapp_webhook_events)").fetchall()
        }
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
        pend_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(whatsapp_pending_actions)").fetchall()
        }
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
        elif os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("VERCEL") != "1":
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
    """Normalizes WhatsApp/Twilio/Meta phone strings to E.164 (+919999999999)."""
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
    has_meta = bool(request.headers.get("x-hub-signature-256"))

    present = [name for name, flag in [("standard", has_std), ("meta", has_meta)] if flag]
    if len(present) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "error", "error_code": "ERR_MULTIPLE_SIGNATURES", "message": "Multiple provider signature headers are not allowed."},
        )
    if len(present) == 0:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"status": "error", "error_code": "ERR_MISSING_SIGNATURE", "message": "Missing webhook signature header."},
        )

    provider = present[0]
    if content_type != "application/json":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "error", "error_code": "ERR_MEDIA_TYPE_MISMATCH", "message": f"{provider} webhook requires application/json."},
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


def _verify_meta_webhook(request: Request, raw_body: bytes, secrets_list: list[str]) -> None:
    sig_hdr = request.headers.get("x-hub-signature-256", "")
    if not sig_hdr.startswith("sha256="):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid X-Hub-Signature-256 format.")

    matched = False
    for sec in secrets_list:
        expected = "sha256=" + hmac.new(sec.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig_hdr, expected):
            matched = True

    if not matched:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Meta webhook signature.")


def _parse_decimal_rate(text: str) -> tuple[Decimal | None, str | None]:
    """Parses a single BSP rate update from normalized text; rejects compound multi-unit updates."""
    has_sold_out = bool(re.search(r"\bsold\s*out\b", text, re.IGNORECASE))
    has_bsp_kw = bool(re.search(r"\b(?:bsp|rate|price)\b", text, re.IGNORECASE))
    if has_sold_out and has_bsp_kw:
        return None, "Compound multi-unit updates are not supported. Send one update at a time (e.g. 'BSP 9200')."
    if len(re.findall(r"\b[1-5]\s*bhk\b", text, re.IGNORECASE)) > 1 or re.search(r"\b[1-5]\s*&\s*[1-5]\s*bhk\b", text, re.IGNORECASE):
        return None, "Multiple unit types in one message. Send one update per message."
    if len(re.findall(r"\b(?:bsp|base\s*(?:sale\s*)?price|rate|price)\b", text, re.IGNORECASE)) > 1:
        return None, "Multiple rate directives in one message. Send one update per message."
    if re.search(r"\b(?:parking|club|ifms|edc)\b", text, re.IGNORECASE) and has_bsp_kw:
        return None, "Compound update with multiple fee types. Send one update at a time."

    if re.search(r"\b(?:nan|infinity|inf)\b", text, re.IGNORECASE):
        return None, "Invalid numeric value. Rate must be a finite number between ₹1,000 and ₹1,00,000/sq ft."

    m = re.search(
        r"\b(?:bsp|base\s*(?:sale\s*)?price|rate|price)\b\s*(?:is\s+now|hiked\s+to|revised\s+to|updated\s+to|to|at|:|=)?\s*[₹rs\.\s]*(-?[0-9][0-9,\.]*k?)(?:\s*/\s*sq\s*ft|\s*per\s*sq\s*ft|\s*sqft|\s*psf|\b)",
        text,
        re.IGNORECASE,
    )
    if not m:
        return None, None

    tok = m.group(1).lower().replace(",", "")
    try:
        if tok.endswith("k"):
            val = Decimal(tok[:-1]) * Decimal(1000)
        else:
            val = Decimal(tok)
    except InvalidOperation:
        return None, "Invalid numeric rate."

    if not val.is_finite() or val < Decimal(1000) or val > Decimal(100000):
        return None, f"Rate ₹{val}/sq ft is outside valid bounds (₹1,000 to ₹1,00,000/sq ft)."
    return val, None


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
    speech = format_indian_currency_phonetic(calc["total_all_inclusive"])
    return f"{u['name']} All-Inclusive: {total_fmt} ({speech})"


def _process_single_message(
    store: TruthStore,
    provider: str,
    message_id: str,
    raw_sender: str,
    raw_text: str,
    msg_type: str = "text",
) -> tuple[int, str, str]:
    """Executes idempotency claim + state machine inside BEGIN IMMEDIATE ... COMMIT/ROLLBACK."""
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
            return int(row["http_status"]), "DUPLICATE", row["reply_preview"]

        def finish(http_code: int, outcome: str, reply: str, project_id: str | None = None) -> tuple[int, str, str]:
            conn.execute(
                """
                UPDATE whatsapp_webhook_events
                SET project_id = ?, outcome = ?, http_status = ?, reply_preview = ?
                WHERE provider = ? AND message_id = ?
                """,
                (project_id, outcome, http_code, reply, provider, message_id),
            )
            conn.execute("COMMIT")
            return http_code, outcome, reply

        # 2. Non-text media guard
        if msg_type != "text":
            return finish(200, "UNSUPPORTED_MEDIA", "Text-only in v1. Please send a plain text price update.")

        # 3. Sender authorization check
        sender_row = conn.execute(
            "SELECT * FROM authorized_senders WHERE phone_e164 = ? AND is_active = 1",
            (sender_e164,),
        ).fetchone()
        if not sender_row:
            return finish(200, "UNAUTHORIZED_SENDER", "Unauthorized sender. Contact admin to whitelist this number.")

        project_id = sender_row["default_project"]
        if not project_id:
            return finish(200, "AWAITING_PROJECT", "No default project mapped. Reply with project ID first.")

        # 4. Lazily expire stale pending rows for this sender
        conn.execute(
            "UPDATE whatsapp_pending_actions SET status = 'EXPIRED', resolved_at = ? WHERE sender_e164 = ? AND status = 'PENDING' AND expires_at <= ?",
            (now, sender_e164, now),
        )

        norm_text = normalize_inbound_text(raw_text)
        upper_text = norm_text.upper()

        # 5. Commands: HELP, STATUS, CANCEL, CONFIRM
        if upper_text == "HELP":
            return finish(200, "HELP", "Commands: send 'BSP 9200' to stage a rate, 'CONFIRM <code>' to apply, 'STATUS', or 'CANCEL'.", project_id)

        if upper_text == "STATUS":
            proj_row = conn.execute("SELECT active_bsp_rate_sqft, version FROM projects WHERE project_id = ?", (project_id,)).fetchone()
            pend_cnt = conn.execute(
                "SELECT COUNT(*) AS cnt FROM whatsapp_pending_actions WHERE sender_e164 = ? AND status = 'PENDING'",
                (sender_e164,),
            ).fetchone()["cnt"]
            bsp_now = proj_row["active_bsp_rate_sqft"] if proj_row else 0
            return finish(200, "STATUS", f"{project_id}: Active BSP ₹{bsp_now:,}/sq ft (v{proj_row['version'] if proj_row else 1}). Pending confirmations: {pend_cnt}.", project_id)

        if re.fullmatch(r"CANCEL(?:\s+\d{4})?", upper_text):
            parts = norm_text.split()
            if len(parts) > 1:
                c_res = conn.execute(
                    "UPDATE whatsapp_pending_actions SET status = 'CANCELLED', resolved_at = ? WHERE sender_e164 = ? AND confirm_code = ? AND status = 'PENDING'",
                    (now, sender_e164, parts[1]),
                )
            else:
                c_res = conn.execute(
                    "UPDATE whatsapp_pending_actions SET status = 'CANCELLED', resolved_at = ? WHERE sender_e164 = ? AND status = 'PENDING'",
                    (now, sender_e164),
                )
            if c_res.rowcount > 0:
                return finish(200, "CANCELLED", "Pending update cancelled.", project_id)
            return finish(200, "NO_PENDING", "No pending update to cancel.", project_id)

        # CONFIRM <code> or bare CONFIRM / YES
        m_conf = re.fullmatch(r"(?:CONFIRM\s+(\d{4})|CONFIRM|YES)", upper_text)
        if m_conf:
            code_arg = m_conf.group(1)
            pending_rows = conn.execute(
                "SELECT * FROM whatsapp_pending_actions WHERE sender_e164 = ? AND status = 'PENDING' ORDER BY created_at DESC",
                (sender_e164,),
            ).fetchall()
            if not pending_rows:
                return finish(200, "NO_PENDING", "No active pending update found (it may have expired).", project_id)

            target_row = None
            if code_arg:
                target_row = next((r for r in pending_rows if r["confirm_code"] == code_arg), None)
                if not target_row:
                    # Increment attempts on latest pending row
                    latest = pending_rows[0]
                    new_attempts = int(latest["attempts"]) + 1
                    if new_attempts >= 3:
                        conn.execute(
                            "UPDATE whatsapp_pending_actions SET attempts = ?, status = 'LOCKED', resolved_at = ? WHERE action_id = ?",
                            (new_attempts, now, latest["action_id"]),
                        )
                        return finish(200, "LOCKED", "Too many wrong confirmation codes (3/3). Action locked—stage a new update.", project_id)
                    conn.execute(
                        "UPDATE whatsapp_pending_actions SET attempts = ? WHERE action_id = ?",
                        (new_attempts, latest["action_id"]),
                    )
                    return finish(200, "INVALID_CODE", f"Invalid code. Attempt {new_attempts}/3.", project_id)
            else:
                if len(pending_rows) > 1:
                    return finish(200, "AMBIGUOUS_CONFIRM", "Multiple pending updates exist. Reply with CONFIRM <code>.", project_id)
                only_row = pending_rows[0]
                staging_mid = only_row["staging_message_id"] if "staging_message_id" in only_row.keys() else None
                if staging_mid:
                    staging_ev = conn.execute(
                        "SELECT provider, delivery_status FROM whatsapp_webhook_events WHERE provider = 'meta' AND message_id = ?",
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
                    return finish(200, "FAT_FINGER_CODE_REQUIRED", "Large (>20%) change requires explicit CONFIRM <code>.", project_id)
                target_row = only_row

            # Apply optimistic lock update inside the same BEGIN IMMEDIATE transaction
            new_bsp_int = int(Decimal(target_row["new_value_dec"]))
            upd = conn.execute(
                "UPDATE projects SET active_bsp_rate_sqft = ?, updated_at = ?, version = version + 1 WHERE project_id = ? AND version = ?",
                (new_bsp_int, now, target_row["project_id"], target_row["expected_version"]),
            )
            if upd.rowcount == 0:
                conn.execute(
                    "UPDATE whatsapp_pending_actions SET status = 'CONFLICT_STALE', resolved_at = ? WHERE action_id = ?",
                    (now, target_row["action_id"]),
                )
                return finish(200, "CONFLICT_STALE", "Project was modified concurrently (version mismatch). Please re-stage your update.", target_row["project_id"])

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
                    target_row["project_id"],
                    target_row["unit_type"] or "ALL",
                    target_row["field_name"],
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
            # Sync full TruthStore pricing/diffs inside the same BEGIN IMMEDIATE tx (zero LLM, zero double version bump)
            store.recompile_project(
                target_row["project_id"],
                f"BSP hiked to {new_bsp_int}/sqft",
                source="whatsapp_webhook_already_logged",
                actor_masked=mask_phone_e164(sender_e164),
                commit_conn=conn,
                use_llm=False,
            )
            preview = _compute_dry_run_preview(store, target_row["project_id"], Decimal(new_bsp_int))
            reply = f"Applied! {target_row['project_id']} BSP updated to ₹{new_bsp_int:,}/sq ft. {preview}"
            return finish(200, "CONFIRMED", reply, target_row["project_id"])

        # 6. Statutory RERA check BEFORE staging
        if check_statutory_override(norm_text):
            return finish(200, "STATUTORY_BLOCKED", "Blocked by RERA: statutory fields (carpet area, possession date, open parking) cannot be altered via WhatsApp.", project_id)

        # 7. Parse rate & validate bounds
        new_rate, parse_err = _parse_decimal_rate(norm_text)
        if parse_err:
            return finish(200, "REJECTED", parse_err, project_id)
        if new_rate is None:
            return finish(200, "UNRECOGNIZED", "Could not recognize a rate update. Example: 'BSP 9200' or 'HELP'.", project_id)

        proj_row = conn.execute("SELECT active_bsp_rate_sqft, version FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        if not proj_row:
            return finish(200, "PROJECT_NOT_FOUND", f"Project {project_id} not found.", project_id)

        old_rate = Decimal(str(proj_row["active_bsp_rate_sqft"]))
        expected_version = int(proj_row["version"])
        is_fat_finger = 1 if (old_rate > 0 and abs(new_rate - old_rate) / old_rate > Decimal("0.20")) else 0
        code = str(secrets.randbelow(9000) + 1000)
        action_id = str(uuid.uuid4())
        preview = _compute_dry_run_preview(store, project_id, new_rate)

        conn.execute(
            """
            INSERT INTO whatsapp_pending_actions (
                action_id, sender_e164, project_id, unit_type, field_name, old_value_dec, new_value_dec,
                expected_version, confirm_code, is_fat_finger, attempts, status, created_at, expires_at, resolved_at,
                staging_message_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'PENDING', ?, ?, NULL, ?)
            """,
            (action_id, sender_e164, project_id, "ALL", "active_bsp_rate_sqft", str(old_rate), str(new_rate), expected_version, code, is_fat_finger, now, now + 600, message_id),
        )

        warn = " WARNING: >20% change!" if is_fat_finger else ""
        reply = f"Staged {project_id} BSP ₹{int(old_rate):,} -> ₹{int(new_rate):,}/sq ft.{warn} {preview}. Reply CONFIRM {code} within 10 mins."
        return finish(200, "STAGED", reply, project_id)
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _send_meta_whatsapp_reply(
    phone_number_id: str, to_e164: str, body_text: str
) -> tuple[bool, int | None, str | None, str | None]:
    """Send a 2-way text reply via Meta WhatsApp Cloud API. Fails soft so webhook ACK stays 200 OK."""
    token = os.environ.get("HUVO_META_ACCESS_TOKEN", "").strip()
    if not token or not phone_number_id or not phone_number_id.isdigit() or not to_e164 or not body_text:
        return False, None, None, None

    recipient = to_e164.lstrip("+").strip()
    if not recipient:
        return False, None, None, None

    api_version = os.environ.get("HUVO_META_API_VERSION", "v25.0").strip() or "v25.0"
    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "text",
        "text": {"body": body_text[:4096]},
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    try:
        resp = httpx.post(url, json=payload, headers=headers, timeout=2.5)
        body_snippet = (resp.text or "")[:300]
        logger.warning(
            "Meta WhatsApp reply response: status=%s phone_number_id=%s recipient=%s body=%s",
            resp.status_code,
            phone_number_id,
            mask_phone_e164(to_e164),
            body_snippet,
        )
        wamid = None
        if resp.status_code < 400:
            try:
                parsed = json.loads(resp.text or "{}")
                msgs = parsed.get("messages") or []
                if msgs and isinstance(msgs[0], dict):
                    wamid = msgs[0].get("id")
            except Exception:
                wamid = None
            return True, resp.status_code, wamid, None
        return False, resp.status_code, None, body_snippet or f"HTTP {resp.status_code}"
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {str(exc)[:180]}"
        logger.warning(
            "Meta WhatsApp reply error: %s (%s) phone_number_id=%s recipient=%s",
            type(exc).__name__,
            str(exc)[:200],
            phone_number_id,
            mask_phone_e164(to_e164),
        )
        return False, None, None, err_msg


def _record_meta_reply_result(
    db_path: Path,
    message_id: str,
    ok: bool,
    reply_status: int | None,
    outbound_wamid: str | None,
    reply_error: str | None,
) -> None:
    if reply_status is None and reply_error is None:
        return
    conn = _get_db_conn(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        delivery_status = "accepted" if (ok and outbound_wamid) else ("failed" if reply_error else None)
        conn.execute(
            """
            UPDATE whatsapp_webhook_events
               SET outbound_wamid = COALESCE(?, outbound_wamid),
                   reply_http_status = ?,
                   reply_error = ?,
                   delivery_status = COALESCE(?, delivery_status),
                   delivery_updated_at = ?
             WHERE provider = 'meta' AND message_id = ?
            """,
            (outbound_wamid, reply_status, reply_error, delivery_status, time.time(), message_id),
        )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _record_meta_status_update(
    db_path: Path,
    wamid: str,
    delivery_status: str,
    error_code: int | None,
    error_detail: str | None,
) -> None:
    if not wamid or not delivery_status:
        return
    conn = _get_db_conn(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            UPDATE whatsapp_webhook_events
               SET delivery_status = ?,
                   delivery_error_code = COALESCE(?, delivery_error_code),
                   delivery_error_detail = COALESCE(?, delivery_error_detail),
                   delivery_updated_at = ?
             WHERE outbound_wamid = ?
            """,
            (delivery_status, error_code, error_detail, time.time(), wamid),
        )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


@router.get("/api/v1/webhooks/whatsapp")
def verify_meta_webhook(
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
):
    """Meta WhatsApp Cloud API verification handshake."""
    expected_token = os.environ.get("HUVO_META_VERIFY_TOKEN", "").strip()
    if not expected_token or hub_mode != "subscribe" or not hub_verify_token or hub_challenge is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Meta webhook verification failed.")
    if not hmac.compare_digest(hub_verify_token, expected_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid verify token.")
    return PlainTextResponse(content=hub_challenge, status_code=200)


@router.post("/api/v1/webhooks/whatsapp")
async def receive_whatsapp_webhook(request: Request):
    """Unified inbound WhatsApp webhook (Standard Webhooks & Meta Cloud API)."""
    raw_body = await request.body()
    provider, _ = _detect_provider(request)

    secrets_list = _get_webhook_secrets()
    if not secrets_list:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "error", "error_code": "ERR_WEBHOOK_UNCONFIGURED", "message": "HUVO_WEBHOOK_SECRETS is not configured."},
        )

    store = _get_store()

    if provider == "standard":
        _verify_standard_webhook(request, raw_body, secrets_list)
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
            code, outcome, reply = _process_single_message(store, "standard", msg_id, sender, text, msg_type)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Transient database lock; please retry.")
            raise
        return JSONResponse(status_code=code, content={"status": "ok", "provider": "standard", "outcome": outcome, "reply": reply})

    if provider == "meta":
        _verify_meta_webhook(request, raw_body, secrets_list)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")

        results: list[dict[str, Any]] = []
        now = time.time()
        for entry in payload.get("entry", []) or []:
            for change in entry.get("changes", []) or []:
                val = change.get("value", {}) or {}
                if val.get("statuses") or val.get("errors"):
                    try:
                        ensure_webhook_schema(store.db_path)
                        for st in val.get("statuses") or []:
                            raw_errs = st.get("errors") or []
                            errs = [
                                {
                                    "code": e.get("code"),
                                    "title": e.get("title"),
                                    "details": (e.get("error_data") or {}).get("details") or e.get("message"),
                                }
                                for e in raw_errs
                            ]
                            first_code = errs[0]["code"] if errs else None
                            first_detail = (
                                f"{errs[0]['title']}: {errs[0]['details']}"
                                if errs and errs[0].get("title") and errs[0].get("details")
                                else (errs[0].get("details") or errs[0].get("title") if errs else None)
                            )
                            _record_meta_status_update(
                                store.db_path,
                                str(st.get("id") or ""),
                                str(st.get("status") or ""),
                                int(first_code) if first_code is not None else None,
                                first_detail,
                            )
                            logger.warning(
                                "Meta webhook status: id=%s status=%s errors=%s",
                                st.get("id"),
                                st.get("status"),
                                errs,
                            )
                        for err in val.get("errors") or []:
                            logger.warning(
                                "Meta webhook error: code=%s title=%s details=%s",
                                err.get("code"),
                                err.get("title"),
                                (err.get("error_data") or {}).get("details") or err.get("message"),
                            )
                    except sqlite3.OperationalError as exc:
                        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Transient database lock; please retry.")
                        raise
                    results.append({"outcome": "STATUS_OR_ERROR_IGNORED"})
                metadata = val.get("metadata") or {}
                phone_number_id = str(metadata.get("phone_number_id") or "").strip()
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
                            results.append({"message_id": msg_id, "outcome": "STALE_MESSAGE_REJECTED", "reply": "Stale or invalid message timestamp (>300s)."})
                            continue
                    except (TypeError, ValueError):
                        results.append({"message_id": msg_id, "outcome": "INVALID_TIMESTAMP"})
                        continue
                    text = (msg.get("text") or {}).get("body", "") if msg_type == "text" else ""
                    try:
                        _, outcome, reply = _process_single_message(store, "meta", msg_id, sender, text, msg_type)
                        results.append({"message_id": msg_id, "outcome": outcome, "reply": reply})
                        if phone_number_id and reply and outcome not in ("DUPLICATE", "UNAUTHORIZED_SENDER"):
                            ok, reply_status, wamid, reply_err = _send_meta_whatsapp_reply(
                                phone_number_id, normalize_phone_e164(sender) or sender, reply
                            )
                            _record_meta_reply_result(store.db_path, msg_id, ok, reply_status, wamid, reply_err)
                    except sqlite3.OperationalError as exc:
                        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Transient database lock; please retry.")
                        raise
                    except Exception as exc:
                        logger.warning("Meta inbound item error: msg_id=%s err=%s (%s)", msg_id, type(exc).__name__, str(exc)[:200])
                        results.append({"message_id": msg_id, "outcome": "ITEM_ERROR", "error": type(exc).__name__})

        return JSONResponse(status_code=200, content={"status": "ok", "provider": "meta", "processed": results})

    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported webhook provider.")


@router.get("/api/v1/webhooks/whatsapp/events")
def list_whatsapp_webhook_events(
    limit: int = Query(25, ge=1, le=100),
    project_id: str | None = Query(None),
):
    """Returns recent webhook events & pending actions with masked E.164 numbers."""
    store = _get_store()
    if not store.get_projects():
        store.seed_all_fixtures()
    ensure_webhook_schema(store.db_path)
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
        pend_rows = conn.execute(
            "SELECT action_id, sender_e164, project_id, field_name, old_value_dec, new_value_dec, is_fat_finger, attempts, status, created_at, expires_at FROM whatsapp_pending_actions ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        hist_rows = conn.execute(
            "SELECT history_id, project_id, unit_type, field_name, old_value_dec, new_value_dec, source, actor_masked, confirm_code, message_id, project_version, created_at FROM price_history ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    events = []
    for r in ev_rows:
        d = dict(r)
        d["sender_masked"] = mask_phone_e164(d.pop("sender_e164", ""))
        if d.get("raw_text"):
            d["raw_text"] = re.sub(r"\b((?:CONFIRM|CANCEL)\s+)\d{4}\b", r"\1••••", d["raw_text"], flags=re.IGNORECASE)
        if d.get("reply_preview"):
            d["reply_preview"] = re.sub(r"\b(CONFIRM\s+)\d{4}\b", r"\1••••", d["reply_preview"])
        events.append(d)

    recent_history = []
    for r in hist_rows:
        hd = dict(r)
        if hd.get("confirm_code"):
            hd["confirm_code"] = "••••"
        recent_history.append(hd)

    pending = []
    for r in pend_rows:
        d = dict(r)
        d["sender_masked"] = mask_phone_e164(d.pop("sender_e164", ""))
        pending.append(d)

    storage_mode = "ephemeral_tmp" if os.environ.get("VERCEL") == "1" else "local_sqlite"
    target_project_id = project_id or "PRJ-GGM-79"
    canonical_proj = store.get_project(target_project_id)
    return {
        "status": "success",
        "project_id": target_project_id,
        "storage_mode": storage_mode,
        "canonical_bsp_rate_sqft": canonical_proj["active_bsp_rate_sqft"] if canonical_proj else None,
        "events": events,
        "pending_actions": pending,
        "recent_history": recent_history,
    }
