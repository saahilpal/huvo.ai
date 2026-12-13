# Huvo OS · Fact Engine

> Unofficial prototype — not affiliated with Huvo AI.

Deterministic fact compiler and sub-5ms REST API for Indian real estate voice agents.

* **Live Console:** [https://huvoai.vercel.app](https://huvoai.vercel.app)
* **API Docs (Swagger):** [https://huvoai.vercel.app/docs](https://huvoai.vercel.app/docs)
* **Architecture Diagrams:** [docs/architecture_diagrams.html](docs/architecture_diagrams.html) · [docs/architecture_hld_lld.drawio](docs/architecture_hld_lld.drawio)
* **API Contract:** [docs/api_handoff.md](docs/api_handoff.md)

---

## 1. Problem & Approach

Indian real estate builders maintain pricing and legal terms across three conflicting sources:
1. **RERA Filings (`rera.json`):** Sanctioned carpet area, RERA ID, handover date, and common-area rules.
2. **Cost Sheets (`cost_sheet.csv`):** BSP, EDC/IDC, covered parking, club fee, IFMS, GST, and stamp duty.
3. **Sales Bulletins (Text / WhatsApp):** Rate hikes, sold-out towers, and scheme withdrawals.

Instead of running vector RAG or LLM math on live phone calls, this prototype compiles sources upstream into SQLite (WAL mode) and serves verified facts over REST in `< 5 ms`.

### Architecture & Schema

```mermaid
flowchart LR
  src["RERA JSON + Cost Sheet CSV + Sales Bulletin"] --> ext["Groq / Regex Extractor (PARSER_VERSION v2)"]
  ext --> gate["Split-Authority Gate"]
  gate --> db["SQLite WAL (facts.db / per-session DB)"]
  db --> api["FastAPI (<5ms Lookup / Query / Audit)"]
```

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

---

## 2. Core Rules & Verified Numbers

* **Domain-Split Authority:**
  * Statutory facts (RERA carpet area, completion date, open parking ban) always come from RERA filings.
  * Commercial facts (BSP, inventory status, ancillary fees) layer incrementally onto stored SQLite state; ambiguous updates return `needs_review` and change nothing.
* **Exact `Decimal` Financial Math (`backend/financial_math.py`):**
  * **Sector 79 3BHK (`TOW-B-3BHK-LUX` at `₹8,600/sq ft`):**
    * Base Price (`1,850 × 8,600`): `₹1,59,10,000`
    * Add-ons (`EDC/IDC ₹8,32,500` + `Covered Parking ₹4,00,000` + `Club ₹2,50,000` + `IFMS ₹1,85,000`): `₹16,67,500`
    * **GST (5% on `BSP + EDC/IDC + Parking + Club`, excluding IFMS):** `₹8,69,625` *(Same GST base applied to Noida as an explicit assumption; stamp duty stays on pre-tax subtotal with a `TODO`.)*
    * **Stamp Duty (7%):** `₹12,30,425`
    * **All-Inclusive Total:** `₹1,96,77,550`
    * **Phonetic Speech (`backend/phonetic_currency.py`):** `"1 crore 96 lakh 78 thousand rupees"`
  * **Loading %:** `((1850 - 1180) / 1180) * 100 = 56.8%`
  * **Carpet Efficiency %:** `(1180 / 1850) * 100 = 63.8%`
* **Legal Basis:**
  * **RERA Section 12:** False statements obligate refund with interest and compensation.
  * **RERA Section 61 / 59:** General contraventions carry penalties up to 5% of project cost (10% for non-registration under Section 59).
  * **Supreme Court *Nahalchand Laloochand* (2010) & RERA Section 2(n):** Open parking cannot be sold (`Not Saleable (RERA)`).
* **Dual Extractor (`backend/whatsapp_extractor.py`):**
  * Groq LLM (`qwen/qwen3.8-27b`, `openai/gpt-oss-20b`, `llama-3.3-70b-versatile`) with deterministic regex fallback (`< 1 ms`).
  * Versioned SHA-256 cache (`PARSER_VERSION = "v2"`); failed Groq fallbacks are never cached.
* **Safety & Isolation (`app.py`):**
  * Per-browser session isolation via `X-Session-ID` header.
  * `GET /api/v1/db/export` gated by `ADMIN_TOKEN` when configured.
  * Restricted CORS (`ALLOWED_ORIGINS`), `QueryRequest.question` capped at 500 chars, and generic HTTP 500 messages.

---

## 3. Quick Start & Verification

```bash
source .venv/bin/activate
uvicorn app:app --port 8000
```

Run the test suite:
```bash
.venv/bin/pytest -q --ignore=tests/test_chrome_browser_e2e.py
```

---

## 4. Inbound WhatsApp Webhook (`backend/whatsapp_webhook.py`)

Zero-LLM deterministic webhook supporting **Standard Webhooks** and **Meta WhatsApp Cloud API** (with 2-way Graph API `v25.0` replies via `HUVO_META_ACCESS_TOKEN`):
* **Fail-Closed Security:** Strict 1-to-1 `(Content-Type, signature)` binding (`application/json`), `±300s` replay window, `whsec_` / `HUVO_WEBHOOK_SECRETS` HMAC-SHA256 verification, and `HUVO_META_VERIFY_TOKEN` handshake.
* **State Machine & Optimistic Locking:** Env-driven E.164 sender whitelist (`HUVO_AUTHORIZED_SENDERS` -> `authorized_senders`), atomic `message_id` idempotency (`whatsapp_webhook_events`), RERA statutory blocks before staging, `±20%` fat-finger mandatory 4-digit `CONFIRM <code>`, `version = version + 1` optimistic locking, and append-only `price_history` (`GET /api/v1/projects/{project_id}/history`) inside single `BEGIN IMMEDIATE` transactions.
* **Vercel `/tmp` Note:** `GET /api/v1/webhooks/whatsapp/events` masks phone numbers (`+91••••••3210`), redacts live `CONFIRM` OTPs, and reports `"storage_mode": "ephemeral_tmp"` when `VERCEL=1`.

### CLI Testing Guide
```bash
export HUVO_WEBHOOK_SECRETS="whsec_$(python3 -c 'import base64; print(base64.b64encode(b"my-local-secret").decode())'),my-local-secret"
export HUVO_AUTHORIZED_SENDERS="+919999999999"
.venv/bin/uvicorn app:app --port 8000
```

Send a signed **Standard Webhooks** update (`BSP 8900`), then inspect events:
```bash
python3 - << 'EOF' | xargs -I{} curl -sS -X POST http://127.0.0.1:8000/api/v1/webhooks/whatsapp -H "Content-Type: application/json" -H "webhook-id: msg-cli-1" -H "webhook-timestamp: $(date +%s)" -H "webhook-signature: {}" -d '{"sender":"+919999999999","text":"BSP 8900","message_id":"msg-cli-1"}'
import base64, hashlib, hmac, os, time
ts = int(time.time())
body = '{"sender":"+919999999999","text":"BSP 8900","message_id":"msg-cli-1"}'
sig = base64.b64encode(hmac.new(b"my-local-secret", f"msg-cli-1.{ts}.{body}".encode(), hashlib.sha256).digest()).decode()
print(f"v1,{sig}")
EOF

curl -sS http://127.0.0.1:8000/api/v1/webhooks/whatsapp/events
```

---

## 5. Prototype Limits & Next 3 Areas

This is an independent prototype built from an external assumption about Indian real estate ops; it does not claim Huvo AI natively ingests WhatsApp today.

**Limits:**
1. No scanned-image OCR (`HTTP 422 ERR_PDF_NO_TEXT`).
2. No state RERA portal scraping.
3. No live SIP/audio telephony; outputs JSON and phonetic text.
4. On Vercel serverless, SQLite runs in `/tmp` and resets on cold starts.

**Next 3 Areas:**
1. CRM & outbound campaign webhooks (Salesforce, HubSpot, Zoho, LeadSquared).
2. Noisy ASR transcript intent classification beyond regex/keyword matching.
3. Multi-tab `.xlsx` cost-sheet parsing with merged cells.

---

## License

MIT License.
