"""FastAPI application for Huvo AI Real Estate Voice Agent Factual Accuracy Engine.

Delivers sub-5ms deterministic pricing lookups, live WhatsApp re-compilation in <1.5s,
and a 20-question automated RERA compliance benchmark in <50ms.
"""

import os
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Dict, Any, Optional
from pydantic import BaseModel, Field
from fastapi import FastAPI, HTTPException, Request, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from backend.truth_store import TruthStore
from backend.audit_runner import AuditRunner

store = TruthStore()
audit_runner = AuditRunner(store)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Pre-seed golden collateral into SQLite on boot
    store.seed_all_fixtures()
    yield


app = FastAPI(
    title="Huvo AI Factual Accuracy Engine",
    description="Deterministic Ground-Truth Store & Authority Reconciler for Real Estate Voice Agents",
    version="1.0.0",
    lifespan=lifespan
)

# Enable CORS for local console and cloud deployment
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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
        content={"status": "error", "message": "Frontend index.html not found"}
    )


# Standard Error Envelope Handler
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
            "actionable_remedy": "Check request parameters and verify that the resource exists."
        }
    )


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "status": "error",
            "error_code": "ERR_INTERNAL_SERVER_ERROR",
            "message": str(exc),
            "actionable_remedy": "Review server logs or report the issue to systems engineering."
        }
    )


class RecompileRequest(BaseModel):
    whatsapp_text: Optional[str] = Field(None, description="Raw text of the price & inventory bulletin")
    bulletin_text: Optional[str] = Field(None, description="Alias for price & inventory update text")
    update_text: Optional[str] = Field(None, description="Alias for price & inventory update text")


class AuditRequest(BaseModel):
    project_id: Optional[str] = Field("PRJ-GGM-79", description="Target project ID for audit")


@app.get("/health")
def health_check():
    return {"status": "ONLINE", "engine": "Huvo Factual Accuracy Engine v1.0.0"}


@app.get("/api/v1/projects")
def list_projects():
    """Lists all registered projects with active rates and metadata."""
    projects = store.get_projects()
    return {"status": "success", "count": len(projects), "projects": projects}


@app.get("/api/v1/projects/{project_id}")
def get_project(project_id: str):
    """Returns reconciled project metadata, split-authority diffs, and negative constraints."""
    project = store.get_project(project_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found in the ground-truth store.",
                "actionable_remedy": "Select an available project such as PRJ-GGM-79 or PRJ-NOI-150."
            }
        )
    return {"status": "success", "project": project}


@app.get("/api/v1/projects/{project_id}/units")
def list_units(project_id: str):
    """Lists all unit typologies and current pricing for a project."""
    units = store.get_units(project_id)
    if not units:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_UNITS_NOT_FOUND",
                "message": f"No unit typologies found for project '{project_id}'.",
                "actionable_remedy": "Ensure the project exists and has been compiled with valid RERA data."
            }
        )
    return {"status": "success", "count": len(units), "units": units}


@app.get("/api/v1/projects/{project_id}/units/{unit_id}/pricing")
@app.get("/api/v1/projects/{project_id}/unit-pricing/{unit_id}")
def get_unit_pricing(project_id: str, unit_id: str):
    """Sub-5ms deterministic lookup of unit pricing breakdown and phonetic voice speech text."""
    unit = store.get_unit_pricing(project_id, unit_id)
    if not unit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_TYPOLOGY_NOT_FOUND",
                "message": f"Typology '{unit_id}' not found in project '{project_id}'.",
                "actionable_remedy": f"Query GET /api/v1/projects/{project_id}/units to view available unit IDs."
            }
        )
    return {"status": "success", "unit": unit}


@app.post("/api/v1/projects/{project_id}/recompile")
@app.post("/api/v1/recompile")
def recompile_project(
    project_id: Optional[str] = "PRJ-GGM-79",
    payload: RecompileRequest = None
):
    """Recompiles canonical facts with updated live price & inventory bulletin in <1.5s."""
    # 1. Project existence check
    project = store.get_project(project_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found in the ground-truth store.",
                "actionable_remedy": "Select an available project such as PRJ-GGM-79 or PRJ-NOI-150."
            }
        )

    # 2. Extract and check raw text
    raw_text = ""
    if payload:
        raw_text = (payload.whatsapp_text or payload.bulletin_text or payload.update_text or "").strip()

    # Rule 1: Empty / whitespace-only update check
    if not raw_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_EMPTY_UPDATE",
                "message": "Enter a price or inventory update before applying.",
                "actionable_remedy": "Enter a non-empty rate revision or inventory notice."
            }
        )

    # Rule 2: Oversized input / paste bomb check (capped at 2,000 characters)
    if len(raw_text) > 2000:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "status": "error",
                "error_code": "ERR_PAYLOAD_TOO_LARGE",
                "message": f"Update text ({len(raw_text)} characters) exceeds maximum limit of 2,000 characters.",
                "actionable_remedy": "Shorten the bulletin text to under 2,000 characters."
            }
        )

    try:
        updated = store.recompile_project(project_id, raw_text)

        # Rule 3: Absurd or negative rates check (e.g. < ₹1,000 or > ₹2,00,000)
        if updated.get("invalid_bsp_rate") is not None:
            invalid_rate = updated["invalid_bsp_rate"]
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "status": "error",
                    "error_code": "ERR_INVALID_PRICE_RANGE",
                    "message": f"Rate ₹{invalid_rate:,}/sq ft is outside valid real estate range (₹1,000 to ₹2,00,000/sq ft).",
                    "actionable_remedy": "Check the price per sq ft for typos before applying."
                }
            )

        # Rule 5: Gibberish / unrelated text (no recognized price, scheme, or inventory change)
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
                "units": project.get("units", [])
            }

        # Rule 4: Statutory override attempt check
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
                "units": updated["units"]
            }

        # Standard successful update
        return {
            "status": "success",
            "message": f"Successfully recompiled project '{project_id}' with live price & inventory update.",
            "project_id": project_id,
            "active_bsp_rate_sqft": updated["active_bsp_rate_sqft"],
            "extractor_used": updated.get("extractor_used", "regex_fallback"),
            "extraction_ms": updated.get("extraction_ms", 0.0),
            "reconciliation_diffs": updated["reconciliation_diffs"],
            "negative_constraints": updated["negative_constraints"],
            "units": updated["units"]
        }
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": str(e),
                "actionable_remedy": "Select an existing project ID."
            }
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "status": "error",
                "error_code": "ERR_RECOMPILATION_FAILED",
                "message": f"Re-compilation failed: {str(e)}",
                "actionable_remedy": "Check text formatting or review server logs."
            }
        )


@app.post("/api/v1/projects/{project_id}/upload-document")
async def upload_document(
    project_id: str,
    request: Request,
    filename: Optional[str] = Query("document.txt")
):
    """Enforces 2 MB size cap and .pdf, .xlsx, .csv, .txt extension check."""
    if not store.get_project(project_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "error",
                "error_code": "ERR_PROJECT_NOT_FOUND",
                "message": f"Project '{project_id}' was not found in the ground-truth store.",
                "actionable_remedy": "Select an available project."
            }
        )

    ext = Path(filename).suffix.lower()
    allowed_exts = {".pdf", ".xlsx", ".csv", ".txt"}
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={
                "status": "error",
                "error_code": "ERR_UNSUPPORTED_FILE_TYPE",
                "message": f"File extension '{ext}' is not supported. Only .pdf, .xlsx, .csv, and .txt files are accepted.",
                "actionable_remedy": "Upload an approved document format (.pdf, .xlsx, .csv, .txt)."
            }
        )

    body = await request.body()
    max_bytes = 2 * 1024 * 1024  # 2 MB
    if len(body) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "status": "error",
                "error_code": "ERR_PAYLOAD_TOO_LARGE",
                "message": f"File size ({len(body) / (1024*1024):.2f} MB) exceeds maximum limit of 2 MB.",
                "actionable_remedy": "Reduce file size below 2 MB before uploading."
            }
        )

    return {
        "status": "success",
        "message": f"Document '{filename}' ({len(body)} bytes) received and validated.",
        "project_id": project_id,
        "filename": filename,
        "size_bytes": len(body)
    }


@app.post("/api/v1/audit/run")
def run_audit(payload: Optional[AuditRequest] = None, project_id: Optional[str] = Query(None)):
    """Executes the 20-question compliance benchmark in <50ms and returns structured results."""
    target_project_id = (payload.project_id if payload and payload.project_id else None) or project_id or "PRJ-GGM-79"
    results = audit_runner.run_benchmark(target_project_id)
    return {"status": "success", "benchmark": results}


@app.get("/api/v1/audit/export")
def export_audit(project_id: str = "PRJ-GGM-79"):
    """Exports audit benchmark results as JSON."""
    results = audit_runner.run_benchmark(project_id)
    return results


@app.get("/api/v1/db/export")
def export_database():
    """Exports full SQLite facts.db snapshot as JSON."""
    snapshot = store.export_db_snapshot()
    return snapshot
