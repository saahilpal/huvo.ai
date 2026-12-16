"""Standalone WhatsApp Simulator proxy over the live Huvo Fact Engine.

Fakes only the WhatsApp transport: builds a Meta Cloud API webhook JSON payload
(text or interactive button_reply/list_reply), signs the exact raw bytes
server-side with HUVO_WEBHOOK_SECRETS[0], and POSTs to
HUVO_ENGINE_URL/api/v1/webhooks/whatsapp. Zero pricing, RERA, or PIN logic
lives here.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

SIMULATOR_SENDER = "+919999999999"
SIMULATOR_PHONE_NUMBER_ID = "100000000000001"
SNAPSHOT_COOKIE_NAME = "huvo_sim_state"
SESSION_TTL_SECONDS = 1800
RATE_LIMIT_MAX_REQUESTS = 30
RATE_LIMIT_WINDOW_SECONDS = 60.0
MAX_RATE_BUCKETS = 1024

_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


class SimulatorSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["text", "interactive"] = "text"
    message: str | None = Field(default=None, max_length=4096)
    interaction_type: Literal["button_reply", "list_reply"] | None = None
    id: str | None = Field(default=None, min_length=1, max_length=256)
    title: str | None = Field(default=None, min_length=1, max_length=24)
    description: str | None = Field(default=None, max_length=72)
    session_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_payload_shape(self) -> SimulatorSendRequest:
        if self.type == "text":
            if self.message is None:
                raise ValueError("message is required when type is 'text'")
        else:
            if self.interaction_type is None or self.id is None or self.title is None:
                raise ValueError("interaction_type, id, and title are required when type is 'interactive'")
        return self


class SimulatorResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str | None = Field(default=None, max_length=64)


def is_simulator_enabled() -> bool:
    return os.environ.get("SIMULATOR_MODE", "false").strip().lower() in ("1", "true", "yes", "on")


def get_engine_url() -> str:
    return os.environ.get("HUVO_ENGINE_URL", "https://huvoai.vercel.app").strip().rstrip("/")


def get_webhook_secrets() -> list[str]:
    raw = os.environ.get("HUVO_WEBHOOK_SECRETS", "")
    return [s.strip() for s in raw.split(",") if s.strip()]


def validate_session_uuid(raw: str) -> str:
    try:
        parsed = uuid.UUID(raw.strip())
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "status": "error",
                "error_code": "ERR_INVALID_SESSION_ID",
                "message": "Invalid session_id; must be a well-formed UUID.",
            },
        )
    return str(parsed)


def _resolve_session_id(request: Request, body_sid: str | None = None) -> str:
    raw = (request.headers.get("x-session-id") or body_sid or request.cookies.get("huvo_session_id") or "").strip()
    if not raw:
        return str(uuid.uuid4())
    return validate_session_uuid(raw)


def _check_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    if client_ip not in _rate_buckets and len(_rate_buckets) >= MAX_RATE_BUCKETS:
        stale_keys = [k for k, q in _rate_buckets.items() if not q or (now - q[-1]) > RATE_LIMIT_WINDOW_SECONDS]
        for k in stale_keys:
            del _rate_buckets[k]
        if len(_rate_buckets) >= MAX_RATE_BUCKETS:
            del _rate_buckets[next(iter(_rate_buckets))]

    bucket = _rate_buckets[client_ip]
    while bucket and (now - bucket[0]) > RATE_LIMIT_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "status": "error",
                "error_code": "ERR_RATE_LIMITED",
                "message": "Too many simulator requests. Please wait a moment and retry.",
            },
        )
    bucket.append(now)


def _require_simulator_enabled() -> None:
    if not is_simulator_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "status": "error",
                "error_code": "ERR_SIMULATOR_DISABLED",
                "message": "WhatsApp simulator is disabled. Set server env SIMULATOR_MODE=true.",
            },
        )


def _engine_client(request: Request) -> httpx.AsyncClient:
    asgi_app = getattr(request.app.state, "engine_asgi_app", None)
    if asgi_app is not None:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=asgi_app), base_url="http://engine.local", timeout=15.0
        )
    return httpx.AsyncClient(base_url=get_engine_url(), timeout=15.0)


def _build_meta_message(body: SimulatorSendRequest, msg_id: str) -> dict[str, Any]:
    timestamp = str(int(time.time()))
    if body.type == "text":
        text = (body.message or "").strip()
        if not text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"status": "error", "error_code": "ERR_EMPTY_MESSAGE", "message": "Message cannot be empty."},
            )
        if any((ord(ch) < 32 and ch not in ("\n", "\r", "\t")) or ord(ch) == 127 for ch in text):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "status": "error",
                    "error_code": "ERR_INVALID_CHARSET",
                    "message": "Message contains disallowed control characters.",
                },
            )
        return {
            "from": SIMULATOR_SENDER,
            "id": msg_id,
            "timestamp": timestamp,
            "type": "text",
            "text": {"body": text},
        }

    interaction_type = body.interaction_type
    reply_id = (body.id or "").strip()
    reply_title = (body.title or "").strip()
    if interaction_type == "button_reply":
        interactive_obj: dict[str, Any] = {
            "type": "button_reply",
            "button_reply": {"id": reply_id, "title": reply_title},
        }
    else:
        list_reply_obj: dict[str, str] = {"id": reply_id, "title": reply_title}
        if body.description:
            list_reply_obj["description"] = body.description.strip()
        interactive_obj = {
            "type": "list_reply",
            "list_reply": list_reply_obj,
        }

    return {
        "from": SIMULATOR_SENDER,
        "id": msg_id,
        "timestamp": timestamp,
        "type": "interactive",
        "interactive": interactive_obj,
    }


def _extract_outbound_messages(first: dict[str, Any]) -> list[dict[str, Any]]:
    raw_outbound = first.get("outbound_messages")
    if isinstance(raw_outbound, list) and raw_outbound:
        return [m for m in raw_outbound if isinstance(m, dict)]

    reply_text = first.get("reply")
    if isinstance(reply_text, str) and reply_text.strip():
        return [
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": SIMULATOR_SENDER,
                "type": "text",
                "text": {"preview_url": False, "body": reply_text},
            }
        ]
    return []


app = FastAPI(
    title="Huvo WhatsApp Simulator",
    description="Standalone signed-webhook simulator over the Huvo Fact Engine",
    version="1.0.0",
)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict):
        return JSONResponse(status_code=exc.status_code, content=detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "error",
            "error_code": f"ERR_{exc.status_code}",
            "message": str(detail),
        },
    )


@app.middleware("http")
async def add_security_headers(request: Request, call_next: Any) -> Response:
    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "font-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    return response


static_dir = Path(__file__).resolve().parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> Response:
    index_file = static_dir / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return JSONResponse(status_code=404, content={"status": "error", "message": "Simulator index.html not found"})


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ONLINE",
        "service": "huvo-whatsapp-simulator",
        "simulator_mode": is_simulator_enabled(),
        "engine_url": get_engine_url(),
    }


@app.get("/api/state")
def get_state(request: Request) -> dict[str, Any]:
    session_id = _resolve_session_id(request)
    return {
        "status": "ok",
        "simulator_mode": is_simulator_enabled(),
        "session_id": session_id,
    }


def _client_rate_key(request: Request) -> str:
    """Build a rate-limit bucket key using X-Forwarded-For first IP + client host."""
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    first_ip = forwarded.split(",")[0].strip() if forwarded else ""
    client_host = request.client.host if request.client else "unknown"
    if first_ip and first_ip != client_host:
        return f"{first_ip}:{client_host}"
    return first_ip or client_host


@app.post("/api/send")
async def send_message(request: Request, response: Response, body: SimulatorSendRequest) -> dict[str, Any]:
    _require_simulator_enabled()

    session_id = _resolve_session_id(request, body.session_id)
    _check_rate_limit(_client_rate_key(request))

    secrets_list = get_webhook_secrets()
    if not secrets_list:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "error",
                "error_code": "ERR_WEBHOOK_UNCONFIGURED",
                "message": "HUVO_WEBHOOK_SECRETS is not configured on the simulator.",
            },
        )
    signing_secret = secrets_list[0]

    msg_id = f"wamid.sim.{uuid.uuid4().hex[:16]}"
    corr_id = f"sim-{uuid.uuid4().hex[:8]}"
    meta_message = _build_meta_message(body, msg_id)

    webhook_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "sim-waba-01",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550000000",
                                "phone_number_id": SIMULATOR_PHONE_NUMBER_ID,
                            },
                            "messages": [meta_message],
                        },
                    }
                ],
            }
        ],
    }

    raw_bytes = json.dumps(webhook_payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    signature = "sha256=" + hmac.new(signing_secret.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()

    headers = {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": signature,
        "X-Session-ID": session_id,
        "X-Correlation-ID": corr_id,
    }
    snap_cookie = request.cookies.get(SNAPSHOT_COOKIE_NAME, "").strip()
    if snap_cookie:
        headers["X-Huvo-Snapshot"] = snap_cookie

    t0 = time.perf_counter()
    try:
        async with _engine_client(request) as client:
            resp = await client.post("/api/v1/webhooks/whatsapp", content=raw_bytes, headers=headers)
    except httpx.RequestError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "status": "error",
                "error_code": "ERR_ENGINE_UNREACHABLE",
                "message": "Could not reach the Huvo Fact Engine.",
            },
        )
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)

    if resp.status_code >= 400:
        raise HTTPException(
            status_code=resp.status_code,
            detail={
                "status": "error",
                "error_code": "ERR_WEBHOOK_REJECTED",
                "message": "Signed webhook dispatch was rejected by the Huvo engine.",
            },
        )

    data = resp.json()
    processed = data.get("processed") or []
    first: dict[str, Any] = processed[0] if processed and isinstance(processed[0], dict) else {}

    new_snapshot = resp.headers.get("x-huvo-snapshot", "").strip()
    if new_snapshot:
        is_https = (
            bool(os.environ.get("VERCEL"))
            or request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
        )
        response.set_cookie(
            key=SNAPSHOT_COOKIE_NAME,
            value=new_snapshot,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )

    return {
        "status": "ok",
        "session_id": session_id,
        "session_expired": bool(data.get("session_expired", False)),
        "correlation_id": corr_id,
        "message_id": msg_id,
        "latency_ms": latency_ms,
        "webhook_http_status": resp.status_code,
        "outcome": first.get("outcome", "UNKNOWN"),
        "reply": first.get("reply", ""),
        "outbound_messages": _extract_outbound_messages(first),
    }


@app.post("/api/reset")
def reset_session(request: Request, response: Response, body: SimulatorResetRequest | None = None) -> dict[str, Any]:
    _require_simulator_enabled()
    _check_rate_limit(_client_rate_key(request))
    new_session_id = str(uuid.uuid4())
    response.delete_cookie(SNAPSHOT_COOKIE_NAME, path="/")
    return {
        "status": "ok",
        "session_id": new_session_id,
    }
