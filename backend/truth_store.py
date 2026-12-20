"""Canonical SQLite Truth Store (facts.db) with WAL mode.

Guarantees sub-5ms indexed read SLA for telephony and API endpoints.
Atomic ACID transactions for re-compilation.
"""

import contextlib
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from backend.reconciler import Reconciler

ROOT_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ROOT_DIR / "data" / "fixtures"

if os.environ.get("FACTS_DB_PATH"):
    DEFAULT_DB_PATH = Path(os.environ["FACTS_DB_PATH"])
elif os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    DEFAULT_DB_PATH = Path("/tmp/data/facts.db")
else:
    DEFAULT_DB_PATH = ROOT_DIR / "data" / "facts.db"


class TruthStore:
    def __init__(self, db_path: Path | None = None):
        if db_path is None:
            self.db_path = Path(DEFAULT_DB_PATH)
        else:
            self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()
        # Pre-seed on cold start if database is empty
        if not self.get_projects():
            self.seed_all_fixtures()

    @contextlib.contextmanager
    def get_connection(self):
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            yield conn
        finally:
            conn.close()

    def init_db(self):
        """Initializes tables and indexes."""
        with self.get_connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    project_name TEXT NOT NULL,
                    rera_registration_number TEXT,
                    promoter_name TEXT,
                    authority TEXT,
                    sanctioned_completion_date TEXT,
                    location TEXT,
                    active_bsp_rate_sqft INTEGER,
                    whatsapp_broadcast_text TEXT,
                    whatsapp_timestamp TEXT,
                    updated_at REAL,
                    version INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS typologies (
                    unit_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    tower TEXT,
                    name TEXT,
                    carpet_area_sqft REAL,
                    balcony_area_sqft REAL,
                    super_area_sqft REAL,
                    loading_percentage REAL,
                    carpet_efficiency_percentage REAL,
                    status TEXT,
                    bsp_rate_sqft INTEGER,
                    bsp_total INTEGER,
                    edc_idc_total INTEGER,
                    car_parking_total INTEGER,
                    open_parking_status TEXT,
                    open_parking_amount INTEGER,
                    club_total INTEGER,
                    ifms_total INTEGER,
                    plc_total INTEGER,
                    mandatory_additions_total INTEGER,
                    subtotal_before_tax INTEGER,
                    gst_rate_pct REAL,
                    gst_amount INTEGER,
                    stamp_duty_pct REAL,
                    stamp_duty_amount INTEGER,
                    total_taxes INTEGER,
                    total_all_inclusive INTEGER,
                    formatted_inr TEXT,
                    formatted_crores TEXT,
                    phonetic_speech_text TEXT,
                    FOREIGN KEY(project_id) REFERENCES projects(project_id)
                );

                CREATE TABLE IF NOT EXISTS reconciliation_diffs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    fact_type TEXT,
                    field_name TEXT,
                    brochure_val TEXT,
                    cost_sheet_val TEXT,
                    rera_val TEXT,
                    whatsapp_val TEXT,
                    resolved_val TEXT,
                    resolution_rule TEXT,
                    overruled_source TEXT,
                    FOREIGN KEY(project_id) REFERENCES projects(project_id)
                );

                CREATE TABLE IF NOT EXISTS negative_constraints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    constraint_type TEXT,
                    rule_text TEXT,
                    legal_reference TEXT,
                    active INTEGER DEFAULT 1,
                    FOREIGN KEY(project_id) REFERENCES projects(project_id)
                );

                CREATE INDEX IF NOT EXISTS idx_typologies_proj ON typologies(project_id);
                CREATE INDEX IF NOT EXISTS idx_diffs_proj ON reconciliation_diffs(project_id);
                CREATE INDEX IF NOT EXISTS idx_constraints_proj ON negative_constraints(project_id);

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
                    created_at REAL NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES projects(project_id)
                );
                CREATE INDEX IF NOT EXISTS idx_history_proj ON price_history(project_id, created_at DESC);
            """)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
            if "version" not in cols:
                conn.execute("ALTER TABLE projects ADD COLUMN version INTEGER NOT NULL DEFAULT 1")

    def save_reconciled_project(
        self,
        data: dict[str, Any],
        source: str = "recompile",
        actor_masked: str = "console",
        confirm_code: str | None = None,
        message_id: str | None = None,
    ):
        """Persists a complete reconciled project bundle + append-only price_history atomically."""
        with self.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self.save_reconciled_project_in_tx(
                    conn,
                    data,
                    source=source,
                    actor_masked=actor_masked,
                    confirm_code=confirm_code,
                    message_id=message_id,
                )
                conn.execute("COMMIT")
            except Exception:
                with contextlib.suppress(sqlite3.Error):
                    conn.execute("ROLLBACK")
                raise

    def save_reconciled_project_in_tx(
        self,
        conn: sqlite3.Connection,
        data: dict[str, Any],
        source: str = "recompile",
        actor_masked: str = "console",
        confirm_code: str | None = None,
        message_id: str | None = None,
    ):
        """Persists reconciled project bundle inside an active BEGIN IMMEDIATE transaction."""
        import uuid

        project_id = data["project_id"]
        now = time.time()
        new_bsp = data.get("active_bsp_rate_sqft", 0)
        already_logged = source == "whatsapp_webhook_already_logged"

        prev_row = conn.execute(
            "SELECT active_bsp_rate_sqft, version FROM projects WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        old_bsp = prev_row["active_bsp_rate_sqft"] if prev_row else 0
        has_history = conn.execute(
            "SELECT 1 FROM price_history WHERE project_id = ? LIMIT 1",
            (project_id,),
        ).fetchone()
        will_log_history = (not prev_row or not has_history or int(old_bsp) != int(new_bsp)) and not already_logged
        new_version = (int(prev_row["version"]) + (1 if will_log_history else 0)) if prev_row else 1

        # 1. Update project (increment optimistic lock version only when price_history advances)
        conn.execute(
            f"""
            INSERT INTO projects (
                project_id, project_name, rera_registration_number, promoter_name,
                authority, sanctioned_completion_date, location, active_bsp_rate_sqft,
                whatsapp_broadcast_text, whatsapp_timestamp, updated_at, version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(project_id) DO UPDATE SET
                project_name = excluded.project_name,
                rera_registration_number = excluded.rera_registration_number,
                promoter_name = excluded.promoter_name,
                authority = excluded.authority,
                sanctioned_completion_date = excluded.sanctioned_completion_date,
                location = excluded.location,
                active_bsp_rate_sqft = excluded.active_bsp_rate_sqft,
                whatsapp_broadcast_text = excluded.whatsapp_broadcast_text,
                whatsapp_timestamp = excluded.whatsapp_timestamp,
                updated_at = excluded.updated_at,
                version = {"projects.version + 1" if will_log_history else "projects.version"}
        """,
            (
                project_id,
                data.get("project_name", ""),
                data.get("rera_registration_number", ""),
                data.get("promoter_name", ""),
                data.get("authority", ""),
                data.get("sanctioned_completion_date", ""),
                data.get("location", ""),
                data.get("active_bsp_rate_sqft", 0),
                data.get("whatsapp_broadcast_text", ""),
                data.get("whatsapp_timestamp", ""),
                now,
            ),
        )

        # 2. Refresh typologies
        conn.execute("DELETE FROM typologies WHERE project_id = ?", (project_id,))
        for u in data.get("units", []):
            p = u["pricing"]
            conn.execute(
                """
                INSERT INTO typologies (
                    unit_id, project_id, tower, name, carpet_area_sqft, balcony_area_sqft,
                    super_area_sqft, loading_percentage, carpet_efficiency_percentage, status,
                    bsp_rate_sqft, bsp_total, edc_idc_total, car_parking_total,
                    open_parking_status, open_parking_amount, club_total, ifms_total,
                    plc_total, mandatory_additions_total, subtotal_before_tax,
                    gst_rate_pct, gst_amount, stamp_duty_pct, stamp_duty_amount,
                    total_taxes, total_all_inclusive, formatted_inr, formatted_crores,
                    phonetic_speech_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    u["unit_id"],
                    project_id,
                    u.get("tower", ""),
                    u.get("name", ""),
                    u["carpet_area_sqft"],
                    u["balcony_area_sqft"],
                    u["super_area_sqft"],
                    u["loading_percentage"],
                    u["carpet_efficiency_percentage"],
                    u["status"],
                    p["bsp_rate_sqft"],
                    p["bsp_total"],
                    p["edc_idc_total"],
                    p["car_parking_total"],
                    p["open_parking_status"],
                    p["open_parking_amount"],
                    p["club_total"],
                    p["ifms_total"],
                    p["plc_total"],
                    p["mandatory_additions_total"],
                    p["subtotal_before_tax"],
                    p["gst_rate_pct"],
                    p["gst_amount"],
                    p["stamp_duty_pct"],
                    p["stamp_duty_amount"],
                    p["total_taxes"],
                    p["total_all_inclusive"],
                    p["formatted_inr"],
                    p["formatted_crores"],
                    p["phonetic_speech_text"],
                ),
            )

        # 3. Refresh reconciliation diffs
        conn.execute("DELETE FROM reconciliation_diffs WHERE project_id = ?", (project_id,))
        for d in data.get("reconciliation_diffs", []):
            conn.execute(
                """
                INSERT INTO reconciliation_diffs (
                    project_id, fact_type, field_name, brochure_val, cost_sheet_val,
                    rera_val, whatsapp_val, resolved_val, resolution_rule, overruled_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    project_id,
                    d.get("fact_type", ""),
                    d.get("field_name", ""),
                    d.get("brochure_val", ""),
                    d.get("cost_sheet_val", ""),
                    d.get("rera_val", ""),
                    d.get("whatsapp_val", ""),
                    d.get("resolved_val", ""),
                    d.get("resolution_rule", ""),
                    d.get("overruled_source", ""),
                ),
            )

        # 4. Refresh negative constraints
        conn.execute("DELETE FROM negative_constraints WHERE project_id = ?", (project_id,))
        for c in data.get("negative_constraints", []):
            conn.execute(
                """
                INSERT INTO negative_constraints (
                    project_id, constraint_type, rule_text, legal_reference, active
                ) VALUES (?, ?, ?, ?, ?)
            """,
                (
                    project_id,
                    c.get("constraint_type", ""),
                    c.get("rule_text", ""),
                    c.get("legal_reference", ""),
                    1 if c.get("active", True) else 0,
                ),
            )

        # 5. Append-only price_history on BSP change, initial seed, or missing baseline row
        if will_log_history:
            conn.execute(
                """
                INSERT INTO price_history (
                    history_id, project_id, unit_type, field_name, old_value_dec, new_value_dec,
                    source, actor_masked, confirm_code, message_id, project_version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    str(uuid.uuid4()),
                    project_id,
                    "ALL",
                    "active_bsp_rate_sqft",
                    str(old_bsp),
                    str(new_bsp),
                    source,
                    actor_masked,
                    confirm_code,
                    message_id,
                    new_version,
                    now,
                ),
            )

    def get_price_history(self, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Returns append-only price_history entries newest-first."""
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM price_history WHERE project_id = ? ORDER BY project_version DESC, created_at DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def reset_project(self, project_id: str) -> dict[str, Any]:
        """Resets project to its original baseline fixtures on disk."""
        prj_dir = FIXTURES_DIR / project_id
        if not prj_dir.exists():
            raise FileNotFoundError(f"ERR_PROJECT_NOT_FOUND: Project fixtures not found for {project_id}")
        reconciler = Reconciler(prj_dir)
        reconciled = reconciler.reconcile()
        self.save_reconciled_project(reconciled)
        return reconciled

    def seed_all_fixtures(self):
        """Scans data/fixtures/ and compiles all projects into SQLite."""
        if not FIXTURES_DIR.exists():
            return
        for prj_dir in FIXTURES_DIR.iterdir():
            if prj_dir.is_dir() and (prj_dir / "rera.json").exists():
                reconciler = Reconciler(prj_dir)
                data = reconciler.reconcile()
                self.save_reconciled_project(data, source="seed", actor_masked="system")

    def recompile_project(
        self,
        project_id: str,
        live_whatsapp_text: str,
        cost_sheet_overrides: dict[str, Any] | None = None,
        source: str = "recompile",
        actor_masked: str = "console",
        commit_conn: sqlite3.Connection | None = None,
        use_llm: bool = True,
    ) -> dict[str, Any]:
        """Recompiles project incrementally on top of current stored SQLite state."""
        import re

        prj_dir = FIXTURES_DIR / project_id
        if not prj_dir.exists():
            raise FileNotFoundError(f"ERR_PROJECT_NOT_FOUND: Project fixtures not found for {project_id}")

        existing = (
            self._get_project_with_conn(commit_conn, project_id)
            if commit_conn is not None
            else self.get_project(project_id)
        )
        reconciler = Reconciler(prj_dir)
        reconciled = reconciler.reconcile(
            live_whatsapp_text,
            base_state=existing,
            cost_sheet_overrides=cost_sheet_overrides,
            use_llm=use_llm,
        )

        if existing and not reconciled.get("invalid_bsp_rate"):
            lifted_freeze = False
            lift_tokens_list: list[list[str]] = []
            for ru in reconciled.get("reopened_inventory", []):
                toks = []
                if ru.get("tower"):
                    toks.append(str(ru["tower"]).upper())
                if ru.get("typology"):
                    toks.append(str(ru["typology"]).upper().replace(" ", ""))
                if toks:
                    lift_tokens_list.append(toks)

            lift_match = re.search(
                r"(?:tower\s+([A-Za-z0-9]+))?[^\.\n]*?([1-5]\s*bhk)?[^\.\n]*?(?:open\s+for\s+booking|available\s+for\s+booking|reopened)",
                live_whatsapp_text,
                re.IGNORECASE,
            )
            if lift_match:
                toks = []
                if lift_match.group(1):
                    toks.append(f"TOWER {lift_match.group(1).upper()}")
                if lift_match.group(2):
                    toks.append(lift_match.group(2).upper().replace(" ", ""))
                lift_tokens_list.append(toks)

            existing_constraints = existing.get("negative_constraints", [])
            merged_constraints = list(reconciled.get("negative_constraints", []))
            seen = {(c.get("constraint_type"), c.get("rule_text")) for c in merged_constraints}

            for c in existing_constraints:
                ctype = c.get("constraint_type", "")
                rtext = c.get("rule_text", "")
                if (
                    ctype == "INVENTORY_FREEZE"
                    and lift_tokens_list
                    and any(not toks or all(tok in rtext.upper() for tok in toks) for toks in lift_tokens_list)
                ):
                    lifted_freeze = True
                    continue
                if ctype in ("INVENTORY_FREEZE", "COMMERCIAL_WITHDRAWAL", "STATUTORY_OVERRIDE_BLOCKED"):
                    key = (ctype, rtext)
                    if key not in seen:
                        merged_constraints.append(
                            {
                                "constraint_type": ctype,
                                "rule_text": rtext,
                                "legal_reference": c.get("legal_reference", ""),
                                "active": bool(c.get("active", 1)),
                            }
                        )
                        seen.add(key)

            reconciled["negative_constraints"] = merged_constraints
            if lifted_freeze:
                reconciled["changes_detected"] = True

            # Preserve prior SOLD_OUT statuses unless reopened
            prior_status_by_id = {u["unit_id"]: u.get("status", "AVAILABLE") for u in existing.get("units", [])}
            active_freezes = [
                c["rule_text"].upper() for c in merged_constraints if c.get("constraint_type") == "INVENTORY_FREEZE"
            ]
            for u in reconciled.get("units", []):
                udesc = f"{u.get('tower', '')} {u.get('name', '')}".upper()
                uid = u.get("unit_id", "").upper()
                is_reopened = any(toks and all(tok in udesc or tok in uid for tok in toks) for toks in lift_tokens_list)
                if is_reopened:
                    u["status"] = "AVAILABLE"
                    continue
                if u.get("status") != "SOLD_OUT" and prior_status_by_id.get(u["unit_id"]) == "SOLD_OUT":
                    u["status"] = "SOLD_OUT"
                if any(
                    all(tok in udesc or tok in uid for tok in re.findall(r"TOWER\s+[A-Z0-9]+|[1-5]BHK", ftext))
                    for ftext in active_freezes
                    if re.findall(r"TOWER\s+[A-Z0-9]+|[1-5]BHK", ftext)
                ):
                    u["status"] = "SOLD_OUT"

        if cost_sheet_overrides:
            reconciled["changes_detected"] = True

        # Only persist to SQLite if valid changes occurred (never on statutory block, invalid rate, or needs_review)
        if (
            reconciled.get("changes_detected")
            and not reconciled.get("statutory_override_blocked")
            and not reconciled.get("invalid_bsp_rate")
            and not reconciled.get("needs_review")
        ):
            if commit_conn is not None:
                self.save_reconciled_project_in_tx(commit_conn, reconciled, source=source, actor_masked=actor_masked)
            else:
                self.save_reconciled_project(reconciled, source=source, actor_masked=actor_masked)
        return reconciled

    def get_projects(self) -> list[dict[str, Any]]:
        """Returns list of all registered projects."""
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT project_id, project_name, rera_registration_number, location, active_bsp_rate_sqft, updated_at FROM projects ORDER BY project_id"
            ).fetchall()
            return [dict(r) for r in rows]

    def _get_project_with_conn(self, conn: sqlite3.Connection, project_id: str) -> dict[str, Any] | None:
        p_row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        if not p_row:
            return None
        res = dict(p_row)

        diff_rows = conn.execute("SELECT * FROM reconciliation_diffs WHERE project_id = ?", (project_id,)).fetchall()
        res["reconciliation_diffs"] = [dict(r) for r in diff_rows]

        constraint_rows = conn.execute(
            "SELECT * FROM negative_constraints WHERE project_id = ?", (project_id,)
        ).fetchall()
        res["negative_constraints"] = [dict(r) for r in constraint_rows]

        unit_rows = conn.execute(
            "SELECT * FROM typologies WHERE project_id = ? ORDER BY unit_id", (project_id,)
        ).fetchall()
        units = []
        for u in unit_rows:
            ud = dict(u)
            pricing = {
                k: ud.pop(k)
                for k in [
                    "bsp_rate_sqft",
                    "bsp_total",
                    "edc_idc_total",
                    "car_parking_total",
                    "open_parking_status",
                    "open_parking_amount",
                    "club_total",
                    "ifms_total",
                    "plc_total",
                    "mandatory_additions_total",
                    "subtotal_before_tax",
                    "gst_rate_pct",
                    "gst_amount",
                    "stamp_duty_pct",
                    "stamp_duty_amount",
                    "total_taxes",
                    "total_all_inclusive",
                    "formatted_inr",
                    "formatted_crores",
                    "phonetic_speech_text",
                ]
            }
            pricing["unspecified_items"] = []
            pricing["status"] = "STATUS_COMPLETE"
            ud["pricing"] = pricing
            units.append(ud)
        res["units"] = units
        return res

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        """Returns full project metadata, diffs, and negative constraints."""
        with self.get_connection() as conn:
            return self._get_project_with_conn(conn, project_id)

    def get_units(self, project_id: str) -> list[dict[str, Any]]:
        """Returns typologies for a project."""
        p = self.get_project(project_id)
        return p.get("units", []) if p else []

    def get_unit_pricing(self, project_id: str, unit_id: str) -> dict[str, Any] | None:
        """Sub-5ms direct indexed lookup of unit pricing breakdown and speech text."""
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM typologies WHERE project_id = ? AND unit_id = ?", (project_id, unit_id)
            ).fetchone()
            if not row:
                return None
            ud = dict(row)
            pricing = {
                k: ud.pop(k)
                for k in [
                    "bsp_rate_sqft",
                    "bsp_total",
                    "edc_idc_total",
                    "car_parking_total",
                    "open_parking_status",
                    "open_parking_amount",
                    "club_total",
                    "ifms_total",
                    "plc_total",
                    "mandatory_additions_total",
                    "subtotal_before_tax",
                    "gst_rate_pct",
                    "gst_amount",
                    "stamp_duty_pct",
                    "stamp_duty_amount",
                    "total_taxes",
                    "total_all_inclusive",
                    "formatted_inr",
                    "formatted_crores",
                    "phonetic_speech_text",
                ]
            }
            pricing["unspecified_items"] = []
            pricing["status"] = "STATUS_COMPLETE"
            ud["pricing"] = pricing
            return ud

    def export_db_snapshot(self) -> dict[str, Any]:
        """Exports complete facts.db contents as structured JSON."""
        with self.get_connection() as conn:
            projects = [dict(r) for r in conn.execute("SELECT * FROM projects").fetchall()]
            typologies = [dict(r) for r in conn.execute("SELECT * FROM typologies").fetchall()]
            diffs = [dict(r) for r in conn.execute("SELECT * FROM reconciliation_diffs").fetchall()]
            constraints = [dict(r) for r in conn.execute("SELECT * FROM negative_constraints").fetchall()]
            return {
                "database": "facts.db",
                "exported_at": time.time(),
                "tables": {
                    "projects": projects,
                    "typologies": typologies,
                    "reconciliation_diffs": diffs,
                    "negative_constraints": constraints,
                },
            }
