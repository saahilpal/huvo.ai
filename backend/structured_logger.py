"""Structured JSON-lines logger for Huvo webhook and simulator events.

Never logs secrets, bearer tokens, or raw 4-digit confirmation PINs.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
_WRITE_LOCK = threading.Lock()

_PIN_CMD_RE = re.compile(r"\b(CONFIRM|CANCEL)\s*[:=\-\s]\s*\d{4}\b", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_PIN_VALUE_RE = re.compile(r"(Code\s*[:=]\s*|PIN\s*[:=]\s*|reply\s+CONFIRM\s+)\d{4}\b", re.IGNORECASE)


def get_log_path() -> Path:
    """Return the configured JSONL log path, defaulting to logs/huvo.log."""
    env_path = os.environ.get("HUVO_LOG_PATH", "").strip()
    if env_path:
        return Path(env_path)
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return Path("/tmp/logs/huvo.log")
    return ROOT_DIR / "logs" / "huvo.log"


def mask_phone(phone: str | None) -> str:
    """Mask an E.164 phone number, keeping country prefix and last 4 digits."""
    if not phone:
        return "unknown"
    s = str(phone).strip()
    if len(s) <= 4:
        return "****"
    return f"{s[:3]}****{s[-4:]}"


def sanitize_text(value: str) -> str:
    """Redact raw 4-digit PINs, bearer tokens, and configured secrets from text."""
    text = str(value)
    text = _PIN_CMD_RE.sub(r"\1 ****", text)
    text = _PIN_VALUE_RE.sub(r"\1****", text)
    text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    for env_key in (
        "HUVO_WEBHOOK_SECRETS",
        "ADMIN_TOKEN",
        "GROQ_API_KEY",
    ):
        raw_secret = os.environ.get(env_key, "")
        for part in raw_secret.split(","):
            token = part.strip()
            if len(token) >= 6 and token in text:
                text = text.replace(token, "[REDACTED]")
    return text


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, str):
        return sanitize_text(val)
    if isinstance(val, dict):
        out: dict[str, Any] = {}
        for k, v in val.items():
            lk = str(k).lower()
            if any(s in lk for s in ("secret", "token", "password", "pin_code", "otp_code")):
                out[k] = "[REDACTED]"
            else:
                out[k] = _sanitize_value(v)
        return out
    if isinstance(val, (list, tuple)):
        return [_sanitize_value(item) for item in val]
    return val


def log_webhook_event(event: str, correlation_id: str, **fields: Any) -> None:
    """Append a single structured JSONL event to the Huvo log file."""
    record: dict[str, Any] = {
        "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "event": event,
        "correlation_id": correlation_id,
    }
    for key, val in fields.items():
        if val is not None:
            record[key] = _sanitize_value(val)

    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    log_path = get_log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with _WRITE_LOCK, log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        # Logging must never crash webhook acknowledgment
        return
