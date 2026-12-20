"""FastAPI router for PreDial Gate mounted inside Huvo Fact Engine."""

import csv
import io
import sqlite3
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

from backend.predial_gate import evaluate_csv_dry_run, evaluate_in_tx, normalize_phone, sanitize_csv_cell
from backend.predial_store import PreDialStore, hmac_phone

router = APIRouter()
PREDIAL_HTML = Path(__file__).resolve().parent.parent / "frontend" / "predial.html"


def get_predial_store() -> PreDialStore:
    return PreDialStore()


class EvaluateRequest(BaseModel):
    campaign_id: str = "CMP-GGM-01"
    entity_id: str | None = None
    caller_series: str | None = None
    call_type: str | None = None
    a2p_declared: bool | None = None
    phone: str
    call_time: str | float | int | None = None
    consent_type: str = "ENQUIRY_7D"
    proof_ref: str | None = None
    enquiry_at: str | float | int | None = None
    reserve_ttl_seconds: int | None = 1800


class DialCallbackRequest(BaseModel):
    receipt_id: str
    status: str


class OptOutRequest(BaseModel):
    phone: str
    entity_id: str = "ENT-APEX"
    reason: str = "DPDP user opt-out"


class ComplaintRequest(BaseModel):
    campaign_id: str = "CMP-GGM-01"
    phone: str
    operator_ai_flag: bool = False
    notes: str = ""


@router.get("/predial")
def serve_predial_ui():
    if not PREDIAL_HTML.exists():
        raise HTTPException(status_code=404, detail="predial.html not found")
    return FileResponse(PREDIAL_HTML)


@router.get("/api/v1/campaigns/{campaign_id}")
def get_campaign(campaign_id: str):
    pstore = get_predial_store()
    camp = pstore.get_campaign_summary(campaign_id)
    if not camp:
        raise HTTPException(status_code=404, detail="Campaign not found")
    conn = pstore.connect()
    try:
        rows = conn.execute(
            "SELECT receipt_id, campaign_id, phone_masked, decision, rule_code, reason, dial_state, dpdp_notice_required, jurisdiction, created_at FROM dial_decisions WHERE campaign_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 50",
            (campaign_id,),
        ).fetchall()
        decisions = [dict(r) for r in rows]
    finally:
        conn.close()
    return {"status": "success", "campaign": camp, "decisions": decisions}


@router.post("/api/v1/demo/reset")
def reset_demo():
    get_predial_store().reset_demo()
    return {"status": "success"}


@router.post("/api/v1/gate/evaluate")
def evaluate_gate(
    payload: EvaluateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    try:
        pstore = get_predial_store()
        with pstore.immediate_tx() as conn:
            code, body = evaluate_in_tx(
                conn,
                payload.model_dump(),
                idempotency_key=idempotency_key,
                dry_run=False,
            )
        return JSONResponse(status_code=code, content=body)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            raise HTTPException(status_code=503, detail="Database busy; retry")
        raise


@router.post("/api/v1/gate/csv")
async def evaluate_csv(request: Request, campaign_id: str = Query("CMP-GGM-01")):
    pstore = get_predial_store()
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="Provide csv_text JSON or raw CSV body.")
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        data = await request.json()
        csv_text = str(data.get("csv_text") or "")
        campaign_id = str(data.get("campaign_id") or campaign_id)
    else:
        csv_text = raw.decode("utf-8", errors="replace")
    if not csv_text.strip():
        raise HTTPException(status_code=400, detail="CSV body is empty.")
    return evaluate_csv_dry_run(pstore, csv_text, campaign_id=campaign_id)


@router.post("/api/v1/dial/callback")
def dial_callback(payload: DialCallbackRequest):
    new_state = payload.status.strip().upper()
    if new_state not in ("PLACED", "FAILED", "CANCELLED"):
        raise HTTPException(status_code=400, detail="status must be PLACED, FAILED, or CANCELLED")
    pstore = get_predial_store()
    with pstore.immediate_tx() as conn:
        row = conn.execute(
            "SELECT receipt_id FROM dial_decisions WHERE receipt_id = ?", (payload.receipt_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="receipt_id not found")
        conn.execute(
            "UPDATE dial_decisions SET dial_state = ?, reserve_expires_at = NULL, updated_at = ? WHERE receipt_id = ?",
            (new_state, time.time(), payload.receipt_id),
        )
    return {"status": "success", "receipt_id": payload.receipt_id, "dial_state": new_state}


@router.post("/api/v1/opt-out")
def log_opt_out(payload: OptOutRequest):
    e164, err, _ = normalize_phone(payload.phone)
    if err or not e164:
        raise HTTPException(status_code=400, detail="Invalid phone number")
    p_hmac = hmac_phone(e164)
    pstore = get_predial_store()
    with pstore.immediate_tx() as conn:
        conn.execute(
            """
            INSERT INTO opt_outs (phone_hmac, entity_id, reason, pii_deleted, created_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(phone_hmac) DO UPDATE SET reason = excluded.reason, created_at = excluded.created_at
            """,
            (p_hmac, payload.entity_id, payload.reason, time.time()),
        )
    return {"status": "success", "phone_hmac": p_hmac, "pii_deleted": True}


@router.post("/api/v1/complaints")
def log_complaint(payload: ComplaintRequest):
    e164, err, _ = normalize_phone(payload.phone)
    if err or not e164:
        raise HTTPException(status_code=400, detail="Invalid phone number")
    p_hmac = hmac_phone(e164)
    pstore = get_predial_store()
    now = time.time()
    with pstore.immediate_tx() as conn:
        camp = conn.execute("SELECT * FROM campaigns WHERE campaign_id = ?", (payload.campaign_id,)).fetchone()
        if not camp:
            raise HTTPException(status_code=404, detail="Campaign not found")
        conn.execute(
            """
            INSERT INTO complaints (
                complaint_id, entity_id, caller_series, campaign_id, phone_hmac, operator_ai_flag, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"cmp_{uuid.uuid4().hex[:10]}",
                camp["entity_id"],
                camp["caller_series"],
                payload.campaign_id,
                p_hmac,
                1 if payload.operator_ai_flag else 0,
                payload.notes,
                now,
            ),
        )
        cutoff = now - 10 * 86400
        comp = conn.execute(
            """
            SELECT COUNT(DISTINCT phone_hmac) AS uniq_cnt, MAX(operator_ai_flag) AS ai_flag
              FROM complaints WHERE entity_id = ? AND caller_series = ? AND created_at >= ?
            """,
            (camp["entity_id"], camp["caller_series"], cutoff),
        ).fetchone()
        uniq_cnt = int(comp["uniq_cnt"] or 0)
        ai_flag = bool(comp["ai_flag"])
        tripped = (uniq_cnt >= 3 and ai_flag) or uniq_cnt >= 5
        if tripped:
            conn.execute(
                "UPDATE campaigns SET cb_status = 'PAUSED', cb_reason = ?, updated_at = ? WHERE entity_id = ? AND caller_series = ?",
                (
                    f"Tripped: {uniq_cnt} unique complaints (ai_flag={ai_flag})",
                    now,
                    camp["entity_id"],
                    camp["caller_series"],
                ),
            )
    return {"status": "success", "unique_10d_complaints": uniq_cnt, "cb_tripped": tripped}


@router.post("/api/v1/campaigns/{campaign_id}/resume")
def resume_campaign(campaign_id: str):
    pstore = get_predial_store()
    with pstore.immediate_tx() as conn:
        camp = conn.execute(
            "SELECT entity_id, caller_series FROM campaigns WHERE campaign_id = ?", (campaign_id,)
        ).fetchone()
        if not camp:
            raise HTTPException(status_code=404, detail="Campaign not found")
        now = time.time()
        conn.execute(
            "DELETE FROM complaints WHERE entity_id = ? AND caller_series = ?",
            (camp["entity_id"], camp["caller_series"]),
        )
        conn.execute(
            "UPDATE campaigns SET cb_status = 'GREEN', cb_reason = NULL, updated_at = ? WHERE entity_id = ? AND caller_series = ?",
            (now, camp["entity_id"], camp["caller_series"]),
        )
    return {"status": "success", "campaign_id": campaign_id, "cb_status": "GREEN"}


@router.get("/api/v1/predial/audit/{phone}")
def audit_phone(phone: str):
    e164, err, _ = normalize_phone(phone)
    if err or not e164:
        raise HTTPException(status_code=400, detail="Invalid phone number")
    p_hmac = hmac_phone(e164)
    pstore = get_predial_store()
    conn = pstore.connect()
    try:
        rows = conn.execute(
            "SELECT receipt_id, campaign_id, decision, rule_code, reason, dial_state, dpdp_notice_required, jurisdiction, created_at FROM dial_decisions WHERE phone_hmac = ? ORDER BY created_at DESC, rowid DESC",
            (p_hmac,),
        ).fetchall()
        opt = conn.execute(
            "SELECT reason, pii_deleted, created_at FROM opt_outs WHERE phone_hmac = ?", (p_hmac,)
        ).fetchone()
    finally:
        conn.close()
    return {
        "status": "success",
        "phone_hmac": p_hmac,
        "opted_out": bool(opt),
        "decisions": [dict(r) for r in rows],
    }


@router.get("/api/v1/campaigns/{campaign_id}/export")
def export_campaign(campaign_id: str, format: str = Query("json")):
    pstore = get_predial_store()
    camp = pstore.get_campaign_summary(campaign_id)
    if not camp:
        raise HTTPException(status_code=404, detail="Campaign not found")
    conn = pstore.connect()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT receipt_id, campaign_id, entity_id, caller_series, phone_masked, decision, rule_code, reason, dial_state, dpdp_notice_required, jurisdiction, created_at FROM dial_decisions WHERE campaign_id = ? ORDER BY created_at DESC, rowid DESC",
                (campaign_id,),
            ).fetchall()
        ]
    finally:
        conn.close()

    if format.lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        headers = [
            "receipt_id",
            "campaign_id",
            "entity_id",
            "caller_series",
            "phone_masked",
            "decision",
            "rule_code",
            "reason",
            "dial_state",
            "dpdp_notice_required",
            "jurisdiction",
        ]
        writer.writerow(headers)
        for r in rows:
            writer.writerow([sanitize_csv_cell(r.get(h)) for h in headers])
        return PlainTextResponse(
            buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{campaign_id}_decisions.csv"'},
        )

    return JSONResponse(
        status_code=200,
        content={"status": "success", "campaign": camp, "decisions": rows},
        headers={"Content-Disposition": f'attachment; filename="{campaign_id}_dispute.json"'},
    )
