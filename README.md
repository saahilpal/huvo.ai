# Huvo Fact Engine

[![CI](https://github.com/saahilpal/huvo.ai/actions/workflows/ci.yml/badge.svg)](https://github.com/saahilpal/huvo.ai/actions/workflows/ci.yml)

Huvo Fact Engine compiles RERA filings, cost sheets, and builder pricing updates into a deterministic SQLite store. It serves verified real estate pricing and statutory rules over REST in sub-5ms without live LLM math.

> Unofficial prototype — not affiliated with Huvo AI.

## Why It Exists

Meta Business Verification blocked live outbound WhatsApp delivery during development. To test the signed Meta Cloud API webhook pipeline end-to-end without vendor approval, the WhatsApp Simulator runs as a standalone app (`simulator/`) that constructs Meta payloads, signs raw bytes with `HUVO_WEBHOOK_SECRETS`, and posts to `POST /api/v1/webhooks/whatsapp`.

## 60-Second Demo Path

- **WhatsApp Simulator:** [https://huvo-whatsapp-simulator.vercel.app](https://huvo-whatsapp-simulator.vercel.app)
- **Fact Engine Console:** [https://huvoai.vercel.app](https://huvoai.vercel.app)
- **API Docs (Swagger):** [https://huvoai.vercel.app/docs](https://huvoai.vercel.app/docs)

1. Open [https://huvo-whatsapp-simulator.vercel.app](https://huvo-whatsapp-simulator.vercel.app) and send `hi`.
2. Open the interactive list, choose **Update Rate / Fee**, select **Base Price (BSP)**, choose **All Units**, and enter `8900`.
3. Click **Confirm**, reply with the 4-digit PIN shown in the bot message, and observe `CONFIRMED`.
4. Open [https://huvoai.vercel.app](https://huvoai.vercel.app) or use **Price History** in the simulator to verify the versioned update.

## Architecture

Huvo is split into two independent FastAPI applications:

1. **App 1 (`app.py`, repo root):** Owns domain truth, RERA statutory guards, `Decimal` pricing math, PIN staging, SQLite persistence, and `POST /api/v1/webhooks/whatsapp`.
2. **App 2 (`simulator/app.py`):** Owns only the WhatsApp chat UI, Meta payload construction, server-side HMAC-SHA256 signing, and `huvo_sim_state` cookie forwarding.

```mermaid
flowchart LR
  B["Browser (Simulator UI)"] -->|"POST /api/send"| SIM["App 2: simulator/app.py"]
  SIM -->|"HMAC-SHA256 + X-Session-ID + X-Huvo-Snapshot"| ENG["App 1: /api/v1/webhooks/whatsapp"]
  ENG -->|"processed[].outbound_messages + X-Huvo-Snapshot"| SIM
  SIM -->|"Set-Cookie: huvo_sim_state + UI JSON"| B
```

### Data Model

```mermaid
erDiagram
  PROJECTS ||--o{ TYPOLOGIES : contains
  PROJECTS ||--o{ RECONCILIATION_DIFFS : tracks
  PROJECTS ||--o{ NEGATIVE_CONSTRAINTS : enforces
  PROJECTS ||--o{ PRICE_HISTORY : logs
  PROJECTS {
    string project_id PK
    string rera_registration_number
    int active_bsp_rate_sqft
    int version
  }
  TYPOLOGIES {
    string unit_id PK
    string project_id FK
    float carpet_area_sqft
    int total_all_inclusive
  }
  PRICE_HISTORY {
    string history_id PK
    string project_id FK
    string field_name
    string old_value_dec
    string new_value_dec
    string source
    int project_version
  }
```

## Features

- **Exact `Decimal` Financial Math (`backend/financial_math.py`):** Computes BSP, EDC/IDC, covered parking, club membership, IFMS, GST (5% excluding IFMS), stamp duty (7%), loading %, carpet efficiency %, and phonetic currency (`backend/phonetic_currency.py`).
- **RERA Statutory Guard (`backend/whatsapp_extractor.py`):** Blocks updates to open parking, carpet area, possession date, and RERA ID (`STATUTORY_BLOCKED`).
- **Interactive WhatsApp Wizard (`backend/whatsapp_webhook.py`):** Supports Meta `text`, `button_reply`, and `list_reply` payloads and emits `outbound_messages` matching Meta Cloud API limits.
- **PIN & Plausibility Controls:** Rejects `>3x` BSP jumps, flags `>20%` changes as fat-finger (requiring explicit `CONFIRM <PIN>`), locks after 3 wrong PINs, and commits with optimistic locking (`version = version + 1`).
- **Cold-Start Session Isolation (`backend/session_store.py`):** Isolates visitors by UUID (`X-Session-ID`), enforces a 30-minute idle TTL and 64-session LRU cap, and persists state across serverless cold starts via Encrypt-then-MAC `HttpOnly` cookies (`huvo_sim_state`).

## Run, Test, and Deploy

### Run Locally

```bash
cp .env.example .env
export SIMULATOR_MODE=true HUVO_WEBHOOK_SECRETS=replace-with-random-local-secret HUVO_AUTHORIZED_SENDERS=+919999999999
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
```

Tail redacted structured JSONL logs in a second terminal:

```bash
.venv/bin/python3 scripts/monitor.py --from-start
```

### Run Verification

```bash
./scripts/verify.sh
```

`scripts/verify.sh` runs `ruff`, `mypy`, `vulture`, `pytest`, branch coverage (`--cov-fail-under=80`), Playwright + `axe-core`, and a frontend secret-leak grep.

### Deploy to Vercel

```bash
vercel env add HUVO_WEBHOOK_SECRETS production
vercel env add HUVO_AUTHORIZED_SENDERS production
vercel env add SIMULATOR_MODE production
vercel --prod
```

## Configuration (`.env.example`)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `SIMULATOR_MODE` | `false` | Enables `X-Huvo-Snapshot` rehydration on the Engine; must be `true` on the Simulator to accept `/api/send`. |
| `HUVO_WEBHOOK_SECRETS` | `replace-with-random-local-secret` | Comma-separated HMAC-SHA256 secrets for webhook verification and snapshot sealing. |
| `HUVO_AUTHORIZED_SENDERS` | `+919999999999` | Comma-separated E.164 phone numbers allowed to stage or commit price updates. |
| `HUVO_LOG_PATH` | `logs/huvo.log` | Structured JSONL log destination (uses `/tmp/logs/huvo.log` on Vercel). |
| `GROQ_API_KEY` | empty | Optional key for LLM bulletin extraction; falls back to deterministic regex when unset. |
| `ADMIN_TOKEN` | empty | Required bearer/`X-Admin-Token` secret for `GET /api/v1/db/export` (fail-closed when unset outside pytest). |
| `ALLOWED_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000,https://huvoai.vercel.app` | Comma-separated CORS allowed origins. |

## Security Summary

See [SECURITY.md](SECURITY.md) for the full threat model. Core controls are verified in automated tests:

- **Raw-byte HMAC-SHA256 & replay guard:** Verified in `tests/test_security_hardening.py` and `tests/test_whatsapp_webhook.py` (`X-Hub-Signature-256`, 256 KB body limit, 300s timestamp window, `(provider, message_id)` idempotency).
- **PIN & log redaction:** Verified in `tests/test_security_hardening.py` and `tests/test_monitor_and_logging.py` (`hmac.compare_digest`, 3-attempt lockout, redaction of `CONFIRM <PIN>`, bare 4-digit PINs, bearer tokens, and secrets).
- **Session isolation & Encrypt-then-MAC cookies:** Verified in `tests/test_session_persistence.py` and `tests/test_state_and_cookie_edge.py` (`huvo_sim_state` cookie, UUID validation, 30-minute TTL).
- **Strict simulator proxy validation:** Verified in `simulator/tests/test_simulator.py` (`extra="forbid"`, control-character rejection, 30 req/60s rate limit).

## Honest Limitations

- Live outbound WhatsApp delivery via Meta Cloud API is unverified because Meta Business Verification is pending.
- Scanned PDFs without a text layer are rejected (`HTTP 422 ERR_PDF_NO_TEXT`); OCR is not supported.
- On the Vercel free tier, SQLite runs in ephemeral `/tmp` storage; multi-step simulator state relies on the `huvo_sim_state` cookie (`SESSION_TTL_SECONDS=1800`).
- Rate-limit buckets are in-memory per serverless instance.

## Roadmap

1. Complete Meta Business Verification and test live outbound WhatsApp handset delivery.
2. Add CRM webhook sinks (Salesforce, HubSpot, Zoho, LeadSquared).
3. Support multi-tab `.xlsx` cost-sheet ingestion with merged cells.

## Repository Layout

- `app.py` — Fact Engine FastAPI application and REST endpoints.
- `backend/` — `financial_math.py`, `truth_store.py`, `reconciler.py`, `whatsapp_webhook.py`, `whatsapp_extractor.py`, `session_store.py`, `structured_logger.py`.
- `frontend/` — Fact Engine console HTML, CSS, and JS.
- `simulator/` — Standalone WhatsApp Simulator FastAPI app, static UI, and tests.
- `data/fixtures/` — Seeded Gurugram (`PRJ-GGM-79`) and Noida (`PRJ-NOI-150`) RERA and cost-sheet fixtures.
- `scripts/` — `verify.sh` verification gate and `monitor.py` log tailer.
- `tests/` — Engine unit, integration, security, and Playwright browser tests.

## Development Note

I directed AI coding agents during development.

## License

MIT License. See [LICENSE](LICENSE).
