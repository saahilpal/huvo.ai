"""FastAPI application for Huvo AI Real Estate Voice Agent Factual Accuracy Engine.

Delivers sub-5ms deterministic pricing lookups, live WhatsApp re-compilation in <1.5s,
and a 20-question automated RERA compliance benchmark in <50ms.
"""

import os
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
    whatsapp_text: str = Field(..., description="Raw text of the live WhatsApp sales circular")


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
    """Recompiles canonical facts with updated live WhatsApp broadcast text in <1.5s."""
    # Support project_id from path or default
    if not payload or not payload.whatsapp_text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_EMPTY_WHATSAPP_TEXT",
                "message": "WhatsApp broadcast text cannot be empty.",
                "actionable_remedy": "Provide non-empty 'whatsapp_text' in the JSON body."
            }
        )
    
    try:
        updated = store.recompile_project(project_id, payload.whatsapp_text)
        return {
            "status": "success",
            "message": f"Successfully recompiled project '{project_id}' with live WhatsApp broadcast.",
            "project_id": project_id,
            "active_bsp_rate_sqft": updated["active_bsp_rate_sqft"],
            "reconciliation_diffs": updated["reconciliation_diffs"],
            "negative_constraints": updated["negative_constraints"],
            "units": updated["units"]
        }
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
                "actionable_remedy": "Check WhatsApp text formatting or review server logs."
            }
        )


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
