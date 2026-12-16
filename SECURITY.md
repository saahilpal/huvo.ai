# Security Policy & Threat Model — Huvo Fact Engine & Simulator

## Architecture & Trust Boundary

Huvo splits responsibilities across two separate FastAPI applications:

- **App 1 (`app.py`, Fact Engine):** Owns SQLite truth, RERA statutory guards, `Decimal` math, PIN staging, webhook signature verification, and snapshot sealing.
- **App 2 (`simulator/app.py`, WhatsApp Simulator):** Owns the chat UI, Meta payload construction, server-side HMAC-SHA256 signing, and `huvo_sim_state` cookie forwarding.

Secrets (`HUVO_WEBHOOK_SECRETS`, `ADMIN_TOKEN`, `GROQ_API_KEY`) never leave the server and are never sent to browser bundles.

## Threat Model

1. **Forged webhooks or tampered payloads:** Unauthorized callers attempting to mutate BSP rates or bypass RERA guards.
2. **Secret and PIN leakage:** Exposure of `HUVO_WEBHOOK_SECRETS`, `ADMIN_TOKEN`, or 4-digit confirmation PINs in browser bundles, logs, API feeds, or error responses.
3. **Unauthorized database export:** Unauthenticated access to `GET /api/v1/db/export`.
4. **Cross-visitor state corruption and storage exhaustion:** One visitor mutating another visitor's session or exhausting `/tmp` with random UUIDs.
5. **Public simulator abuse:** Flooded requests, oversized payloads, forged sender fields, or control characters.

## Controls (Verified by Automated Tests)

- **Raw-byte HMAC-SHA256 verification (`backend/whatsapp_webhook.py`):** Signatures (`X-Hub-Signature-256` and Standard Webhooks) are computed over raw `request.body()` bytes and compared with `hmac.compare_digest`. Requests require `Content-Type: application/json`, a `<= 256 KB` body (`413 ERR_PAYLOAD_TOO_LARGE`), and a `<= 300s` timestamp skew.
- **Fail-closed admin export (`app.py`):** `GET /api/v1/db/export` returns `503 ERR_ADMIN_UNCONFIGURED` when `ADMIN_TOKEN` is unset (outside pytest) and requires `X-Admin-Token` or `Authorization: Bearer <token>` matched via `hmac.compare_digest` (`403 ERR_FORBIDDEN` otherwise).
- **PIN protection and bare 4-digit redaction (`backend/whatsapp_webhook.py`, `backend/structured_logger.py`):** 4-digit PINs are compared with `hmac.compare_digest`, expire after 30 minutes (`1800s`), and lock after 3 wrong attempts (`LOCKED`). `GET /api/v1/webhooks/whatsapp/events` masks phone numbers, redacts `CONFIRM <PIN>` and bare 4-digit PINs (`^\s*\d{4}\s*$`), and redacts `confirm_code` in `price_history`. Structured JSONL logs scrub `CONFIRM`/`CANCEL` PINs, bearer tokens, and configured secret values.
- **Encrypt-then-MAC `huvo_sim_state` cookie (`backend/session_store.py`, `simulator/app.py`):** Session snapshots are `zlib`-compressed, XOR-encrypted with a SHA-256 keystream derived from `HUVO_WEBHOOK_SECRETS`, and authenticated with HMAC-SHA256 (`huvo-snap-v2:` domain separator). The simulator stores the token in an `HttpOnly`, `SameSite=Lax`, `Path=/` cookie (`Secure` on Vercel) with a `1800s` TTL.
- **Session isolation and bounded `/tmp` storage (`backend/session_store.py`):** `X-Session-ID` must be a valid UUID (`400 ERR_INVALID_SESSION_ID`). Per-session SQLite files expire after 30 minutes and are capped at 64 stores via LRU eviction.
- **Simulator input and rate limits (`simulator/app.py`):** `SIMULATOR_MODE` defaults to `false` and is controlled solely by server environment. Pydantic models set `extra="forbid"`, reject control characters (`422 ERR_INVALID_CHARSET`), and enforce `30` requests per `60s` per IP (`429 ERR_RATE_LIMITED`).
- **HTTP security headers (`app.py`, `simulator/app.py`):** Both apps set `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and strict `Content-Security-Policy` (`script-src 'self'; frame-ancestors 'none'`).

## Out of Scope / Known Limits

- **Live Meta handset delivery:** Blocked by pending Meta Business Verification; replaced by the standalone simulator.
- **Distributed rate limiting:** Rate-limit buckets are per-instance in-memory on serverless deployments.
- **OCR / external RERA scraping:** Scanned PDFs without a text layer return `422 ERR_PDF_NO_TEXT`.

## Reporting a Vulnerability

Open a private security advisory on GitHub (`https://github.com/saahilpal/huvo.ai/security/advisories`) or contact the repository maintainer directly. Do not post live credentials or exploit payloads in public issues.
