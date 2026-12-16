#!/usr/bin/env python3
"""Live terminal monitor for Huvo structured JSON-lines logs (logs/huvo.log).

Usage:
    .venv/bin/python3 scripts/monitor.py
    .venv/bin/python3 scripts/monitor.py --from-start
    .venv/bin/python3 scripts/monitor.py --from-start --once --no-color
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LOG_PATH = Path(os.environ.get("HUVO_LOG_PATH") or (ROOT_DIR / "logs" / "huvo.log"))

ANSI = {
    "reset": "\033[0m",
    "dim": "\033[2m",
    "bold": "\033[1m",
    "green": "\033[32m",
    "red": "\033[31m",
    "yellow": "\033[33m",
    "cyan": "\033[36m",
    "blue": "\033[34m",
}


def _color_for_record(record: dict) -> str:
    event = record.get("event", "")
    if event == "signature_checked":
        return "green" if record.get("valid") else "red"
    if event == "rera_decision":
        return "red" if record.get("blocked") else "green"
    if event == "pin_transition":
        outcome = str(record.get("outcome", "")).upper()
        if outcome in {"CONFIRMED", "HELP", "STATUS"}:
            return "green"
        if outcome in {"STAGED", "PENDING"}:
            return "yellow"
        if any(bad in outcome for bad in ("LOCKED", "REJECT", "INVALID", "CONFLICT", "BLOCKED", "AMBIGUOUS")):
            return "red"
        return "yellow"
    if event == "db_write":
        return "green"
    if event == "outbound_routed":
        status = str(record.get("status", "")).lower()
        return "red" if status in {"failed", "error"} else "cyan"
    return "blue"


def format_log_line(raw_line: str, use_color: bool = True) -> str | None:
    """Format a single JSONL log line into a human-readable terminal line."""
    line = raw_line.strip()
    if not line:
        return None
    try:
        rec = json.loads(line)
    except json.JSONDecodeError:
        return f"[raw] {line}"

    ts = str(rec.get("ts", ""))
    short_ts = ts[11:19] if len(ts) >= 19 else ts
    corr = str(rec.get("correlation_id", "-"))[:12]
    event = str(rec.get("event", "unknown"))

    skip_keys = {"ts", "event", "correlation_id"}
    details = " ".join(f"{k}={v}" for k, v in rec.items() if k not in skip_keys)

    if not use_color:
        return f"[{short_ts}] [{corr}] {event:<18} {details}".rstrip()

    color = ANSI[_color_for_record(rec)]
    dim = ANSI["dim"]
    bold = ANSI["bold"]
    reset = ANSI["reset"]
    return f"{dim}[{short_ts}]{reset} {dim}[{corr}]{reset} {color}{bold}{event:<18}{reset} {details}".rstrip()


def tail_log(
    log_path: Path,
    from_start: bool = False,
    once: bool = False,
    use_color: bool = True,
    poll_interval: float = 0.25,
) -> int:
    """Tail log_path and print formatted events to stdout."""
    if not log_path.exists():
        if once:
            return 0
        print(f"Waiting for log file: {log_path}", file=sys.stderr, flush=True)
        while not log_path.exists():
            time.sleep(poll_interval)

    fh = log_path.open("r", encoding="utf-8")
    try:
        if not from_start:
            fh.seek(0, 2)
        inode = log_path.stat().st_ino
        while True:
            line = fh.readline()
            if line:
                formatted = format_log_line(line, use_color=use_color)
                if formatted:
                    print(formatted, flush=True)
            else:
                if once:
                    return 0
                try:
                    st = log_path.stat()
                    if st.st_ino != inode or st.st_size < fh.tell():
                        fh.close()
                        fh = log_path.open("r", encoding="utf-8")
                        inode = st.st_ino
                except OSError:
                    pass
                time.sleep(poll_interval)
    finally:
        fh.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Live monitor for Huvo structured webhook logs.")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_PATH, help="Path to JSONL log file")
    parser.add_argument("--from-start", action="store_true", help="Read existing log lines from the start")
    parser.add_argument("--once", action="store_true", help="Print available lines and exit")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI color output")
    args = parser.parse_args()

    try:
        return tail_log(
            log_path=args.log_file,
            from_start=args.from_start,
            once=args.once,
            use_color=not args.no_color and sys.stdout.isatty(),
        )
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
