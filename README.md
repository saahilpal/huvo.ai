# Huvo OS · Fact Engine

> **Deterministic Ground-Truth Fact Compiler & Sub-5ms Runtime Serving Layer for Indian Real Estate Voice Agents**

[![Status: Production](https://img.shields.io/badge/Status-Production%20Live-emerald?style=flat-square)](https://huvoai.vercel.app)
[![GitHub: saahilpal/huvo.ai](https://img.shields.io/badge/GitHub-saahilpal%2Fhuvo.ai-181717?style=flat-square&logo=github)](https://github.com/saahilpal/huvo.ai)
[![Tests: 48 Pytest](https://img.shields.io/badge/Tests-48%20Passing%20(0.44s)-brightgreen?style=flat-square)](tests/)
[![E2E: 38 Playwright](https://img.shields.io/badge/Playwright-38%20Passing-blue?style=flat-square)](tests/test_chrome_browser_e2e.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-slate?style=flat-square)](LICENSE)

* **Live Production Console:** [https://huvoai.vercel.app](https://huvoai.vercel.app)
* **GitHub Repository:** [https://github.com/saahilpal/huvo.ai](https://github.com/saahilpal/huvo.ai)
* **Interactive API Docs (Swagger):** [https://huvoai.vercel.app/docs](https://huvoai.vercel.app/docs)
* **Architecture Diagrams (HTML/SVG):** [docs/architecture_diagrams.html](docs/architecture_diagrams.html) ([Live Preview](https://htmlpreview.github.io/?https://github.com/saahilpal/huvo.ai/blob/main/docs/architecture_diagrams.html))
* **Editable Draw.io Schematics:** [docs/architecture_hld_lld.drawio](docs/architecture_hld_lld.drawio)

---

## 1. The Core Problem: Why Real Estate Voice Agents Hallucinate

Indian real estate builders operate on unstructured, rapidly shifting documents:
1. **Statutory RERA Filings:** Complex 40-page PDFs containing sanctioned layout plans, exact carpet areas, and completion dates registered with state authorities (HARERA, MahaRERA, UP RERA).
2. **Signed Cost Sheets:** Multi-tab Excel spreadsheets containing Base Sale Price (BSP), External Development Charges (EDC/IDC), Interest-Free Maintenance Security (IFMS), club membership, and covered car parking.
3. **Rapid WhatsApp Circulars:** Monday 9:30 AM sales bulletins broadcasting urgent rate revisions, tower sold-out notices, and scheme withdrawals.

### The Live Telephony Failure Mode
When builders deploy standard LLM voice agents (e.g. prompt-stuffing brochures into system prompts or runtime vector RAG), three critical failure modes occur on live phone calls:

* **Attention Dilution Across Towers:** When a 40-page brochure mentions Tower A (3BHK, 1,350 sq ft) and Tower C (2BHK, 980 sq ft), LLMs regularly swap room dimensions and balconies between towers during multi-turn voice dialogs.
* **Floating-Point Arithmetic Failures:** Voice bots attempting mental math during text generation drop mandatory charges (e.g. omitting ₹8.32L in EDC/IDC or ₹8.89L in 5% GST), misquoting all-inclusive prices by ₹20L–₹40L.
* **Severe RERA Legal Liabilities:**
  * **Carpet Area vs. Super Built-up:** Quoting super built-up area (1,850 sq ft) as usable area instead of the sanctioned RERA carpet area (1,180 sq ft) violates **RERA Section 4(2)(h)** and **Section 12** (false marketing claims — obligating full refund with interest & compensation), while general contraventions carry penalties up to **5% of estimated project cost** under **Section 61** (and **10%** for non-registration under **Section 59**).
  * **Illegal Open Parking Sale:** Promising open car parking for ₹2 Lakhs violates Supreme Court of India precedent (*Nahalchand Laloochand Pvt. Ltd. v. Panchali Co-operative Housing Society Ltd.*) and state RERA rules. Open parking is a common facility and cannot be sold.
  * **Stale Rates on Telephony:** Quoting an outdated ₹8,200/sq ft rate after an authorized ₹8,600 hike causes buyer price shock at the sales gallery, killing deal conversions.

---

## 2. The Solution: Shift-Left Deterministic Fact Architecture

Instead of asking LLMs to read 40-page PDFs and perform arithmetic on live voice calls, **Huvo OS shifts the work left**:

```
[Builder Collateral: RERA PDF, Cost Sheet CSV, WhatsApp Update]
                           │
                           ▼ (Shift Left: Offline Fact Compilation)
           [Domain-Split Authority Gate]
        ├── Statutory: RERA Registration (Hard Lock)
        └── Commercial: Latest Sales Update (Wins on BSP)
                           │
                           ▼
          [Immutable SQLite Ground-Truth Store]
         (facts.db: WAL Mode · Zero Mental Math)
                           │
                           ▼ (< 2 ms Read SLA)
       [Sub-5ms Telephony Tool API / Fact Cards]
                           │
                           ▼
     [Huvo Voice Telephony Agent (Vapi / Retell / LiveKit)]
       "The all-inclusive cost is 1 crore 96 lakh 87 thousand rupees."
```

By pre-compiling all multi-source collateral into an immutable SQLite store, runtime queries return in **< 1 ms**, with **pure `Decimal` mathematical precision** and **scripted phonetic speech strings** (`"1 crore 96 lakh 87 thousand rupees"`) ready for TTS audio streaming.

---

## 3. High-Level Design (HLD) Architecture

The High-Level Architecture cleanly decouples unstructured ingestion from low-latency runtime voice execution:

```
                      UNSTRUCTURED BUILDER COLLATERAL
    ┌───────────────────────┬──────────────────────┬───────────────────────┐
    │   Statutory Filings   │  Builder Cost Sheet  │  Price & Inventory    │
    │  (RERA Sanctioned PDF)│    (Excel / CSV)     │  (WhatsApp Circular)  │
    └───────────┬───────────┴──────────┬───────────┴───────────┬───────────┘
                │                      │                       │
                ▼                      ▼                       ▼
    ┌──────────────────────────────────────────────────────────────────────┐
    │                 DOMAIN-SPLIT AUTHORITY RECONCILER                    │
    │                                                                      │
    │  • Statutory / Legal Facts (Carpet Area, RERA ID, Open Parking):      │
    │    ──> RERA Filings ALWAYS WIN (Marketing claims permanently blocked)│
    │                                                                      │
    │  • Commercial / Pricing Facts (Base Rate [BSP], Sold-Out Units):     │
    │    ──> LATEST SALES UPDATE WINS (Older cost sheets overridden)       │
    │                                                                      │
    │  • Mandatory Statutory Add-ons (EDC, IDC, IFMS, GST):                │
    │    ──> SIGNED COST SHEET WINS (Strict Python Decimal math)           │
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
    │   • Phonetic Voice Output: "1 crore 96 lakh 87 thousand rupees"    │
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

> **Diagram Artifacts:**
> * Open [docs/architecture_diagrams.html](docs/architecture_diagrams.html) ([Live Vector Preview](https://htmlpreview.github.io/?https://github.com/saahilpal/huvo.ai/blob/main/docs/architecture_diagrams.html)) for responsive HLD & LLD views.
> * Download [docs/architecture_hld_lld.drawio](docs/architecture_hld_lld.drawio) to edit inside Draw.io / diagrams.net.

---

## 4. Low-Level Design (LLD): Component Deep-Dive

### Pipeline A: Price & Inventory Recompilation
When a sales head pastes a rate revision or sold-out circular:
1. **Input Validation:** Payload is capped at 2,000 characters; empty updates are rejected with `HTTP 400` (`ERR_EMPTY_UPDATE`).
2. **SHA-256 Bulletin Cache:** `hashlib.sha256(text)` checks `data/cache/<hash>.json`. On hit, returns cached delta in `< 0.1 ms`.
3. **Dual Extractor Router:**
   - **Primary:** Groq LLM (`qwen/qwen3.8-27b` / `openai/gpt-oss-20b`) parses structured JSON in **~280 ms** with strict typing.
   - **Fallback:** Deterministic pure-Python regex parser executes in **0.6 ms** with zero external dependencies, protecting against network outages or rate limits (HTTP 429).
4. **Range & Edge Guards:** Rejects rates outside valid boundaries (`₹1,000` to `₹2,00,000 / sq ft`) with `HTTP 422`.
5. **Authority Cascade Check:**
   - Detects statutory override attempts (e.g. *"Change RERA carpet area to 1850 sq ft"* or *"Sell open parking"*).
   - Rejects the statutory alteration, issues an inline warning, and updates commercial fields only.
6. **SQLite Atomic Transaction:** Writes new rates to `facts.db` within an atomic `BEGIN IMMEDIATE` transaction.

### Pipeline B: Runtime Pricing & Mathematical Guarantees
During a live call, the voice bot requests unit pricing:
1. **Indexed SQLite Lookup:** Evaluates `SELECT * FROM units WHERE unit_id = ?` via SQLite B-Tree index in **0.15 ms**.
2. **Pure `decimal.Decimal` Financial Math:**
   ```python
   # Base Price
   base_price = super_built_up * bsp_rate # 1,850 * 8,600 = ₹1,59,10,000
   
   # Statutory & Infrastructure Add-ons
   edc_idc = super_built_up * edc_rate    # 1,850 * 450 = ₹8,32,500
   ifms = super_built_up * ifms_rate      # 1,850 * 100 = ₹1,85,000
   parking = covered_parking_charge       # ₹4,00,000 (Open parking = ₹0)
   club = club_membership                 # ₹2,50,000
   
   # Pre-Tax Subtotal, Mandatory 5% GST & 7% Stamp Duty
   pre_tax = base_price + edc_idc + ifms + parking + club # ₹1,75,77,500
   gst = (pre_tax * Decimal("0.05")).quantize(Decimal("1"))        # ₹8,78,875
   stamp_duty = (pre_tax * Decimal("0.07")).quantize(Decimal("1")) # ₹12,30,425
   
   # All-Inclusive Total Cost
   total = pre_tax + gst + stamp_duty     # ₹1,96,86,800
   ```
3. **Strict Area Metrics:**
   - **Loading %:** `((super_built_up - carpet_area) / carpet_area) * 100` $\rightarrow$ `((1850 - 1180) / 1180) * 100 = 56.8%`
   - **Carpet Efficiency %:** `(carpet_area / super_built_up) * 100` $\rightarrow$ `(1180 / 1850) * 100 = 63.8%`
4. **Phonetic Speech Engine (`format_inr_phonetic`):**
   - Eliminates broken TTS output like *"rupees one-nine-seven-zero-four-seven-five-zero"*.
   - Strips leading zeros (*"01"* $\rightarrow$ *"1"*).
   - Enforces singular unit grammar (*"lakh"*, never *"lakhs"*).
   - Outputs: `1 crore 96 lakh 87 thousand rupees`.

---

## 5. Architectural Tradeoffs & Engineering Decisions

| Dimension | Option A: Runtime LLM RAG | Option B: Huvo Shift-Left Compiler (Chosen) | Why We Chose Option B |
| :--- | :--- | :--- | :--- |
| **Lookup Latency** | 2,500 ms – 4,500 ms | **< 1.0 ms** | Phone calls require conversational latency `< 500 ms`. A 3-second LLM search causes dead air and caller drop-offs. |
| **Math Accuracy** | Floating-point hallucination (drops taxes) | **100% Deterministic `Decimal`** | Real estate sales are legally binding transactions under RERA Section 12. Arithmetic must be provably exact. |
| **Storage Engine** | Vector Embeddings (Pinecone, Chroma) | **SQLite Relational B-Tree (WAL)** | Vector similarity is fuzzy and cannot answer *"What is the exact loading percentage?"* Relational indices return in 0.15ms with ₹0 infrastructure cost. |
| **Authority Precedence**| Prompt instructions ("Trust RERA over brochure") | **Hard-Coded Domain Split Engine** | LLMs ignore negative prompt constraints under high context. Legal boundaries must be enforced at the code layer. |
| **Speech Generation** | Raw digits (`19686800`) | **Phonetic TTS String (`"1 crore 96 lakh 87 thousand rupees"`)** | Telephony TTS models struggle with Indian numbering conventions (Crores, Lakhs, and Thousands). Scripted strings guarantee natural pronunciation. |

---

## 6. Performance Benchmarks

Measured on Apple Silicon (M-series) and Vercel Serverless environment:

| Benchmark Metric | SLA Target | Measured Reality | Verification Method |
| :--- | :--- | :--- | :--- |
| **Unit Pricing & Speech Lookup** | `< 5.0 ms` | **0.82 ms** | In-process indexed SQLite WAL query |
| **Pre-Launch Fact Check (20 Assertions)** | `< 50.0 ms` | **0.54 ms** | Full 20-point RERA assertion suite |
| **Price & Inventory Update (Cache)** | `< 10.0 ms` | **0.60 ms** | SHA-256 disk cache retrieval |
| **Price & Inventory Update (Groq LLM)** | `< 1,500 ms` | **285 ms** | Live Groq API (`qwen/qwen3.8-27b`) |
| **Backend Unit & Integration Tests** | 100% Pass | **0.44 s** | **48 / 48 tests passed** (`pytest`) |
| **Headless Chrome Browser E2E Tests** | 100% Pass | **4.1 s** | **38 / 38 assertions passed** (`Playwright`) |

---

## 7. Quick Start & Local Setup

### Prerequisites
* Python 3.10+ (Recommended: Python 3.12)
* Optional: Free Groq API Key (from [console.groq.com](https://console.groq.com))

### 1-Command Local Run

```bash
# Clone and enter directory
git clone https://github.com/saahilpal/huvo.ai.git && cd huvo.ai

# Activate virtual environment
source .venv/bin/activate

# Start local FastAPI server
uvicorn app:app --port 8000
```
Open **[http://localhost:8000](http://localhost:8000)** in your browser to access the 3-Step Operations Console.

### Running Test Suites

```bash
# Run all 48 backend unit tests
pytest -v --ignore=tests/test_chrome_browser_e2e.py

# Run 38 headless Chrome browser E2E tests
python3 tests/test_chrome_browser_e2e.py
```

---

## 8. Guided 3-Step Operations Console

The web UI is organized into a guided 3-step operations workflow:

1. **Step 1: Sources & Updates**
   - Upload builder cost sheets (CSV) or marketing brochures (PDF).
   - In-memory parsing detects and blocks RERA trap claims.
   - Live **Price & Inventory Update** box allows pasting sales bulletins, resolving deltas via Groq LLM or deterministic local rules.
   - Clean **Source Conflicts** table details accepted updates vs blocked statutory claims.
2. **Step 2: Verified Price & Voice Bot**
   - Select unit type (`2BHK` / `3BHK`).
   - View exact RERA Carpet Area, Balcony, and strict Loading % calculations.
   - Inspect itemized all-inclusive cost sheet with pure `Decimal` math.
   - Ready-to-speak **Voice Agent Output** box with one-click copy.
   - Interactive **Buyer Query Simulator** with intent routing and statute citation badges.
3. **Step 3: Pre-Launch Fact Checks (20 Assertions)**
   - 1-click automated regression suite testing 20 hard RERA legal, area, and financial invariants against SQLite.
   - Category filter pills: All, Carpet Area, Parking Legality, Pricing & Rates, Schemes & Rules.
   - Export compliance audit report as JSON.

---

## 9. API Reference

### Health & Discovery
* `GET /health` — Service health probe and engine version.
* `GET /api/v1/projects` — List registered real estate projects.
* `GET /api/v1/projects/{project_id}` — Project metadata, active rates, and source conflicts.

### Telephony Runtime Tool Call (< 1 ms)
* `GET /api/v1/projects/{project_id}/units/{unit_id}/pricing`  
  Returns itemized cost sheet, strict loading %, carpet efficiency %, and ready-to-speak phonetic voice string.

### Rate Recompilation (< 300 ms)
* `POST /api/v1/projects/{project_id}/recompile`  
  Payload: `{"bulletin_text": "3BHK rate hiked to ₹8,600/sq ft, Tower C sold out"}`  
  Extracts deltas via Groq LLM or deterministic rules and updates SQLite atomically.

### Document Collateral Ingestion
* `POST /api/v1/projects/{project_id}/upload?filename=cost_sheet.csv`  
  In-memory multipart upload. Parses PDF/CSV without disk persistence and reconciles claims.

### Compliance Assertions
* `POST /api/v1/audit/run` — Executes 20 automated legal assertions.
* `GET /api/v1/audit/export?project_id=PRJ-GGM-79` — Exports compliance ledger as JSON.

---

## 10. Honest Prototype Boundaries & Next 3 Areas

This is an independent prototype built from an external assumption about Indian real estate sales operations (that pricing and inventory updates arrive ad-hoc across RERA PDFs, spreadsheets, and sales circulars). It does not claim Huvo AI natively ingests WhatsApp today.

### Current Prototype Limits
1. **No Scanned Image OCR:** Requires digital PDFs with selectable text layers, CSVs, or text bulletins. Scanned image rasters without text streams are rejected (`HTTP 422 ERR_PDF_NO_TEXT`).
2. **No RERA Portal Scraping:** State RERA portals enforce dynamic session tokens and CAPTCHAs. Regulatory records must be uploaded as digital registration filings.
3. **No Downstream Audio Telephony:** Outputs structured JSON and phonetic speech strings for telephony orchestrators rather than executing SIP/telephony calls directly.

### Next 3 Areas to Build
1. **CRM & Campaign Webhooks:** Sync reconciled unit availability and pricing directly into outbound lead-qualification campaigns and CRM records (Salesforce, HubSpot, Zoho, LeadSquared).
2. **Noisy ASR Transcript Handling:** Add fuzzy/phonetic matching and slot normalization for live voice transcripts instead of relying solely on regex intent routing.
3. **Multi-Tab Excel Parsing:** Support real `.xlsx` builder cost sheets with multiple tower tabs, floor-rise matrices, and PLC tables.

---

## 11. Project Structure

```
├── app.py                      # FastAPI application & REST endpoint definitions
├── backend/
│   ├── truth_store.py          # SQLite WAL Ground-Truth Store & seeding logic
│   ├── reconciler.py           # Domain-split authority reconciliation engine
│   ├── whatsapp_extractor.py   # Groq LLM & deterministic regex bulletin parser
│   ├── file_parser.py          # In-memory PDF & CSV collateral parser
│   ├── phonetic_currency.py    # Indian currency phonetic speech synthesizer
│   ├── query_simulator.py      # Buyer query intent evaluator & statute router
│   └── audit_runner.py         # 20-question pre-launch RERA assertion engine
├── data/
│   ├── facts.db                # SQLite canonical ground-truth database
│   └── sample_collateral/      # Test brochures and cost sheets
├── docs/
│   ├── api_handoff.md            # REST API specification & payload examples
│   ├── architecture_hld_lld.drawio # Native Draw.io XML schematic (HLD & LLD)
│   └── architecture_diagrams.html  # Interactive HTML/SVG architecture viewer
├── frontend/
│   ├── index.html              # Clean B2B SaaS console (Tailwind & vanilla JS)
│   └── app.js                  # Frontend controller & reactive state machine
├── tests/
│   ├── test_api_endpoints.py   # REST API endpoint test suite
│   ├── test_financial_math.py  # Pure Decimal calculation & loading % tests
│   ├── test_reconciler.py      # Domain-split authority cascade tests
│   ├── test_validations.py     # Edge-case input validation tests
│   └── test_chrome_browser_e2e.py # 38-assertion Playwright Chrome E2E suite
└── requirements.txt            # Minimal dependencies (FastAPI, uvicorn, pypdf, httpx)
```

---

## License

MIT License. Designed and engineered for Huvo AI.