# Changelog

All notable changes to Huvo Fact Engine and WhatsApp Simulator are documented in this file.

## [1.2.0] - 2026-12-16
### Added
- Standalone WhatsApp Simulator (`simulator/app.py`, `simulator/static/`) decoupled from the Fact Engine (`app.py`), with a responsive 2-chat WhatsApp Inbox (`PRJ-GGM-79` and `PRJ-NOI-150`) and per-property `localStorage` chat history.
- Meta Cloud API interactive message support (`button_reply`, `list_reply`, `outbound_messages`) and multi-step wizard state (`whatsapp_wizard_state`) in `backend/whatsapp_webhook.py`.
- Wizard state persistence inside `huvo_sim_state` Encrypt-then-MAC snapshots with `1800s` TTL for `whatsapp_pending_actions` and `whatsapp_wizard_state`.
- Dedicated simulator verification gate (`simulator/scripts/verify.sh`), test suite (`simulator/tests/test_simulator.py`), and `gitleaks` secret scanning in CI.

### Changed
- Removed dead `/api/v1/simulator/*` UI code from `frontend/app.js` and fixed duplicate DOM IDs in `frontend/index.html`.
- Fixed simulator price history fetch path to `GET /api/v1/projects/{project_id}/history`.
- Aligned `GET /api/v1/db/export` to fail closed (`503 ERR_ADMIN_UNCONFIGURED`) when `ADMIN_TOKEN` is unset outside pytest.

## [1.1.0] - 2026-12-16
### Added
- Cold-start Encrypt-then-MAC `HttpOnly` session snapshots (`backend/session_store.py`) with 30-minute idle TTL, 64-session LRU cap, and `zlib` compression.
- Structured JSONL logger (`backend/structured_logger.py`) with secret and PIN redaction plus `scripts/monitor.py`.
- `SECURITY.md`, `pyproject.toml`, `.editorconfig`, and GitHub Actions CI (`.github/workflows/ci.yml`).

### Fixed
- Path traversal guard on `/api/v1/samples/{filename}`.
- Plausibility guard (`>3x` BSP jump rejected) and multi-pending wrong-PIN lockout.
- Bare 4-digit PIN redaction in `GET /api/v1/webhooks/whatsapp/events`.

## [1.0.0] - 2026-12-14
### Added
- Deterministic `Decimal` financial math (`backend/financial_math.py`) and phonetic Indian currency formatter (`backend/phonetic_currency.py`).
- SQLite WAL `TruthStore` (`backend/truth_store.py`), split-authority reconciler (`backend/reconciler.py`), and RERA statutory guards (`backend/whatsapp_extractor.py`).
- Signed inbound webhook (`POST /api/v1/webhooks/whatsapp`) with `hmac.compare_digest`, replay protection, atomic idempotency, and optimistic locking.
