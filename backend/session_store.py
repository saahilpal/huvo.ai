"""Session storage lifecycle, TTL cleanup, and cold-start snapshot rehydration.

Provides:
- Strict UUID validation for session IDs.
- Bounded LRU + TTL cleanup of per-session SQLite databases so random UUIDs
  cannot exhaust disk space.
- Encrypt-then-MAC (SHA-256 stream + HMAC-SHA256) HttpOnly cookie snapshots
  so a Vercel serverless cold start between 'BSP 8900' and 'CONFIRM <pin>'
  transparently rehydrates the session SQLite DB without losing pending PINs.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
import zlib
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status

from backend.truth_store import TruthStore
from backend.whatsapp_webhook import _get_db_conn, ensure_webhook_schema

SESSION_TTL_SECONDS = 1800  # 30 minutes idle TTL
MAX_SESSION_STORES = 64
SNAPSHOT_COOKIE_NAME = "huvo_sim_state"


def validate_session_uuid(raw_sid: str) -> str:
    """Validate and normalize a session ID as a canonical UUID string."""
    try:
        return str(uuid.UUID(raw_sid.strip()))
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_INVALID_SESSION_ID",
                "message": "X-Session-ID must be a valid UUID.",
                "actionable_remedy": "Provide a valid UUID v4 in X-Session-ID or omit it for canonical store.",
            },
        )


def _unlink_db_artifacts(db_file: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        target = Path(f"{db_file}{suffix}")
        try:
            if target.exists():
                target.unlink()
        except OSError:
            pass


def cleanup_expired_sessions(
    session_dir: Path,
    in_memory: OrderedDict[str, TruthStore],
    max_sessions: int = MAX_SESSION_STORES,
    ttl_seconds: int = SESSION_TTL_SECONDS,
) -> None:
    """Remove expired session DBs and enforce the max session cap."""
    now = time.time()
    if not session_dir.exists():
        return

    db_files: list[tuple[float, Path]] = []
    for p in session_dir.glob("*.db"):
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if (now - mtime) > ttl_seconds:
            sid = p.stem
            in_memory.pop(sid, None)
            _unlink_db_artifacts(p)
        else:
            db_files.append((mtime, p))

    # Enforce hard cap on total session files on disk
    if len(db_files) > max_sessions:
        db_files.sort(key=lambda item: item[0])
        excess = len(db_files) - max_sessions
        for _, old_path in db_files[:excess]:
            in_memory.pop(old_path.stem, None)
            _unlink_db_artifacts(old_path)


def _derive_keystream(secret: str, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(secret.encode("utf-8") + b":enc:" + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def seal_session_snapshot(snapshot: dict[str, Any], secret: str) -> str:
    """Compress and Encrypt-then-MAC a session snapshot dict into a URL-safe token."""
    raw_json = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    plaintext = zlib.compress(raw_json, level=9)
    nonce = secrets.token_bytes(16)
    stream = _derive_keystream(secret, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream, strict=True))
    mac = hmac.new(
        secret.encode("utf-8"),
        b"huvo-snap-v2:" + nonce + ciphertext,
        hashlib.sha256,
    ).digest()
    blob = nonce + mac + ciphertext
    return base64.urlsafe_b64encode(blob).decode("ascii")


def unseal_session_snapshot(
    token: str,
    expected_session_id: str,
    secrets_list: list[str],
) -> tuple[dict[str, Any] | None, bool]:
    """Verify, decrypt & decompress a snapshot token. Returns (snapshot_dict, is_expired)."""
    if not token or not secrets_list:
        return None, False
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
    except Exception:
        return None, False
    if len(blob) < 49:  # 16 nonce + 32 mac + >=1 byte payload
        return None, False

    nonce = blob[:16]
    mac = blob[16:48]
    ciphertext = blob[48:]

    for secret in secrets_list:
        expected_mac = hmac.new(
            secret.encode("utf-8"),
            b"huvo-snap-v2:" + nonce + ciphertext,
            hashlib.sha256,
        ).digest()
        if hmac.compare_digest(mac, expected_mac):
            stream = _derive_keystream(secret, nonce, len(ciphertext))
            plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True))
            try:
                decompressed = zlib.decompress(plaintext)
                data = json.loads(decompressed.decode("utf-8"))
            except Exception:
                return None, False
            if data.get("session_id") != expected_session_id:
                return None, False
            expires_at = float(data.get("expires_at", 0))
            if time.time() > expires_at:
                return None, True
            return data, False
    return None, False


def export_session_snapshot(store: TruthStore, session_id: str) -> dict[str, Any]:
    """Export minimal mutable session state for cold-start survival."""
    ensure_webhook_schema(store.db_path)
    conn = _get_db_conn(store.db_path)
    try:
        proj_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT project_id, active_bsp_rate_sqft, version, updated_at FROM projects"
            ).fetchall()
        ]
        typo_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT unit_id, project_id, bsp_rate_sqft, bsp_total, edc_idc_total, "
                "car_parking_total, club_total, ifms_total, plc_total, "
                "mandatory_additions_total, subtotal_before_tax, gst_amount, "
                "stamp_duty_amount, total_taxes, total_all_inclusive, "
                "formatted_inr, formatted_crores, phonetic_speech_text "
                "FROM typologies"
            ).fetchall()
        ]
        pending_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT action_id, sender_e164, project_id, unit_type, field_name, old_value_dec, "
                "new_value_dec, expected_version, confirm_code, is_fat_finger, attempts, status, "
                "created_at, expires_at, resolved_at, staging_message_id "
                "FROM whatsapp_pending_actions WHERE status = 'PENDING' ORDER BY created_at DESC LIMIT 10"
            ).fetchall()
        ]
        history_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT history_id, project_id, unit_type, field_name, old_value_dec, new_value_dec, "
                "source, actor_masked, confirm_code, message_id, project_version, created_at "
                "FROM price_history WHERE source != 'seed' ORDER BY created_at DESC LIMIT 5"
            ).fetchall()
        ]
        event_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT provider, message_id, sender_e164, project_id, "
                "substr(raw_text, 1, 160) AS raw_text, outcome, "
                "http_status, substr(reply_preview, 1, 160) AS reply_preview, received_at, "
                "outbound_wamid, reply_http_status, substr(reply_error, 1, 160) AS reply_error, delivery_status "
                "FROM whatsapp_webhook_events ORDER BY received_at DESC LIMIT 5"
            ).fetchall()
        ]
        wizard_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT sender_e164, step, project_id, field_name, target_unit, draft_value, updated_at, expires_at "
                "FROM whatsapp_wizard_state"
            ).fetchall()
        ]
    finally:
        conn.close()

    return {
        "v": 1,
        "session_id": session_id,
        "expires_at": time.time() + SESSION_TTL_SECONDS,
        "projects": proj_rows,
        "typologies": typo_rows,
        "pending_actions": pending_rows,
        "price_history": history_rows,
        "events": event_rows,
        "wizard_states": wizard_rows,
    }


def snapshot_should_rehydrate(store: TruthStore, snapshot: dict[str, Any]) -> bool:
    """Return True if the signed snapshot is strictly newer than the local session DB."""
    conn = _get_db_conn(store.db_path)
    try:
        local_rows = {
            r["project_id"]: (int(r["version"] or 1), float(r["updated_at"] or 0.0))
            for r in conn.execute("SELECT project_id, version, updated_at FROM projects").fetchall()
        }
        for p in snapshot.get("projects", []):
            pid = p.get("project_id")
            if not pid or pid not in local_rows:
                return True
            local_ver, local_ts = local_rows[pid]
            snap_ver = int(p.get("version") or 1)
            snap_ts = float(p.get("updated_at") or 0.0)
            if snap_ver > local_ver:
                return True
            if snap_ver == 1 and local_ver > 1 and snap_ts > local_ts:
                return True
            if snap_ver == local_ver and snap_ts > local_ts + 0.001:
                return True
        return False
    finally:
        conn.close()


def rehydrate_session_store(store: TruthStore, snapshot: dict[str, Any]) -> None:
    """Rehydrate a fresh SQLite TruthStore from a verified cold-start snapshot."""
    ensure_webhook_schema(store.db_path)
    snap_hist_projects = {h.get("project_id") for h in snapshot.get("price_history", []) if h.get("source") != "seed"}
    for p in snapshot.get("projects", []):
        if int(p.get("version") or 1) == 1 and p.get("project_id") not in snap_hist_projects:
            local_proj = store.get_project(p["project_id"])
            if local_proj and int(local_proj.get("version") or 1) > 1:
                store.reset_project(p["project_id"])
    conn = _get_db_conn(store.db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for p in snapshot.get("projects", []):
            conn.execute(
                "UPDATE projects SET active_bsp_rate_sqft = ?, version = ?, updated_at = ? WHERE project_id = ?",
                (p["active_bsp_rate_sqft"], p["version"], p["updated_at"], p["project_id"]),
            )

        for t in snapshot.get("typologies", []):
            conn.execute(
                """
                UPDATE typologies SET
                    bsp_rate_sqft = ?, bsp_total = ?, edc_idc_total = ?, car_parking_total = ?,
                    club_total = ?, ifms_total = ?, plc_total = ?, mandatory_additions_total = ?,
                    subtotal_before_tax = ?, gst_amount = ?, stamp_duty_amount = ?, total_taxes = ?,
                    total_all_inclusive = ?, formatted_inr = ?, formatted_crores = ?,
                    phonetic_speech_text = ?
                WHERE project_id = ? AND unit_id = ?
                """,
                (
                    t["bsp_rate_sqft"],
                    t["bsp_total"],
                    t["edc_idc_total"],
                    t["car_parking_total"],
                    t["club_total"],
                    t["ifms_total"],
                    t["plc_total"],
                    t["mandatory_additions_total"],
                    t["subtotal_before_tax"],
                    t["gst_amount"],
                    t["stamp_duty_amount"],
                    t["total_taxes"],
                    t["total_all_inclusive"],
                    t["formatted_inr"],
                    t["formatted_crores"],
                    t["phonetic_speech_text"],
                    t["project_id"],
                    t["unit_id"],
                ),
            )

        for pa in snapshot.get("pending_actions", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO whatsapp_pending_actions (
                    action_id, sender_e164, project_id, unit_type, field_name, old_value_dec,
                    new_value_dec, expected_version, confirm_code, is_fat_finger, attempts,
                    status, created_at, expires_at, resolved_at, staging_message_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pa["action_id"],
                    pa["sender_e164"],
                    pa["project_id"],
                    pa["unit_type"],
                    pa["field_name"],
                    pa["old_value_dec"],
                    pa["new_value_dec"],
                    pa["expected_version"],
                    pa["confirm_code"],
                    pa["is_fat_finger"],
                    pa["attempts"],
                    pa["status"],
                    pa["created_at"],
                    pa["expires_at"],
                    pa["resolved_at"],
                    pa.get("staging_message_id"),
                ),
            )

        min_rehydrated_by_project: dict[str, float] = {}
        for h in snapshot.get("price_history", []):
            conn.execute(
                """
                INSERT OR IGNORE INTO price_history (
                    history_id, project_id, unit_type, field_name, old_value_dec, new_value_dec,
                    source, actor_masked, confirm_code, message_id, project_version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    h["history_id"],
                    h["project_id"],
                    h["unit_type"],
                    h["field_name"],
                    h["old_value_dec"],
                    h["new_value_dec"],
                    h["source"],
                    h["actor_masked"],
                    h["confirm_code"],
                    h["message_id"],
                    h["project_version"],
                    h["created_at"],
                ),
            )
            pid = h["project_id"]
            ts = float(h["created_at"])
            if pid not in min_rehydrated_by_project or ts < min_rehydrated_by_project[pid]:
                min_rehydrated_by_project[pid] = ts

        for pid, min_ts in min_rehydrated_by_project.items():
            conn.execute(
                "UPDATE price_history SET created_at = MIN(created_at, ?) WHERE project_id = ? AND source = 'seed'",
                (min_ts - 1.0, pid),
            )

        for ev in snapshot.get("events", []):
            conn.execute(
                """
                INSERT OR IGNORE INTO whatsapp_webhook_events (
                    provider, message_id, sender_e164, project_id, raw_text, outcome,
                    http_status, reply_preview, received_at, outbound_wamid,
                    reply_http_status, reply_error, delivery_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev["provider"],
                    ev["message_id"],
                    ev["sender_e164"],
                    ev["project_id"],
                    ev["raw_text"],
                    ev["outcome"],
                    ev["http_status"],
                    ev["reply_preview"],
                    ev["received_at"],
                    ev.get("outbound_wamid"),
                    ev.get("reply_http_status"),
                    ev.get("reply_error"),
                    ev.get("delivery_status"),
                ),
            )

        for wz in snapshot.get("wizard_states", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO whatsapp_wizard_state (
                    sender_e164, step, project_id, field_name, target_unit, draft_value, updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wz["sender_e164"],
                    wz["step"],
                    wz.get("project_id"),
                    wz.get("field_name"),
                    wz.get("target_unit"),
                    wz.get("draft_value"),
                    wz["updated_at"],
                    wz["expires_at"],
                ),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
