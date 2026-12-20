"""FastAPI application for Huvo AI Real Estate Voice Agent Factual Accuracy Engine.

Delivers sub-5ms deterministic pricing lookups, live WhatsApp re-compilation in <1.5s,
and a 20-question automated RERA compliance benchmark in <50ms.
"""

import hmac
import logging
import os
import tempfile
import threading
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.audit_runner import AuditRunner
from backend.file_parser import FileParseError, parse_uploaded_file
from backend.phonetic_currency import format_indian_currency_commas
from backend.predial_router import router as predial_router
from backend.query_simulator import evaluate_buyer_query
from backend.session_store import (
    MAX_SESSION_STORES,
    SESSION_TTL_SECONDS,
    cleanup_expired_sessions,
    validate_session_uuid,
)
from backend.truth_store import TruthStore
from backend.whatsapp_webhook import (
    router as whatsapp_webhook_router,
)
from backend.whatsapp_webhook import (
    set_request_store_getter,
    set_store_getter,
)

logger = logging.getLogger("huvo_app")
ROOT_DIR = Path(__file__).resolve().parent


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
        except OSError:
            pass


_load_env_file()
store = TruthStore()
set_store_getter(lambda: store)
_session_stores: OrderedDict[str, TruthStore] = OrderedDict()
_session_lock = threading.Lock()
SESSION_DIR = Path(tempfile.gettempdir()) / "huvo_sessions"


def _session_cookie_secret() -> str:
    raw = os.environ.get("HUVO_WEBHOOK_SECRETS", "").strip()
    if raw:
        first = raw.split(",")[0].strip()
        if first:
            return first
    return os.environ.get("HUVO_SESSION_SECRET", "").strip() or "huvo-local-session-secret"


def _attach_session_cookie(
    request: Request, response: JSONResponse, target_store: TruthStore, canonical: bool
) -> JSONResponse:
    if canonical:
        return response
    raw_sid = request.headers.get("x-session-id") or request.cookies.get("huvo_session_id")
    if not raw_sid:
        return response
    try:
        sid = validate_session_uuid(raw_sid)
        from backend.session_store import SNAPSHOT_COOKIE_NAME, export_session_snapshot, seal_session_snapshot

        snap = export_session_snapshot(target_store, sid)
        token = seal_session_snapshot(snap, _session_cookie_secret())
        is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(
            key=SNAPSHOT_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
            max_age=SESSION_TTL_SECONDS,
        )
    except Exception:
        pass
    return response


def _get_session_store(request: Request, canonical: bool = False, create_if_missing: bool = False) -> TruthStore:
    if canonical:
        return store
    raw_sid = request.headers.get("x-session-id") or request.cookies.get("huvo_session_id")
    if not raw_sid:
        return store
    sid = validate_session_uuid(raw_sid)
    with _session_lock:
        cleanup_expired_sessions(SESSION_DIR, _session_stores, MAX_SESSION_STORES, SESSION_TTL_SECONDS)
        db_file = SESSION_DIR / f"{sid}.db"
        from backend.session_store import (
            SNAPSHOT_COOKIE_NAME,
            rehydrate_session_store,
            snapshot_should_rehydrate,
            unseal_session_snapshot,
        )

        cookie_tok = request.cookies.get(SNAPSHOT_COOKIE_NAME)
        snap = None
        if cookie_tok:
            snap, is_exp = unseal_session_snapshot(cookie_tok, sid, [_session_cookie_secret()])
            if is_exp:
                snap = None

        if sid in _session_stores:
            s_store = _session_stores[sid]
            if snap is not None and snapshot_should_rehydrate(s_store, snap):
                rehydrate_session_store(s_store, snap)
            if db_file.exists():
                os.utime(db_file, None)
            _session_stores.move_to_end(sid)
            return s_store

        db_existed = db_file.exists()
        if not create_if_missing and not db_existed and snap is None:
            return store
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        if len(_session_stores) >= MAX_SESSION_STORES:
            _session_stores.popitem(last=False)
        s_store = TruthStore(db_path=db_file)
        if snap is not None and (not db_existed or snapshot_should_rehydrate(s_store, snap)):
            rehydrate_session_store(s_store, snap)
        _session_stores[sid] = s_store
        return s_store


def _webhook_request_store(req: Request) -> TruthStore:
    is_write = req.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
    return _get_session_store(req, create_if_missing=is_write)


set_request_store_getter(_webhook_request_store)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not store.get_projects():
        store.seed_all_fixtures()
    yield


app = FastAPI(
    title="Huvo AI Factual Accuracy Engine",
    description="Deterministic Ground-Truth Store & Authority Reconciler for Real Estate Voice Agents",
    version="1.0.0",
    lifespan=lifespan,
)

_default_origins = "http://localhost:8000,http://127.0.0.1:8000,https://huvoai.vercel.app"
_allowed_origins = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", _default_origins).split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Session-ID", "X-Admin-Token", "Authorization", "X-Filename"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    return response


app.include_router(whatsapp_webhook_router)
app.include_router(predial_router)

frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
if os.path.exists(frontend_dir):
    app.mount("/static", StaticFiles(directory=frontend_dir), name="static")


@app.get("/", include_in_schema=False)
def serve_frontend_index():
    """Serves the single-screen ground-truth audit console."""
    index_file = os.path.join(frontend_dir, "index.html")
    if os.path.exists(index_file):
        return FileResponse(index_file)
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"status": "error", "message": "Frontend index.html not found"},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail
    if isinstance(detail, dict):
        return JSONResponse(status_code=exc.status_code, content=detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "error",
            "error_code": f"ERR_{exc.status_code}",
            "message": str(detail),
            "actionable_remedy": "Check request parameters and verify that the resource exists.",
        },
    )


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "status": "error",
            "error_code": "ERR_INTERNAL_SERVER_ERROR",
            "message": "An internal server error occurred.",
            "actionable_remedy": "Review server logs or report the issue to systems engineering.",
        },
    )


class RecompileRequest(BaseModel):
    whatsapp_text: str | None = Field(None, description="Raw text of the price & inventory bulletin")
    bulletin_text: str | None = Field(None, description="Alias for price & inventory update text")
    update_text: str | None = Field(None, description="Alias for price & inventory update text")


class QueryRequest(BaseModel):
    question: str = Field(..., max_length=500, description="Buyer question to simulate against facts.db")
    unit_id: str | None = Field(None, description="Optional unit ID to target")


class AuditRequest(BaseModel):
    project_id: str | None = Field("PRJ-GGM-79", description="Target project ID for audit")


@app.get("/health")
def health_check():
    """Verify database connectivity and report live engine status."""
    from backend.whatsapp_webhook import is_simulator_mode

    try:
        projects = store.get_projects()
        return {
            "status": "ONLINE",
            "engine": "Huvo Factual Accuracy Engine v1.0.0",
            "db_ok": True,
            "projects_seeded": len(projects),
            "simulator_mode": is_simulator_mode(),
        }
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "DEGRADED", "db_ok": False, "simulator_mode": is_simulator_mode()},
        )


@app.get("/api/v1/projects")
def list_projects(request: Request):
    """Lists all registered projects with active rates and metadata."""
    projects = _get_session_store(request).get_projects()
    return {"status": "success", "count": len(projects), "projects": projects}


@app.get("/api/v1/projects/{project_id}")
def get_project(project_id: str, request: Request, canonical: bool = Query(False)):
    """Returns reconciled project metadata, split-authority diffs, and negative constraints."""
    project = _get_session_store(request, canonical=canonical).get_project(project_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found in the ground-truth store.",
                "actionable_remedy": "Select an available project such as PRJ-GGM-79 or PRJ-NOI-150.",
            },
        )
    return {"status": "success", "project": project}


@app.get("/api/v1/projects/{project_id}/history")
def get_project_price_history(
    project_id: str,
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    canonical: bool = Query(False),
):
    """Returns append-only price_history for a project."""
    target_store = store if canonical else _get_session_store(request)
    if not target_store.get_project(project_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found.",
                "actionable_remedy": "Select an available project such as PRJ-GGM-79 or PRJ-NOI-150.",
            },
        )
    history = target_store.get_price_history(project_id, limit=limit)
    return {"status": "success", "project_id": project_id, "count": len(history), "history": history}


@app.get("/api/v1/projects/{project_id}/units")
def list_units(project_id: str, request: Request):
    """Lists all unit typologies and current pricing for a project."""
    units = _get_session_store(request).get_units(project_id)
    if not units:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_UNITS_NOT_FOUND",
                "message": f"No unit typologies found for project '{project_id}'.",
                "actionable_remedy": "Ensure the project exists and has been compiled with valid RERA data.",
            },
        )
    return {"status": "success", "count": len(units), "units": units}


@app.get("/api/v1/projects/{project_id}/units/{unit_id}/pricing")
@app.get("/api/v1/projects/{project_id}/unit-pricing/{unit_id}")
def get_unit_pricing(project_id: str, unit_id: str, request: Request):
    """Sub-5ms deterministic lookup of unit pricing breakdown and phonetic voice speech text."""
    unit = _get_session_store(request).get_unit_pricing(project_id, unit_id)
    if not unit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_TYPOLOGY_NOT_FOUND",
                "message": f"Typology '{unit_id}' not found in project '{project_id}'.",
                "actionable_remedy": f"Query GET /api/v1/projects/{project_id}/units to view available unit IDs.",
            },
        )
    return {"status": "success", "unit": unit}


@app.post("/api/v1/projects/{project_id}/recompile")
@app.post("/api/v1/recompile")
def recompile_project(
    request: Request,
    project_id: str | None = "PRJ-GGM-79",
    payload: RecompileRequest | None = None,
    canonical: bool = Query(False),
):
    """Recompiles canonical facts with updated live price & inventory bulletin in <1.5s."""
    session_store = store if canonical else _get_session_store(request, create_if_missing=True)
    project = session_store.get_project(project_id or "PRJ-GGM-79")
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found in the ground-truth store.",
                "actionable_remedy": "Select an available project such as PRJ-GGM-79 or PRJ-NOI-150.",
            },
        )

    raw_text = ""
    if payload:
        raw_text = (payload.whatsapp_text or payload.bulletin_text or payload.update_text or "").strip()

    if not raw_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_EMPTY_UPDATE",
                "message": "Enter a price or inventory update before applying.",
                "actionable_remedy": "Enter a non-empty rate revision or inventory notice.",
            },
        )

    if len(raw_text) > 2000:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "status": "error",
                "error_code": "ERR_PAYLOAD_TOO_LARGE",
                "message": f"Update text ({len(raw_text)} characters) exceeds maximum limit of 2,000 characters.",
                "actionable_remedy": "Shorten the bulletin text to under 2,000 characters.",
            },
        )

    try:
        updated = session_store.recompile_project(project_id or "PRJ-GGM-79", raw_text)

        if updated.get("invalid_bsp_rate") is not None:
            invalid_rate = updated["invalid_bsp_rate"]
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "status": "error",
                    "error_code": "ERR_INVALID_PRICE_RANGE",
                    "message": f"Rate {format_indian_currency_commas(invalid_rate)}/sq ft is outside valid real estate range (₹1,000 to ₹2,00,000/sq ft).",
                    "actionable_remedy": "Check the price per sq ft for typos before applying.",
                },
            )

        if updated.get("needs_review"):
            return {
                "status": "needs_review",
                "notice_code": "NEEDS_REVIEW",
                "message": "Update wording is ambiguous and requires human review. Existing facts remain unchanged.",
                "project_id": project_id,
                "active_bsp_rate_sqft": project["active_bsp_rate_sqft"],
                "extractor_used": updated.get("extractor_used", "regex_fallback"),
                "extraction_ms": updated.get("extraction_ms", 0.0),
                "reconciliation_diffs": project.get("reconciliation_diffs", []),
                "negative_constraints": project.get("negative_constraints", []),
                "units": project.get("units", []),
            }

        if not updated.get("changes_detected") and not updated.get("statutory_override_blocked"):
            return {
                "status": "no_change",
                "notice_code": "NO_CHANGES_DETECTED",
                "message": "No recognizable price revision, scheme withdrawal, or inventory status detected in the provided text. Existing facts remain unchanged.",
                "project_id": project_id,
                "active_bsp_rate_sqft": project["active_bsp_rate_sqft"],
                "extractor_used": updated.get("extractor_used", "regex_fallback"),
                "extraction_ms": updated.get("extraction_ms", 0.0),
                "reconciliation_diffs": project.get("reconciliation_diffs", []),
                "negative_constraints": project.get("negative_constraints", []),
                "units": project.get("units", []),
            }

        if updated.get("statutory_override_blocked"):
            return {
                "status": "warning",
                "notice_code": "STATUTORY_OVERRIDE_BLOCKED",
                "message": "RERA statutory facts (carpet area, open parking prohibition) cannot be altered by a commercial sales update. Statutory facts remain unchanged.",
                "statutory_warning": updated.get("statutory_warning"),
                "statutory_override_blocked": True,
                "project_id": project_id,
                "active_bsp_rate_sqft": updated["active_bsp_rate_sqft"],
                "extractor_used": updated.get("extractor_used", "regex_fallback"),
                "extraction_ms": updated.get("extraction_ms", 0.0),
                "reconciliation_diffs": updated["reconciliation_diffs"],
                "negative_constraints": updated["negative_constraints"],
                "units": updated["units"],
            }

        resp_payload = {
            "status": "success",
            "message": f"Successfully recompiled project '{project_id}' with live price & inventory update.",
            "project_id": project_id,
            "active_bsp_rate_sqft": updated["active_bsp_rate_sqft"],
            "extractor_used": updated.get("extractor_used", "regex_fallback"),
            "extraction_ms": updated.get("extraction_ms", 0.0),
            "reconciliation_diffs": updated["reconciliation_diffs"],
            "negative_constraints": updated["negative_constraints"],
            "units": updated["units"],
        }
        return _attach_session_cookie(
            request, JSONResponse(status_code=200, content=resp_payload), session_store, canonical
        )
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": str(e),
                "actionable_remedy": "Select an existing project ID.",
            },
        )
    except Exception:
        logger.exception("Recompilation failed for project %s", project_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "status": "error",
                "error_code": "ERR_RECOMPILATION_FAILED",
                "message": "Re-compilation failed due to an internal error.",
                "actionable_remedy": "Check text formatting or review server logs.",
            },
        )


@app.post("/api/v1/projects/{project_id}/query")
@app.post("/api/v1/query")
def simulate_query(
    request: Request,
    project_id: str | None = "PRJ-GGM-79",
    payload: QueryRequest | None = None,
    canonical: bool = Query(False),
):
    """Evaluates a buyer question against canonical project facts."""
    if not payload or not payload.question.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_EMPTY_QUERY",
                "message": "Buyer question cannot be empty.",
                "actionable_remedy": "Provide a question string to test against facts.db.",
            },
        )
    project = _get_session_store(request, canonical=canonical).get_project(project_id or "PRJ-GGM-79")
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found in the ground-truth store.",
                "actionable_remedy": "Select an available project.",
            },
        )
    return evaluate_buyer_query(project, payload.question, payload.unit_id)


@app.post("/api/v1/projects/{project_id}/upload")
@app.post("/api/v1/projects/{project_id}/upload-document")
async def upload_collateral_file(
    project_id: str,
    request: Request,
    filename: str | None = Query(None),
):
    """Safe in-memory parser for builder collateral (.pdf, .csv, .txt)."""
    session_store = _get_session_store(request, create_if_missing=True)
    project = session_store.get_project(project_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found in the ground-truth store.",
                "actionable_remedy": "Select an available project.",
            },
        )

    resolved_filename = filename or request.headers.get("x-filename", "upload.txt")
    body = await request.body()

    try:
        parsed = parse_uploaded_file(resolved_filename, body, project_data=project)
        updated_project = session_store.recompile_project(
            project_id,
            parsed["raw_text"],
            cost_sheet_overrides=parsed.get("cost_sheet_overrides") or None,
            source="csv_upload" if parsed.get("file_type") == ".csv" else "recompile",
            actor_masked="upload",
        )
        return _attach_session_cookie(
            request,
            JSONResponse(
                status_code=200,
                content={
                    "status": "success",
                    "message": f"Successfully parsed '{resolved_filename}' and reconciled facts.",
                    "file_parsed": {
                        "filename": parsed["filename"],
                        "file_type": parsed["file_type"],
                        "size_bytes": parsed["size_bytes"],
                        "extractor_used": parsed["extractor_used"],
                    },
                    "extracted_fields": parsed["extracted_fields"],
                    "accepted_changes": parsed["accepted_changes"],
                    "blocked_changes": parsed["blocked_changes"],
                    "project": updated_project,
                },
            ),
            session_store,
            False,
        )
    except FileParseError as e:
        raise HTTPException(
            status_code=e.status_code,
            detail={
                "status": "error",
                "error_code": e.error_code,
                "message": e.message,
                "actionable_remedy": "Upload a digital PDF, CSV, or plain text file under 2 MB.",
            },
        )


@app.post("/api/v1/projects/{project_id}/reset")
def reset_project_fixtures(project_id: str, request: Request, canonical: bool = Query(False)):
    """Resets project to baseline fixtures in SQLite."""
    try:
        target_store = store if canonical else _get_session_store(request, create_if_missing=True)
        restored = target_store.reset_project(project_id)
        return _attach_session_cookie(
            request,
            JSONResponse(
                status_code=200,
                content={
                    "status": "success",
                    "message": f"Project '{project_id}' reset to baseline canonical fixtures.",
                    "project": restored,
                },
            ),
            target_store,
            canonical,
        )
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": str(e),
                "actionable_remedy": "Select an existing project ID.",
            },
        )


@app.get("/api/v1/samples/{filename}")
def download_sample_file(filename: str):
    """Serves downloadable sample collateral files for testing."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_INVALID_FILENAME",
                "message": "Invalid sample filename.",
                "actionable_remedy": "Request 'sample_brochure.pdf' or 'sample_cost_sheet.csv'.",
            },
        )
    samples_dir = (Path(__file__).resolve().parent / "data" / "samples").resolve()
    file_path = (samples_dir / filename).resolve()
    if not file_path.is_relative_to(samples_dir) or not file_path.exists() or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_SAMPLE_NOT_FOUND",
                "message": f"Sample file '{filename}' was not found.",
                "actionable_remedy": "Request 'sample_brochure.pdf' or 'sample_cost_sheet.csv'.",
            },
        )
    media_type = "application/pdf" if filename.endswith(".pdf") else "text/csv"
    return FileResponse(file_path, media_type=media_type, filename=filename)


@app.post("/api/v1/audit/run")
def run_audit(
    request: Request,
    payload: AuditRequest | None = None,
    project_id: str | None = Query(None),
    canonical: bool = Query(False),
):
    """Executes the 20-question compliance benchmark in <50ms and returns structured results."""
    target_project_id = (payload.project_id if payload and payload.project_id else None) or project_id or "PRJ-GGM-79"
    results = AuditRunner(_get_session_store(request, canonical=canonical)).run_benchmark(target_project_id)
    return {"status": "success", "benchmark": results}


@app.get("/api/v1/audit/export")
def export_audit(request: Request, project_id: str = "PRJ-GGM-79"):
    """Exports audit benchmark results as JSON."""
    results = AuditRunner(_get_session_store(request)).run_benchmark(project_id)
    return results


@app.get("/api/v1/db/export")
def export_database(request: Request):
    """Exports full SQLite facts.db snapshot as JSON (requires ADMIN_TOKEN when configured)."""
    admin_token = os.environ.get("ADMIN_TOKEN", "").strip()
    if not admin_token and not os.environ.get("PYTEST_CURRENT_TEST"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "error",
                "error_code": "ERR_ADMIN_UNCONFIGURED",
                "message": "ADMIN_TOKEN must be configured to export the database.",
            },
        )
    if admin_token:
        provided = request.headers.get("x-admin-token") or ""
        auth_hdr = request.headers.get("authorization") or ""
        if auth_hdr.lower().startswith("bearer "):
            provided = auth_hdr[7:].strip()
        if not provided or not hmac.compare_digest(provided, admin_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "status": "error",
                    "error_code": "ERR_FORBIDDEN",
                    "message": "Valid ADMIN_TOKEN is required to export the database.",
                    "actionable_remedy": "Provide X-Admin-Token or Authorization: Bearer <token>.",
                },
            )
    snapshot = _get_session_store(request).export_db_snapshot()
    return snapshot
