"""Deterministic 8-rule fail-fast pre-dial compliance gate."""

import csv
import hashlib
import io
import json
import re
import sqlite3
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from backend.predial_store import PreDialStore, hmac_phone, mask_phone

IST = ZoneInfo("Asia/Kolkata")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(val: Any) -> str:
    s = "" if val is None else str(val)
    if s.startswith(FORMULA_PREFIXES):
        return f"'{s}"
    return s


def normalize_phone(raw_phone: str) -> tuple[str | None, str | None, str]:
    """Returns (e164_phone, error_code, jurisdiction)."""
    raw = (raw_phone or "").strip()
    if not raw:
        return None, "INVALID_INPUT", "IN"
    if re.search(r"\d+(?:\.\d+)?[eE]\+\d+", raw):
        return None, "CORRUPTED_PHONE", "IN"

    cleaned = re.sub(r"[\s\-\(\)]", "", raw)
    if cleaned.startswith("+"):
        digits = cleaned[1:]
        if not digits.isdigit() or not (7 <= len(digits) <= 15):
            return None, "INVALID_INPUT", "IN"
        if digits.startswith("91") and len(digits) == 12 and digits[2] in "6789":
            return f"+{digits}", None, "IN"
        if digits.startswith("91"):
            return None, "INVALID_INPUT", "IN"
        return f"+{digits}", None, _jurisdiction_for_e164(f"+{digits}")

    if cleaned.isdigit():
        if len(cleaned) == 10 and cleaned[0] in "6789":
            return f"+91{cleaned}", None, "IN"
        if len(cleaned) == 12 and cleaned.startswith("91") and cleaned[2] in "6789":
            return f"+{cleaned}", None, "IN"
    return None, "INVALID_INPUT", "IN"


def _jurisdiction_for_e164(e164: str) -> str:
    if e164.startswith("+91"):
        return "IN"
    if e164.startswith("+971"):
        return "AE"
    if e164.startswith("+1"):
        return "US"
    if e164.startswith("+44"):
        return "UK"
    if e164.startswith("+65"):
        return "SG"
    return "INTL"


def parse_timestamp_utc(raw_ts: str | float | None, now_utc: datetime) -> tuple[datetime | None, str | None]:
    if raw_ts is None or (isinstance(raw_ts, str) and not raw_ts.strip()):
        return now_utc, None
    try:
        if isinstance(raw_ts, (int, float)):
            dt = datetime.fromtimestamp(float(raw_ts), tz=UTC)
        else:
            s = str(raw_ts).strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)
            dt = dt.replace(tzinfo=IST).astimezone(UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except Exception:
        return None, "INVALID_INPUT"

    if dt > now_utc + timedelta(minutes=5):
        return None, "INVALID_INPUT"
    return dt, None


def _parse_hhmm(hhmm: str) -> tuple[int, int]:
    parts = hhmm.strip().split(":")
    return int(parts[0]), int(parts[1])


def _canonical_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def evaluate_in_tx(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    idempotency_key: str | None = None,
    dry_run: bool = False,
    now_ts: float | None = None,
) -> tuple[int, dict[str, Any]]:
    now_epoch = now_ts if now_ts is not None else time.time()
    now_utc = datetime.fromtimestamp(now_epoch, tz=UTC)
    p_hash = _canonical_hash(payload)
    idempotency_key = (idempotency_key or "").strip() or None

    if idempotency_key and not dry_run:
        existing = conn.execute(
            "SELECT payload_hash, response_json FROM dial_decisions WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing:
            if existing["payload_hash"] != p_hash:
                return 409, {"detail": "Idempotency-Key reused with different payload."}
            return 200, json.loads(existing["response_json"])

    campaign_id = (payload.get("campaign_id") or "CMP-GGM-01").strip()
    camp_row = conn.execute("SELECT * FROM campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
    if not camp_row:
        return 404, {"detail": f"Campaign {campaign_id} not found."}
    camp = dict(camp_row)

    entity_id = (payload.get("entity_id") or camp["entity_id"]).strip()
    caller_series = (payload.get("caller_series") or camp["caller_series"]).strip()
    call_type = (payload.get("call_type") or camp["call_type"]).strip().upper()
    a2p_declared = (
        bool(payload["a2p_declared"])
        if "a2p_declared" in payload and payload["a2p_declared"] is not None
        else bool(camp["a2p_declared"])
    )

    receipt_id = f"rcpt_{uuid.uuid4().hex[:12]}"
    raw_phone = str(payload.get("phone") or "")

    def finalize(
        decision: str,
        rule_code: str,
        reason: str,
        *,
        phone_hmac: str = "",
        phone_masked: str = "***",
        dial_state: str = "NONE",
        reserve_expires_at: float | None = None,
        dpdp_notice_required: bool = False,
        jurisdiction: str = "IN",
    ) -> tuple[int, dict[str, Any]]:
        out = {
            "receipt_id": receipt_id,
            "campaign_id": campaign_id,
            "entity_id": entity_id,
            "caller_series": caller_series,
            "phone_masked": phone_masked,
            "decision": decision,
            "rule_code": rule_code,
            "reason": reason,
            "dial_state": dial_state,
            "dpdp_notice_required": dpdp_notice_required,
            "jurisdiction": jurisdiction,
            "dry_run": dry_run,
        }
        if not dry_run:
            conn.execute(
                """
                INSERT INTO dial_decisions (
                    receipt_id, idempotency_key, payload_hash, campaign_id, entity_id, caller_series,
                    phone_hmac, phone_masked, decision, rule_code, reason, dial_state,
                    reserve_expires_at, dpdp_notice_required, jurisdiction, response_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt_id,
                    idempotency_key,
                    p_hash,
                    campaign_id,
                    entity_id,
                    caller_series,
                    phone_hmac,
                    phone_masked,
                    decision,
                    rule_code,
                    reason,
                    dial_state,
                    reserve_expires_at,
                    1 if dpdp_notice_required else 0,
                    jurisdiction,
                    json.dumps(out),
                    call_dt_utc.timestamp() if "call_dt_utc" in locals() and call_dt_utc is not None else now_epoch,
                    now_epoch,
                ),
            )
        return 200, out

    # 1. INVALID_INPUT (phone + E+ corruption + timestamp)
    e164, phone_err, jurisdiction = normalize_phone(raw_phone)
    if phone_err == "CORRUPTED_PHONE":
        return finalize(
            "BLOCK", "CORRUPTED_PHONE", "Phone contains Excel scientific notation (E+).", phone_masked=raw_phone[:12]
        )
    if phone_err or not e164:
        return finalize("BLOCK", "INVALID_INPUT", "Malformed phone number.", phone_masked=raw_phone[:12] or "***")

    p_hmac = hmac_phone(e164)
    p_mask = mask_phone(e164)

    call_dt_utc, ts_err = parse_timestamp_utc(payload.get("call_time"), now_utc)
    if ts_err or call_dt_utc is None:
        return finalize(
            "BLOCK",
            "INVALID_INPUT",
            "Invalid or future (>5m) call_time timestamp.",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    # 2. CB_TRIPPED (entity_id + caller_series rolling 10d unique complaints)
    cutoff_10d = now_epoch - 10 * 86400
    comp = conn.execute(
        """
        SELECT COUNT(DISTINCT phone_hmac) AS uniq_cnt,
               MAX(operator_ai_flag) AS ai_flag
          FROM complaints
         WHERE entity_id = ? AND caller_series = ? AND created_at >= ?
        """,
        (entity_id, caller_series, cutoff_10d),
    ).fetchone()
    uniq_cnt = int(comp["uniq_cnt"] or 0) if comp else 0
    ai_flag = bool(comp["ai_flag"]) if comp else False
    tripped_now = (uniq_cnt >= 3 and ai_flag) or uniq_cnt >= 5
    if camp["cb_status"] == "PAUSED" or tripped_now:
        if tripped_now and camp["cb_status"] != "PAUSED" and not dry_run:
            conn.execute(
                "UPDATE campaigns SET cb_status = 'PAUSED', cb_reason = ?, updated_at = ? WHERE entity_id = ? AND caller_series = ?",
                (f"Tripped: {uniq_cnt} unique complaints (ai_flag={ai_flag})", now_epoch, entity_id, caller_series),
            )
        return finalize(
            "BLOCK",
            "CB_TRIPPED",
            f"Circuit breaker active for {entity_id}/{caller_series} ({uniq_cnt} unique 10d complaints).",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    # 3. GLOBAL_OPT_OUT
    opt = conn.execute("SELECT reason FROM opt_outs WHERE phone_hmac = ?", (p_hmac,)).fetchone()
    if opt:
        return finalize(
            "BLOCK",
            "GLOBAL_OPT_OUT",
            f"Number suppressed via HMAC opt-out ({opt['reason']}).",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    # 4. OUTSIDE_CALLING_HOURS (IST + 5-min connect buffer)
    call_ist = call_dt_utc.astimezone(IST)
    sh, sm = _parse_hhmm(camp["window_start_ist"])
    eh, em = _parse_hhmm(camp["window_end_ist"])
    start_dt = call_ist.replace(hour=sh, minute=sm, second=0, microsecond=0)
    end_dt = call_ist.replace(hour=eh, minute=em, second=0, microsecond=0) - timedelta(minutes=5)
    if call_ist < start_dt or call_ist >= end_dt:
        return finalize(
            "BLOCK",
            "OUTSIDE_CALLING_HOURS",
            f"Call at {call_ist.strftime('%H:%M IST')} is outside {camp['window_start_ist']}-{camp['window_end_ist']} IST (5-min buffer).",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    # 5. A2P_UNDECLARED
    if (not a2p_declared) or (caller_series == "10DIGIT"):
        return finalize(
            "BLOCK",
            "A2P_UNDECLARED",
            f"Blocked undeclared A2P {call_type} call on {caller_series} series.",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    # 6. FREQ_CAP_EXCEEDED (active RESERVE / 30m burst + 24h PLACED cap)
    eval_ts = call_dt_utc.timestamp()
    active_res = conn.execute(
        """
        SELECT receipt_id FROM dial_decisions
         WHERE phone_hmac = ? AND dial_state = 'RESERVED' AND reserve_expires_at > ?
         LIMIT 1
        """,
        (p_hmac, eval_ts),
    ).fetchone()
    if active_res:
        return finalize(
            "BLOCK",
            "FREQ_CAP_EXCEEDED",
            "Active dial reservation already exists (30m portal burst lock).",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    recent_placed = conn.execute(
        """
        SELECT receipt_id FROM dial_decisions
         WHERE phone_hmac = ? AND dial_state = 'PLACED' AND created_at >= ? AND created_at <= ?
         LIMIT 1
        """,
        (p_hmac, eval_ts - 1800, eval_ts + 300),
    ).fetchone()
    if recent_placed:
        return finalize(
            "BLOCK",
            "FREQ_CAP_EXCEEDED",
            "Duplicate portal burst blocked within 30 minutes of placed call.",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    placed_24h = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM dial_decisions
         WHERE phone_hmac = ? AND dial_state = 'PLACED' AND created_at >= ?
        """,
        (p_hmac, eval_ts - 86400),
    ).fetchone()
    if placed_24h and int(placed_24h["cnt"]) >= int(camp["daily_cap"]):
        return finalize(
            "BLOCK",
            "FREQ_CAP_EXCEEDED",
            f"24h placed call cap ({camp['daily_cap']}) reached.",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    # 7. MISSING_PROOF / ENQUIRY_EXPIRED -> ROUTE_TO_WHATSAPP (+ NRI jurisdiction routing)
    consent_type = (payload.get("consent_type") or "ENQUIRY_7D").strip().upper()
    proof_ref = (payload.get("proof_ref") or "").strip()

    if jurisdiction != "IN" and not proof_ref:
        return finalize(
            "ROUTE_TO_WHATSAPP",
            "MISSING_PROOF",
            f"NRI number ({jurisdiction}) routed to WhatsApp consent flow.",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    if not proof_ref:
        return finalize(
            "ROUTE_TO_WHATSAPP",
            "MISSING_PROOF",
            "Missing verifiable enquiry/consent proof_ref.",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    if consent_type in ("ENQUIRY_7D", "RENEWED_7D"):
        enq_raw = payload.get("enquiry_at")
        if not enq_raw:
            return finalize(
                "ROUTE_TO_WHATSAPP",
                "MISSING_PROOF",
                "Missing enquiry_at timestamp for 7-day consent check.",
                phone_hmac=p_hmac,
                phone_masked=p_mask,
                jurisdiction=jurisdiction,
            )
        enq_dt_utc, enq_err = parse_timestamp_utc(enq_raw, call_dt_utc)
        if enq_err or enq_dt_utc is None:
            return finalize(
                "BLOCK",
                "INVALID_INPUT",
                "Invalid or future (>5m) enquiry_at timestamp.",
                phone_hmac=p_hmac,
                phone_masked=p_mask,
                jurisdiction=jurisdiction,
            )
        if (call_dt_utc - enq_dt_utc) > timedelta(hours=168):
            return finalize(
                "ROUTE_TO_WHATSAPP",
                "ENQUIRY_EXPIRED",
                "Enquiry consent exceeded 168h (7-day) window.",
                phone_hmac=p_hmac,
                phone_masked=p_mask,
                jurisdiction=jurisdiction,
            )
    elif consent_type != "EXISTING_CUSTOMER":
        return finalize(
            "ROUTE_TO_WHATSAPP",
            "MISSING_PROOF",
            f"Unsupported consent_type '{consent_type}'.",
            phone_hmac=p_hmac,
            phone_masked=p_mask,
            jurisdiction=jurisdiction,
        )

    # 8. PASS -> ALLOW + RESERVE (30m burst lock / short TTL)
    reserve_ttl = int(payload.get("reserve_ttl_seconds") or 1800)
    return finalize(
        "ALLOW",
        "PASS",
        f"All 8 compliance checks passed ({consent_type}, {jurisdiction}).",
        phone_hmac=p_hmac,
        phone_masked=p_mask,
        dial_state="RESERVED",
        reserve_expires_at=eval_ts + reserve_ttl,
        dpdp_notice_required=True,
        jurisdiction=jurisdiction,
    )


def evaluate_csv_dry_run(store: PreDialStore, csv_text: str, campaign_id: str = "CMP-GGM-01") -> dict[str, Any]:
    cleaned = csv_text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(cleaned))
    norm_headers = {h.strip().lower() for h in (reader.fieldnames or []) if h and h.strip()}
    required_headers = {"phone", "call_time", "consent_type", "proof_ref", "enquiry_at"}
    missing_headers = sorted(required_headers - norm_headers)
    if not norm_headers or missing_headers:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Missing required CSV headers: {', '.join(missing_headers)}. "
                "Required: phone, call_time, consent_type, proof_ref, enquiry_at."
            ),
        )
    results: list[dict[str, Any]] = []
    counts = {"ALLOW": 0, "ROUTE_TO_WHATSAPP": 0, "BLOCK": 0}

    with store.immediate_tx() as conn:
        for row in reader:
            norm_row = {k.strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
            if "campaign_id" not in norm_row or not norm_row["campaign_id"]:
                norm_row["campaign_id"] = campaign_id
            _, res = evaluate_in_tx(conn, norm_row, dry_run=True)
            results.append(res)
            dec = res.get("decision", "BLOCK")
            counts[dec] = counts.get(dec, 0) + 1

    return {"status": "success", "dry_run": True, "counts": counts, "results": results}
