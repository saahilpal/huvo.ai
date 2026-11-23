# Huvo OS · Fact Engine

Indian real estate builders provide messy PDF brochures, Excel cost sheets, and fast-changing WhatsApp messages with contradictory prices, dates, and areas.  
Voice agents misquote these numbers on live phone calls, causing buyer price shocks at sales galleries and exposing developers to regulatory penalties under RERA.  
Prompt engineers spend 60–70% of their working hours manually updating monolithic 5,000-word prompts that still hallucinate numbers under attention dilution.

**Huvo OS · Fact Engine** is an upstream fact reconciliation engine and deterministic SQLite ground-truth store (`facts.db`). It replaces manual prompt tuning with pre-computed, sub-millisecond lookups, strict decimal financial math, and scripted phonetic currency strings for live telephony agents.

---

## Live System & Quick Start

* **Production URL:** [https://huvoai.vercel.app](https://huvoai.vercel.app)
* **Interactive API Reference:** [https://huvoai.vercel.app/docs](https://huvoai.vercel.app/docs)

### One-Command Local Run

```bash
git clone https://github.com/saahilpal/huvo.ai.git && cd huvo.ai
source .venv/bin/activate
uvicorn app:app --port 8000
```
Open [http://localhost:8000](http://localhost:8000) to view the SaaS console.

### Automated Test Suite

```bash
# Run 43 backend unit and integration tests (0.26s)
pytest -v

# Run 38 headless Playwright Chrome E2E browser tests
python3 tests/test_chrome_browser_e2e.py
```

---

## System Architecture: Shift-Left Data Flow

```
                      UNSTRUCTURED BUILDER COLLATERAL
    ┌───────────────────────┬──────────────────────┬───────────────────────┐
    │   Marketing Brochure  │   Signed Cost Sheet  │ Price & Inventory News│
    │   (PDF / Text Layer)  │    (Excel / CSV)     │ (Sales Rate Revisions)│
    └───────────┬───────────┴──────────┬───────────┴───────────┬───────────┘
                │                      │                       │
                ▼                      ▼                       ▼
    ┌──────────────────────────────────────────────────────────────────────┐
    │                 DOMAIN-SPLIT AUTHORITY RECONCILER                    │
    │                                                                      │
    │  • Statutory / Legal Facts (Carpet Area, RERA ID, Handover, Parking) │
    │    ──> RERA Filings ALWAYS WIN (Marketing claims rejected)           │
    │                                                                      │
    │  • Commercial / Pricing Facts (Base Rate [BSP], Withdrawn Schemes)   │
    │    ──> LATEST SALES UPDATE WINS (Older cost sheets overridden)       │
    │                                                                      │
    │  • Mandatory Add-ons (EDC/IDC, Parking Bay, Club, IFMS, GST, Stamp)  │
    │    ──> SIGNED COST SHEET WINS (Strict Python Decimal arithmetic)     │
    └──────────────────────────────────┬───────────────────────────────────┘
                                       │
                                       ▼
    ┌──────────────────────────────────────────────────────────────────────┐
    │                    CANONICAL SQLITE TRUTH STORE                      │
    │                          (data/facts.db)                             │
    │                                                                      │
    │   • Sub-millisecond indexed primary-key lookups                      │
    │   • Loading % Formula: ((Super - Carpet) / Carpet) * 100             │
    │   • Carpet Efficiency %: (Carpet / Super) * 100                      │
    │   • Phonetic Voice Output: "1 crore 97 lakh rupees" (TTS safe)       │
    │   • Prohibited Parking: Coded as ₹0 / Not Saleable (RERA)            │
    └──────────────────┬───────────────────────────────┬───────────────────┘
                       │                               │
                       ▼                               ▼
    ┌─────────────────────────────────────┐ ┌──────────────────────────────┐
    │        DETERMINISTIC REST API       │ │    HUVO OS · FACT ENGINE     │
    │          (< 1ms Read SLA)           │ │  (Calm B2B SaaS Interface)   │
    │                                     │ │                              │
    │  GET  /api/v1/projects/{id}/pricing │ │  • 1. Sources & Updates      │
    │  POST /api/v1/projects/{id}/recompile││  • 2. Verified Price & Voice │
    │  POST /api/v1/audit/run             │ │  • 3. Pre-Launch Fact Checks │
    └──────────────────┬──────────────────┘ └──────────────────────────────┘
                       │
                       ▼
    ┌──────────────────────────────────────────────────────────────────────┐
    │             TELEPHONY / VOICE AGENT BOUNDARY (Vapi, Retell)          │
    │                                                                      │
    │  Voice agents receive pre-computed numbers & phonetic speech strings.│
    │  Zero mental math during speech generation. Zero audio dead air.     │
    └──────────────────────────────────────────────────────────────────────┘
```

---

## What is Deterministic vs. What Uses an LLM

To ensure factual reliability and zero rate-limit risk on free tiers, we strictly separate language extraction from numerical truth:

| Component | Technology | Rationale |
| :--- | :--- | :--- |
| **Price & Inventory Bulletin Parsing** | **Groq LLM** (`llama-3.3-70b-versatile`) with **Deterministic Regex Fallback** | Natural language sales messages vary in syntax. Groq parses the deltas in ~500ms; if offline or rate-limited, local regex runs in 0.6ms with local SHA-256 disk caching. |
| **Authority Reconciliation** | **Deterministic Python Rules** | Legal hierarchies are non-negotiable logic (statutory RERA rules always override commercial claims; latest timestamped update overrides older rates). Never delegated to a prompt. |
| **Financial Arithmetic** | **Pure Python `decimal.Decimal`** | Real estate pricing involves multi-tier additions (BSP, EDC, PLC, parking, IFMS, 5% GST, and 7% stamp duty). LLMs are language predictors and must never compute currency totals. |
| **Runtime Fact Lookups** | **SQLite WAL Index** | Sub-millisecond indexed reads (`< 1ms`) directly from `facts.db`. Leaves 350ms+ buffer for downstream streaming TTS (Cartesia, ElevenLabs, Deepgram). |
| **Pre-Launch Fact Assertions** | **Deterministic Regression Suite** | 20 hard RERA legal, area, and financial invariants tested in `< 1ms` against SQLite facts before deployment. |

---

## Measured Performance Benchmarks

Measured on Apple Silicon (M-series) and Vercel Serverless:

| Operation | SLA Target | Measured Latency | Verification Method |
| :--- | :--- | :--- | :--- |
| **Unit Pricing & Speech Lookup** | `< 5.0 ms` | **0.82 ms** | In-process indexed SQLite WAL query |
| **Pre-Launch Fact Check (20 Assertions)** | `< 50.0 ms` | **0.54 ms** | Automated 20-point RERA assertion suite |
| **Price & Inventory Update** | `< 1,500 ms` | **0.60 ms** (Local/Cache) / **~480 ms** (Groq) | Delta extraction + Decimal recalculation + DB commit |
| **Backend Test Suite** | 100% Pass | **0.26 s** | **43 / 43 passed** (`pytest`) |
| **Browser E2E Test Suite** | 100% Pass | **14.2 s** | **38 / 38 passed** (`Playwright / Chromium`) |

---

## Input Validations & Edge-Case Guards

The system enforces 8 explicit guardrails across the API boundary and UI:

1. **Empty / Whitespace Input:** Rejected with HTTP 400 (`ERR_EMPTY_UPDATE`). Submit button is automatically disabled when input is empty.
2. **Oversized Input / Paste Bomb:** Text input is hard-capped at 2,000 characters; file uploads are capped at 2 MB with HTTP 413 (`ERR_PAYLOAD_TOO_LARGE`).
3. **Absurd / Negative Price Range:** Rates outside valid real estate ranges (`< ₹1,000/sq ft` or `> ₹2,00,000/sq ft`) are rejected with HTTP 422 (`ERR_INVALID_PRICE_RANGE`).
4. **Statutory Override Block:** Commercial updates attempting to alter statutory facts (e.g. *"Change RERA carpet area to 1850 sq ft"* or *"Sell open parking for 3 lakh"*) are blocked; RERA statutory facts remain unchanged and an inline warning is shown.
5. **Gibberish / Unrelated Text:** Text with no recognizable rate or inventory changes returns a neutral `NO_CHANGES_DETECTED` notice, leaving existing SQLite facts untouched.
6. **XSS & SQL Injection Safety:** All dynamic UI values are inserted via `textContent` or text nodes; all SQLite queries use strict parameterized bindings.
7. **Safe In-Memory Document Parsing:** Uploaded collateral is parsed in memory using Python's `io.BytesIO`. Files are never written to disk, preventing path traversal and disk leaks.
8. **Double-Click & Timeout Protection:** The Apply button disables during in-flight requests. Groq LLM requests enforce an 8-second timeout, falling back automatically to local rules.

---

## API Endpoints Reference

### 1. Health Probe
* `GET /health`  
  Returns service status and engine version.

### 2. Project List & Metadata
* `GET /api/v1/projects`  
  Lists registered projects with active rates and unit counts.
* `GET /api/v1/projects/{project_id}`  
  Returns reconciled project metadata, source conflict ledger, and blocked claims.

### 3. Unit Pricing & Speech Lookup (<1ms)
* `GET /api/v1/projects/{project_id}/units/{unit_id}/pricing`  
  Returns deterministic itemized pricing, loading %, carpet efficiency %, and ready-to-speak voice agent strings.

### 4. Price & Inventory Update (<1.5s)
* `POST /api/v1/projects/{project_id}/recompile`  
  Body: `{"bulletin_text": "..."}`  
  Extracts price revisions, sold-out inventory, and withdrawn schemes via Groq LLM (or deterministic local rules); updates SQLite atomically.

### 5. Document Collateral Upload
* `POST /api/v1/projects/{project_id}/upload?filename=...`  
  Accepts raw binary stream (`application/octet-stream`). Parses PDF/CSV in memory, runs reconciliation, and returns extracted vs blocked fields.

### 6. Pre-Launch Fact Assertions (<1ms)
* `POST /api/v1/audit/run`  
  Executes the 20-point pre-launch assertion suite and returns pass/fail records.
* `GET /api/v1/audit/export?project_id=PRJ-GGM-79`  
  Exports the compliance audit report as JSON.

---

## Honest System Limits

This engine is designed for factual accuracy and sub-millisecond lookup speed. Here is what this prototype does **not** do:

1. **No OCR for scanned, unsearchable PDFs:** Requires digital PDFs with readable text layers, CSVs, or text updates. Scanned raster images without OCR layers are rejected cleanly.
2. **No automated RERA portal scraping:** State RERA portals (HARERA, MahaRERA, UP RERA) use dynamic CAPTCHAs and session tokens; statutory records must be provided as digital registration filings.
3. **No custom TTS telephony synthesis:** Generates formatted phonetic currency strings (`"1 crore 97 lakh rupees"`) and structured JSON contracts intended for downstream telephony gateways (Vapi, Retell, LiveKit) and TTS providers (ElevenLabs, Cartesia, Deepgram).
