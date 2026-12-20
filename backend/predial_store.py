"""SQLite WAL store and HMAC-SHA256 suppression helpers for PreDial Gate."""

import hashlib
import hmac
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DEFAULT_PEPPER = "predial-gate-local-dev-pepper"


def get_db_path() -> Path:
    explicit = os.environ.get("PREDIAL_DB_PATH", "").strip()
    if explicit:
        return Path(explicit)
    if os.environ.get("VERCEL", "").strip() == "1":
        return Path("/tmp/predial_gate.db")
    return Path(__file__).resolve().parent / "data" / "predial_gate.db"


def get_server_pepper() -> bytes:
    return (os.environ.get("PREDIAL_PEPPER") or DEFAULT_PEPPER).encode("utf-8")


def hmac_phone(e164_phone: str) -> str:
    return hmac.new(get_server_pepper(), e164_phone.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_phone(e164_phone: str) -> str:
    if len(e164_phone) <= 6:
        return "***"
    return f"{e164_phone[:3]}••••{e164_phone[-4:]}"


class PreDialStore:
    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self.seed_defaults_if_empty()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def immediate_tx(self):
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS campaigns (
                    campaign_id TEXT PRIMARY KEY,
                    entity_id TEXT NOT NULL,
                    entity_name TEXT NOT NULL,
                    caller_series TEXT NOT NULL DEFAULT '1600',
                    call_type TEXT NOT NULL DEFAULT 'SERVICE',
                    a2p_declared INTEGER NOT NULL DEFAULT 1,
                    window_start_ist TEXT NOT NULL DEFAULT '09:00',
                    window_end_ist TEXT NOT NULL DEFAULT '20:00',
                    daily_cap INTEGER NOT NULL DEFAULT 2,
                    cb_status TEXT NOT NULL DEFAULT 'GREEN',
                    cb_reason TEXT,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS opt_outs (
                    phone_hmac TEXT PRIMARY KEY,
                    entity_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    pii_deleted INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS complaints (
                    complaint_id TEXT PRIMARY KEY,
                    entity_id TEXT NOT NULL,
                    caller_series TEXT NOT NULL,
                    campaign_id TEXT NOT NULL,
                    phone_hmac TEXT NOT NULL,
                    operator_ai_flag INTEGER NOT NULL DEFAULT 0,
                    notes TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_complaints_scope
                    ON complaints(entity_id, caller_series, created_at DESC);

                CREATE TABLE IF NOT EXISTS dial_decisions (
                    receipt_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    payload_hash TEXT,
                    campaign_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    caller_series TEXT NOT NULL,
                    phone_hmac TEXT NOT NULL,
                    phone_masked TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    rule_code TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    dial_state TEXT NOT NULL,
                    reserve_expires_at REAL,
                    dpdp_notice_required INTEGER NOT NULL DEFAULT 0,
                    jurisdiction TEXT NOT NULL DEFAULT 'IN',
                    response_json TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_decisions_phone
                    ON dial_decisions(phone_hmac, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_decisions_campaign
                    ON dial_decisions(campaign_id, created_at DESC);
                """
            )
        finally:
            conn.close()

    def seed_defaults_if_empty(self) -> None:
        with self.immediate_tx() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM campaigns").fetchone()
            if row and int(row["cnt"]) > 0:
                return
            now = time.time()
            conn.execute(
                """
                INSERT INTO campaigns (
                    campaign_id, entity_id, entity_name, caller_series, call_type,
                    a2p_declared, window_start_ist, window_end_ist, daily_cap, cb_status, cb_reason, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "CMP-GGM-01",
                    "ENT-APEX",
                    "Apex Realty Pvt Ltd",
                    "1600",
                    "SERVICE",
                    1,
                    "09:00",
                    "20:00",
                    2,
                    "GREEN",
                    None,
                    now,
                ),
            )

    def reset_demo(self) -> None:
        with self.immediate_tx() as conn:
            conn.execute("DELETE FROM dial_decisions")
            conn.execute("DELETE FROM complaints")
            conn.execute("DELETE FROM opt_outs")
            conn.execute("DELETE FROM campaigns")
        self.seed_defaults_if_empty()

    def get_campaign_summary(self, campaign_id: str = "CMP-GGM-01") -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
            if not row:
                return None
            c = dict(row)
            cutoff = time.time() - 10 * 86400
            comp = conn.execute(
                """
                SELECT COUNT(DISTINCT phone_hmac) AS uniq_phones,
                       MAX(operator_ai_flag) AS has_ai_flag
                  FROM complaints
                 WHERE entity_id = ? AND caller_series = ? AND created_at >= ?
                """,
                (c["entity_id"], c["caller_series"], cutoff),
            ).fetchone()
            c["rolling_10d_unique_complaints"] = int(comp["uniq_phones"] or 0) if comp else 0
            c["has_ai_flag"] = bool(comp["has_ai_flag"]) if comp else False
            return c
        finally:
            conn.close()
