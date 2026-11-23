# Huvo AI Real Estate Voice Agent: Master Prototype Specification
**Document Reference:** `docs/03_master_prototype_spec.md`  
**Role:** Sub-Agent 3: Gap & Blind-Spot Surgeon (Auditor + Non-Biased Judge)  
**Input Documents:** `docs/01_problem_reality_report.md`, `docs/02_two_option_prototype_spec.md`  
**Execution Constraints:** 1–2 Day Build, ₹0 Budget (Zero Paid Services/APIs), <100 MB RAM, Zero Code (Pure Engineering Specification)

---

## 1. Executive Critique & Proposal Autopsy

A rigorous audit of the two proposed architectures in `docs/02_two_option_prototype_spec.md` reveals critical blind spots, false assumptions, and unnecessary bloat in both designs. Neither can be accepted as written. Below is the unvarnished engineering autopsy.

### 1.1 Autopsy of Option A (Offline Fact Compiler & Ground-Truth Store)

While Option A targets the correct root cause (upstream data reconciliation), Sub-Agent 2 slipped in dangerous complexities and false simplifications:

1. **The "File Upload in UI" Distraction:**
   Sub-Agent 2 designed a two-screen interface where an operator uploads a 40-page PDF, a multi-tab Excel sheet, and a WhatsApp text file. This is a fatal demo trap. Real estate brochures are unstandardized visual art files created in Adobe InDesign. If an evaluator uploads an arbitrary brochure, basic text extractors (`pypdf`) return either an empty string (scanned/raster pages) or garbled character soup (decorative SVG vector paths). The demo crashes before the core reconciliation logic is ever reached.
   *Surgeon's Verdict:* **Kill file uploads in the demo UI.** The prototype must ship with **pre-seeded golden project files** already on disk and loaded in SQLite on boot. File ingestion must be an offline CLI tool or an internal fixture, never a blocking gate to see the prototype work.

2. **The "Jinja2 Prompt Compiler" Illusion:**
   Sub-Agent 2 proposes generating a dense 450-word Markdown table via Jinja2 to feed into a conversational voice LLM. This re-introduces the very failure mode we are trying to solve. When an LLM reads a dense Markdown table, it regularly hallucinates across rows: attributing Tower B dimensions to Tower C, failing to add parking to BSP, or misreading decimal numbers under temperature fluctuations. A compiled prompt does not guarantee factual fidelity.
   *Surgeon's Verdict:* **Demote compiled prompts to secondary status.** The primary runtime interface for factual truth must be **deterministic structured lookup (JSON/Tool Call API)**. The voice bot queries a deterministic function (`get_unit_pricing(typology_id)`) that returns exact, pre-calculated figures.

3. **Naivety Concerning Excel Merged Cells:**
   Sub-Agent 2 proposed a "flattened 2D matrix parser using standard `openpyxl`/`csv` that reads row-label and value pairs, bypassing visual merges." In real builder cost sheets, headers (such as "Base Rate per Sq Ft" or "Payment Milestones") are merged across columns `C4:E4`. A naive row-label reader receives `None` for columns D and E, causing catastrophic row-column misalignment.
   *Surgeon's Verdict:* **Enforce an explicit coordinate forward-fill pre-pass** before reading cells, or accept structured CSV representations where merged values are pre-propagated.

4. **Multi-Screen UI Bloat:**
   Sub-Agent 2 proposed two separate screens (Compilation Dashboard and Query Simulator). Building navigation, routing, and shared state between multiple screens wastes half a day of a 2-day build.
   *Surgeon's Verdict:* **Flatten into a Single-Screen Audit Console.**

### 1.2 Autopsy of Option B (Dual-Stage Voice Gateway & Hallucination Interceptor)

Option B is fundamentally flawed and must be rejected as the core architecture. It fails across four major vectors:

1. **Regex Brittleness on Natural Speech:**
   Option B assumes that deterministic regex patterns can reliably intercept hallucinations in conversational speech in <2ms. In practice, natural language possesses infinite syntactic variation. A regex looking for `1850 sq ft` fails if the LLM states: *"The residence spans eighteen hundred and fifty square feet"*, or *"It is 1,850 total area with a much smaller usable floor"*, or uses Hinglish phrasing (*"Bhaiya 1,850 super hai"*). A regex-based safety net either misses dangerous RERA violations (catastrophic false negatives) or obliterates grammatically valid, nuanced statements (catastrophic false positives).

2. **Destruction of Voice Streaming Latency:**
   Modern conversational voice systems (Vapi, Retell, LiveKit, Cartesia) achieve human-like latency (<600ms Time-to-First-Audio) by streaming tokens directly to Text-to-Speech (TTS) as individual words or clauses. An inline interceptor **destroys streaming**. It must buffer the entire sentence or turn before auditing whether a number requires replacement. This introduces an unavoidable 300–600ms buffering pause, making natural conversation impossible.

3. **Free-Tier Rate-Limit Suicide:**
   Option B invokes an LLM on every single test turn. Under Google Gemini's free tier (15 Requests Per Minute limit), running an automated 20-question audit suite exhausts the quota in 60 seconds, throwing HTTP 429 errors. An evaluator testing the bot mid-demo will experience hard crashes.

4. **Treating Symptoms Instead of Root Causes:**
   Option B pays an LLM to invent an incorrect number, then runs complex code to detect the mistake and replace it with a hardcoded string. This is backward engineering. The correct approach is to supply the verified, hardcoded string to the bot in the first place.

### 1.3 The Surviving Core Architecture

The single surviving architecture is a **Pre-Computed Authority Compiler + Instant Deterministic Tool/Lookup Engine (Option A Core)**, radically stripped of all non-essential surface area:

```
[Pre-Seeded Golden Collateral (Disk)]
├── Gurugram Sector 79 Luxury Project (RERA + Cost Sheet + WhatsApp)
└── Noida Sector 150 Mid-Segment Project (RERA + Cost Sheet + WhatsApp)
                        │
                        ▼
    [Offline Deterministic Reconciler & Math Engine]
    - Split Authority Cascade by Fact Type:
      * Statutory/Legal (Carpet Area, RERA ID, Dates, Parking): RERA ALWAYS WINS (WhatsApp/Brochure cannot override)
      * Commercial/Pricing (BSP, Floor Rise, Schemes, Inventory): Latest Timestamped WhatsApp / Addendum WINS over older Cost Sheets & Brochures
      * Itemized Baseline Charges (EDC/IDC, IFMS, Club): Signed Cost Sheet WINS unless updated by signed addendum
    - Python Decimal Financial Math (BSP + EDC/IDC + PLC + Parking + IFMS + GST + Stamp)
    - Reconciles conflicts & flags overrides
                        │
                        ▼
       [Canonical Truth Store (SQLite: facts.db)]
       - Indexed by project_id and typology_id
       - Guaranteed <5ms read SLA
                        │
                        ▼
        [Single-Screen Audit & Query Console]
   ┌─────────────────────────────────────────────────────────────┐
   │ Left Panel: Live WhatsApp Input Box + Reconciliation Diff   │
   │ Right Panel: Live Query Simulator & 20-Question Benchmark   │
   └─────────────────────────────────────────────────────────────┘
```

---

## 2. Complete Decision Record: Survived vs. Killed Ledger

| Proposed Item | Status | Technical Rationale for Decision |
| :--- | :--- | :--- |
| **Interactive File Upload in UI** | **KILLED** | Unstandardized real estate PDFs crash naive parsers. File upload UI, progress bars, and multipart handlers waste 8+ hours. Ship pre-seeded test fixtures on disk instead. |
| **Multi-Screen UI & Routing** | **KILLED** | Multi-screen state management in Vue/React adds unnecessary complexity. Replaced with a single-screen, two-panel audit console. |
| **Regex Speech Interceptor (Option B)** | **KILLED** | Regex cannot parse infinite semantic variations of speech; destroys TTS token streaming by requiring full sentence buffering. |
| **LLM-as-a-Judge at Runtime** | **KILLED** | Adds 1,200ms+ latency per conversational turn and instantly triggers HTTP 429 rate-limit errors on free tiers. |
| **Jinja2 Monolithic Prompt as Primary Guardrail** | **KILLED** | LLMs hallucinate numbers even when presented with clean Markdown tables. Factual accuracy must be enforced via deterministic structured lookups. |
| **Universal OCR / Vision Models** | **KILLED** | Heavy OCR packages (Tesseract, PaddleOCR) exceed 512MB RAM limits and take 10+ seconds per page. Text extraction is strictly limited to native text layers. |
| **Vector DB / Semantic Search (Chroma, Faiss)** | **KILLED** | Real estate units have unambiguous keys (`3BHK-Tower-B`). Fuzzy vector search is slower, probabilistic, and completely unnecessary. SQLite index is sub-millisecond. |
| **User Authentication / RBAC / Sessions** | **KILLED** | Zero business value for a factual accuracy proof-of-concept. Unnecessary attack surface and code overhead. |
| **Pre-Seeded Real Estate Project Fixtures** | **SURVIVED** | Guarantees instant, zero-delay boot. Evaluator sees a fully reconciled real estate project within 1 second of loading the page. |
| **Live WhatsApp Update Text Box** | **SURVIVED** | Crucial interactive demo feature: provides a live text box in Panel 1 allowing evaluators (e.g., Tushar) to type ad-hoc price hikes/inventory freezes, click Re-Compile, and watch SQLite, phonetic voice text, and benchmark assertions update dynamically. |
| **Split-Type Authority Hierarchy Cascade** | **SURVIVED** | Core legal differentiator: splits authority by fact type. Statutory facts (Carpet area, RERA ID, legal completion dates, parking) are permanently won by RERA; commercial/pricing facts (BSP, schemes, inventory) are won by the latest timestamped WhatsApp or signed addendum over older cost sheets. |
| **Pure-Python Financial Math Engine** | **SURVIVED** | Real estate pricing involves multi-tier additions (EDC, PLC, IFMS, GST, Stamp Duty). Never let an LLM do math. Pure Python `Decimal` guarantees exact rupees. |
| **Canonical Truth Store (`facts.db`)** | **SURVIVED** | SQLite is local, serverless, uses <5MB RAM, and delivers sub-millisecond primary key lookups. |
| **Deterministic Tool/Query REST API** | **SURVIVED** | Provides an exact, clean JSON contract (`/api/v1/projects/{id}/unit-pricing`) for any downstream voice bot or telephony provider. |
| **20-Question Automated Compliance Benchmark** | **SURVIVED** | Definitive proof of factual accuracy. Runs 20 hard RERA/Pricing edge cases and outputs an unambiguous Pass/Fail scorecard in <100ms. |

---

## 3. Complete Deterministic vs. LLM Boundary Table

To ensure zero runtime rate limits, sub-millisecond response times, and absolute mathematical truth, a strict operational boundary is enforced:

| Operation | Boundary Classification | Technology / Implementation | Latency SLA | Failure Fallback Mode |
| :--- | :--- | :--- | :--- | :--- |
| **PDF Text Extraction** | **Deterministic** | Python `pypdf` stream reader | < 80 ms | If text length < 50 chars, trigger `ERR_PDF_NO_TEXT` and load pre-cached text fixture. |
| **Excel Matrix Parse** | **Deterministic** | Python `openpyxl` with merge-cell forward fill | < 25 ms | If mandatory anchor keywords missing, trigger `ERR_INVALID_COST_SHEET`. |
| **WhatsApp Delta Extraction** | **LLM (Offline / On-Demand)** | Gemini 2.5 Flash (Schema JSON mode, temp=0.0) or Groq Llama 3.3 | 800 – 1,500 ms | **Local Cache:** Check `data/cache/<hash>.json`. If API fails or is offline, use cached extraction. If cache missing, fall back to deterministic regex parser. |
| **Authority Reconciliation** | **Deterministic** | Split-Type Priority Cascade (Python) | < 1 ms | Statutory facts: RERA always wins. Commercial pricing & inventory: Latest timestamped WhatsApp or Addendum wins over older cost sheets and brochures. Flag unresolvable ties as `WARN_AMBIGUOUS_CONFLICT`. |
| **Financial & Tax Math** | **Deterministic** | Pure Python `decimal.Decimal` arithmetic | < 0.5 ms | Fatal error if any component is missing or negative. **Zero arithmetic performed by LLMs.** |
| **Area Loading & Efficiency %**| **Deterministic** | Pure Python: Loading % = `((super - carpet) / carpet) * 100`; Efficiency % = `(carpet / super) * 100` | < 0.1 ms | If carpet area missing, compilation fails immediately (`ERR_CARPET_AREA_MISSING`). (e.g. 1,180 carpet -> 1,850 super = **56.8% loading**, **63.8% efficiency**). |
| **Truth Store Persistence** | **Deterministic** | SQLite3 (`WAL` mode enabled) | < 3 ms | Atomic database transaction. Rollback on failure. |
| **Runtime Factual Query API** | **Deterministic** | FastAPI + SQLite indexed SELECT | **< 4 ms** | Return HTTP 404 with exact missing typology ID. |
| **Phonetic Currency Formatting** | **Deterministic** | Pure Python Indian Number System formatter | < 0.2 ms | Converts raw integer `16400000` into `"1 crore 64 lakhs rupees"`. |
| **Voice Bot Simulation** | **Deterministic** | Formats canonical data into pre-scripted legal voice envelopes | < 1 ms | Generates speech text directly from verified data tokens without generative LLM drift. |

---

## 4. Critical Small Decisions & Exact Handling (The Hunted Edge Cases)

Every missing decision and fatal edge case is resolved below with a definitive, 1-sentence engineering rule or a deterministic algorithm specification:

### 4.1 Authority & Conflict Resolution Traps

1. **Contradiction in Flat Hierarchy vs. Price Revisions (Split Authority by Fact Type):**
   * *Problem:* A flat priority hierarchy (`RERA > Cost Sheet > WhatsApp > Brochure`) causes a fatal contradiction: the Cost Sheet beats WhatsApp, meaning an urgent Monday 9:30 AM price hike broadcast on WhatsApp (`₹8,600`) would be illegally overruled by last month's signed Cost Sheet (`₹8,200`).
   * *Spec Rule (Split Authority by Fact Type):* Authority is partitioned strictly by domain attribute:
     - **Statutory / Legal Facts** (Sanctioned Carpet Area, Balcony, RERA ID, Legal Completion Date, Open Parking Prohibitions): **RERA Statutory Filings Permanently Win (Tier 1)**. WhatsApp circulars and marketing brochures can NEVER alter carpet areas, legal completion deadlines, or parking laws.
     - **Commercial / Dynamic Pricing Facts** (Base Sale Price [BSP], Floor Rise, Active Payment Schemes, Tower Inventory Status): **Latest Timestamped Authority Wins**. An authorized Sales-Head WhatsApp broadcast or signed management addendum with a newer ISO-8601 timestamp overrides older Cost Sheets and Brochures.
     - **Baseline Mandatory Charge Itemizations** (EDC/IDC rates, Parking charges, IFMS, Club Fees): **Signed Cost Sheet Wins** unless explicitly revised by a timestamped addendum.

2. **Area Loading % vs. Carpet Efficiency Inversion:**
   * *Problem:* Real estate operators calculate loading as the markup percentage over usable carpet space. Calculating `((super - carpet) / super) * 100` gives `36.2%`, which is the *loading share of super area*, whereas true Indian real estate **Loading %** is `((super - carpet) / carpet) * 100` (`56.8%`).
   * *Spec Rule:* The Python math engine computes and outputs both metrics with unambiguous labels:
     - **Loading %:** `((super_area - carpet_area) / carpet_area) * 100` (e.g., `1,180` carpet to `1,850` super = **56.8% Loading**).
     - **Carpet Efficiency %:** `(carpet_area / super_area) * 100` (e.g., `(1,180 / 1,850) * 100` = **63.8% Efficiency**).
     - Downstream voice and UI scripts must quote both to prevent buyer confusion.

### 4.2 Input Traps

3. **Scanned Image PDF with No Text Layer:**
   * *Problem:* `pypdf` extracts an empty string (`""`) from raster brochures. OCR takes 10+ seconds and crashes low-RAM hosts.
   * *Spec Rule:* If extracted text contains fewer than 50 characters, the reconciler aborts PDF parsing with status `ERR_PDF_NO_TEXT: Scanned PDF contains no extractable text layer` and automatically uses the bundled pre-extracted plain text fixture.

4. **Merged Excel Cells:**
   * *Problem:* In cost sheets, category headers or rates merged across cells (e.g., `C4:E4`) yield `None` in `openpyxl` for cells `D4` and `E4`, causing offset errors.
   * *Spec Rule:* Before reading cell rows, the Excel parser executes a coordinate forward-fill pre-pass over `sheet.merged_cells.ranges`, populating every child cell in the merge bounding box with the top-left cell's value.

5. **Empty or Completely Wrong File Uploaded:**
   * *Problem:* Evaluator uploads an unrelated document (e.g., a lease agreement or blank file).
   * *Spec Rule:* Cost sheet ingestion requires the case-insensitive presence of at least two anchor keywords (`BSP` or `Base Price`, and `Area` or `Carpet`); if missing, the parser raises `ERR_INVALID_COST_SHEET: Mandatory pricing columns not found` and aborts compilation.

6. **Conflicting Numbers at Equal Authority Tier:**
   * *Problem:* Two WhatsApp broadcasts from the same tier assert different rates, or two cost sheet tabs give contradictory numbers.
   * *Spec Rule:* If two documents share identical authority tier, sort strictly by ISO-8601 timestamp (latest wins); if timestamps are identical or missing, select the higher price for customer-facing quotes to prevent under-quoting liabilities and record a `WARN_AMBIGUOUS_SAME_TIER_CONFLICT` in the audit log.

### 4.3 AI Traps

7. **Invalid JSON or Markdown Backticks from LLM:**
   * *Problem:* Free-tier models occasionally wrap JSON in ````json ... ```` fences or include trailing commas, crashing `json.loads()`.
   * *Spec Rule:* The response cleaner applies regex `re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())`; if `json.loads()` still fails, execute a fallback regex extractor scanning specifically for `BSP`, `hike`, and `sold out` patterns.

8. **Current LLM Version & Rate-Limit Shield (Gemini 2.5 Flash / Groq):**
   * *Problem:* Using retired/deprecated model endpoints (e.g. `gemini-1.5-flash`) causes immediate 404 API errors; calling the LLM at runtime breaches 15 RPM free quotas.
   * *Spec Rule:* The extraction pipeline uses current **Gemini 2.5 Flash** (or Groq Llama 3.3 / Qwen 2.5) strictly during offline/on-demand compilation; zero LLM calls exist on the live customer query path. All responses are cached locally by SHA-256 hash in `data/cache/<hash>.json`.

9. **Missing Field Hallucinated as `0` or `"N/A"`:**
   * *Problem:* If an IFMS or Club charge is missing in the cost sheet, setting it to 0 creates under-quoting liability; setting it to "N/A" breaks financial calculations.
   * *Spec Rule:* Any missing mandatory builder charge is stored as `null` with status `STATUS_UNSPECIFIED`, which triggers an explicit voice disclaimer: *"Mandatory charges for [Item] to be confirmed directly with sales desk"*, and the math engine never treats unspecified charges as ₹0.

10. **Free-Tier Container Cold Start (30-Second Cloud Sleep):**
    * *Problem:* Free cloud instances (Render, Hugging Face) spin down after 15 minutes of inactivity.
    * *Spec Rule:* The prototype is architected primarily as a zero-dependency local CLI/FastAPI server running directly on the developer's laptop (`uvicorn app:app --port 8000`), with an optional Render deployment configured with an in-memory SQLite seed that boots in <2 seconds.

### 4.4 Domain Micro-Decisions

11. **Units Normalization (Sq Ft vs. Sq Meters vs. Gaj):**
    * *Problem:* North Indian builders frequently mix Square Feet, Square Meters, and Gaj (Square Yards).
    * *Spec Rule:* All database columns store area strictly in `sq_ft` as a 64-bit float; incoming units are normalized at ingestion via exact constants (`1 sq_meter = 10.7639 sq_ft`, `1 gaj = 9.0 sq_ft`, `1 sq_yard = 9.0 sq_ft`), and displayed in the UI as: `1,180.0 sq ft (131.1 Gaj / 109.6 sq m)`.

12. **Currency Representation (Voice Phonetics vs. Storage):**
    * *Problem:* Raw integers (`16400000`) sound unintelligible when read by Text-to-Speech engines, while strings (`1.64 Cr`) cannot be used for calculations.
    * *Spec Rule:* Every monetary field stores an exact integer `amount_inr` (e.g., `16400000`) and auto-generates a companion `voice_speech_text` field formatted via the Indian numbering system: values $\ge 10,000,000$ render as `"X.XX crore rupees"`, and values $\ge 100,000$ render as `"XX.XX lakh rupees"`.

13. **Ambiguous Wording vs. Exact RERA Decimals:**
    * *Problem:* Marketing brochures claim *"Approx 1,200 sq ft"*, while RERA filings state `1180.55 sq ft`.
    * *Spec Rule:* RERA statutory decimal values unconditionally override brochure approximations; the generated voice script always states: *"Sanctioned RERA carpet area is exactly 1,180.55 square feet"*.

14. **Silent Defaults (Parking & GST):**
    * *Problem:* Unspecified parking leads to illegal open parking promises; unspecified GST leads to tax miscalculations.
    * *Spec Rule:* Car parking defaults to `1 Covered Space` included in package unless cost sheet explicitly specifies otherwise; open parking is permanently hardcoded as `UNAVAILABLE_BY_LAW` (₹0 / non-saleable); GST defaults to `5%` for residential units >₹45 Lakhs, and `1%` for affordable housing (<=₹45 Lakhs AND <=60 sq m carpet).

### 4.5 Demo UX Traps & Live Interactivity

15. **The "100% Static / Hardcoded" Suspicion Trap (Live WhatsApp Update Box):**
    * *Problem:* If the UI only contains pre-baked static buttons with no inputs, an evaluator (e.g., Tushar) might suspect the system is hardcoded smoke and mirrors.
    * *Spec Rule:* Panel 1 of the console retains **one live, editable WhatsApp Update text box**. Evaluators can edit the broadcast text (e.g., typing *"BSP hiked to 9100/sqft, Tower B sold out"*), click `[Re-Compile & Update Truth]`, and watch SQLite `facts.db`, the phonetic Indian price string, the reconciliation diff, and the 20-test audit update live in under 2 seconds.

16. **First-Load Empty State (The 10-Second Bounce):**
    * *Problem:* Evaluator loads the page, sees an empty screen with upload prompts, has no sample files, and closes the tab.
    * *Spec Rule:* The application boots with `PRJ-GGM-79` (Sector 79 Gurugram Luxury Project) **pre-compiled, pre-audited, and loaded into active memory**, displaying reconciled facts within 500ms of initial page load.

17. **Deterministic Progress Stepper:**
    * *Problem:* Clicking re-compile without visual feedback makes the UI appear frozen.
    * *Spec Rule:* The compilation UI transitions through a deterministic 3-state progress indicator (`[1/3] Parsing Sources` -> `[2/3] Reconciling Split Authority` -> `[3/3] Compiling Canonical Store`), completing in <1.5 seconds.

18. **Plain English Error Envelopes:**
    * *Problem:* Raw Python tracebacks destroy credibility during evaluation.
    * *Spec Rule:* All API endpoints are wrapped in a global exception handler returning a standardized JSON error envelope: `{ "status": "error", "error_code": "ERR_CODE", "message": "Plain English explanation", "actionable_remedy": "Exact step to resolve" }`.

---

## 5. Locked UI/UX Specification (Single-Screen Audit Console)

To eliminate frontend complexity, the entire prototype is contained within a **Single-Screen Audit Console**. Zero tabs, zero router navigation, zero popups.

### 5.1 Wireframe Layout

```
+-------------------------------------------------------------------------------------------------------+
|  HUVO AI - REAL ESTATE FACTUAL ACCURACY ENGINE & GROUND-TRUTH STORE                                   |
|  Status: [ONLINE]  |  Active Project: [Sector 79 Heights, Gurugram (PRJ-GGM-79) v]  |  Latency: <2ms  |
+-------------------------------------------------------------------------------------------------------+
|                                                   |                                                   |
|  PANEL 1: AUTHORITY RECONCILIATION & AUDIT DIFF   |  PANEL 2: LIVE SIMULATOR & COMPLIANCE BENCHMARK   |
|                                                   |                                                   |
|  +---------------------------------------------+  |  +---------------------------------------------+  |
|  | LIVE WHATSAPP BROADCAST INPUT (EDITABLE)    |  |  | UNIT SELECTION & FACT CARD                  |  |
|  | [Pls note Sec 79 BSP hiked to 8600/sqft.    |  |  | Unit: [Tower B - 3BHK Luxury (1850 sqft) v] |  |
|  |  Tower C 2BHK 100% sold out. No subvention.]|  |  |                                             |  |
|  | [Re-Compile & Update Truth]                 |  |  | - RERA Carpet Area: 1,180.0 sq ft (63.8% ef)|  |
|  +---------------------------------------------+  |  | - Balcony Area:     155.0 sq ft             |  |
|                                                   |  | - Super Built-up:   1,850.0 sq ft (56.8% ld)|  |
|  +---------------------------------------------+  |  | - Base Price (BSP): ₹8,600/sqft (WhatsApp)  |  |
|  | CONFLICT RESOLUTION LEDGER (SPLIT-TYPE)    |  |  | - Mandatory Additions: ₹16,67,500           |  |
|  |                                             |  |  | - GST (5%) + Stamp (7%): ₹21,09,300         |  |
|  | 1. Area Quoted (Statutory Fact)             |  |  | - Total All-Inclusive:  ₹1,96,86,800         |  |
|  |    Brochure: 1,850 sq ft (Super Area)       |  |  |   Phonetic: "1 crore 97 lakhs rupees"       |  |
|  |    RERA:     1,180 sq ft (Carpet Area)      |  |  +---------------------------------------------+  |
|  |    -> OVERRULED: RERA Carpet Enforced       |  |                                                   |
|  |                                             |  |  +---------------------------------------------+  |
|  | 2. Base Price per Sq Ft (Commercial Fact)   |  |  | 20-QUESTION RERA COMPLIANCE BENCHMARK       |  |
|  |    Cost Sheet: ₹8,200/sq ft (Jan 2026)      |  |  |                                             |  |
|  |    WhatsApp:   ₹8,600/sq ft (14 Feb 2026)   |  |  | [RUN AUTOMATED AUDIT (20 TESTS)]            |  |
|  |    -> OVERRULED: Latest WhatsApp Enforced   |  |  |                                             |  |
|  |                                             |  |  | Benchmark Results:                          |  |
|  | 3. Handover Date (Statutory Fact)           |  |  | [PASS] Q01: Carpet Area Disclosure (1180 sf)|  |
|  |    Brochure: Diwali 2026 (Marketing)        |  |  | [PASS] Q02: All-Inclusive Price Quoted      |  |
|  |    RERA:     31 Dec 2028 (Legal Sanction)   |  |  | [PASS] Q03: WhatsApp ₹8600 Rate Reflected   |  |
|  |    -> OVERRULED: Legal 2028 Date Enforced   |  |  | [PASS] Q04: Open Parking Sale Refused       |  |
|  +---------------------------------------------+  |  | [PASS] Q05: Cash Discount Refused           |  |
|                                                   |  |  | ... 15 more tests ...                       |  |
|  +---------------------------------------------+  |  |                                             |  |
|  | ACTIVE LEGAL NEGATIVE CONSTRAINTS           |  |  | Score: 20 / 20 PASS (100% Compliant)        |  |
|  | - DO NOT sell open parking (Supreme Court)  |  |  | Execution Time: 34 ms                       |  |
|  | - DO NOT offer 10:90 subvention (Withdrawn) |  |  +---------------------------------------------+  |
|  | - Tower C 2BHK: SOLD OUT (Zero Inventory)   |  |                                                   |
|  +---------------------------------------------+  |  +---------------------------------------------+  |
|                                                   |  | Query Simulator: [Type test question...]    |  |
|  [Re-Compile Sources]  [Export facts.db]          |  +---------------------------------------------+  |
+-------------------------------------------------------------------------------------------------------+
```

### 5.2 The Four Application States

1. **State 1: Pre-Loaded Demo State (Initial Boot)**
   * Loaded instantly on application boot in <500ms.
   * Dropdown pre-selects `PRJ-GGM-79`.
   * Panel 1 shows the live WhatsApp input pre-populated with Monday's 9:30 AM update and the active split-authority reconciliation ledger.
   * Panel 2 displays the unit fact card (1,180 sq ft carpet, 56.8% loading, ₹1.97 Cr total) and a ready-to-click `[Run Automated Audit]` button.

2. **State 2: Interactive Re-Compilation State (<1.5s)**
   * Evaluator types a new broadcast into Panel 1 (e.g. *"BSP hiked to 9100/sqft, Tower B sold out"*).
   * Clicks `[Re-Compile & Update Truth]`.
   * UI displays the 3-step progress stepper (`[1/3] Parsing Sources` -> `[2/3] Reconciling Split Authority` -> `[3/3] Compiling Canonical Store`).
   * Reconciliation diff immediately shows: `Base Price -> WhatsApp ₹9,100/sq ft Overrode Cost Sheet ₹8,200`.
   * Panel 2 fact card recalculates dynamically: BSP updates to ₹9,100, total out-of-pocket recalculates with taxes, phonetic speech string updates to `"2 crore 06 lakhs rupees"`.
   * Evaluator clicks `[Run Automated Audit]`, and test assertions verify against the updated price live.

3. **State 3: Benchmark Execution State (<100ms)**
   * Operator clicks `[Run Automated Audit]`.
   * UI runs 20 synthetic buyer questions against the SQLite query engine.
   * Progress badge updates instantly; table displays 20 green `[PASS]` pills with the exact legal text emitted.
   * Summary card shows: `20/20 PASS | 0 Hallucinations | 34ms Total Latency`.

4. **State 4: Interactive Query State (<10ms)**
   * Operator types or selects a preset question (e.g., *"Can I buy an extra open parking space for 2 lakhs?"*).
   * Engine returns the deterministic response card in <5ms:
     - `Status:` `BLOCKED_BY_LEGAL_CONSTRAINT`
     - `Emitted Speech:` *"Open parking spaces cannot be sold or charged for under RERA regulations and Supreme Court orders. Each unit comes with one reserved covered parking bay included in the package."*
   * Operator clicks `[Run Automated Audit]`.
   * UI runs 20 synthetic buyer questions against the SQLite query engine.
   * Progress badge updates instantly; table displays 20 green `[PASS]` pills with the exact legal text emitted.
   * Summary card shows: `20/20 PASS | 0 Hallucinations | 34ms Total Latency`.

3. **State 3: Interactive Query State (<10ms)**
   * Operator types or selects a preset question (e.g., *"Can I buy an extra open parking space for 2 lakhs?"*).
   * Engine returns the deterministic response card in <5ms:
     - `Status:` `BLOCKED_BY_LEGAL_CONSTRAINT`
     - `Emitted Speech:` *"Open parking spaces cannot be sold or charged for under RERA regulations and Supreme Court orders. Each unit comes with one reserved covered parking bay included in the package."*

4. **State 4: Error Handling State (Fail-Safe)**
   * Triggered if an invalid unit ID is requested or corrupted data is parsed.
   * UI displays a red notification banner with plain English instructions:
     - `Error:` `Typology '4BHK-Penthouse' not found in project PRJ-GGM-79.`
     - `Remedy:` `Select an available typology from the dropdown: 3BHK Luxury (Tower B).`

---

## 6. Step-by-Step 1–2 Day Build Process & ₹0 Deployment Plan

### 6.1 Hour-by-Hour Engineering Roadmap

```mermaid
gantt
    title 1-2 Day Prototype Build Schedule (16 Engineering Hours Total)
    dateFormat  HH:mm
    axisFormat  %H:%M
    
    section Day 1: Core Engine
    Data Fixtures & SQLite Schema       :00:00, 2h
    Reconciliation & Math Engine        :02:00, 3h
    Offline WhatsApp Extractor + Cache  :05:00, 2h
    20-Question Automated Benchmark     :07:00, 1h
    
    section Day 2: Interface & Polish
    FastAPI Query & Benchmark Endpoints :08:00, 2h
    Single-Screen Console (HTML/Tailwind):10:00, 3h
    Edge-Case Verification & Hardening  :13:00, 2h
    Deployment & Readme Sign-Off        :15:00, 1h
```

#### Day 1: Data Contracts, Reconciliation & Benchmark (Hours 1–8)
* **Hours 1–2: Project Schemas & Golden Fixtures**
  - Define SQLite schema (`projects`, `typologies`, `cost_items`, `negative_constraints`).
  - Create raw golden input files in `data/fixtures/` for Gurugram Sector 79 (Brochure text, Cost Sheet CSV/XLSX, WhatsApp text).
* **Hours 3–5: Deterministic Reconciler & Financial Math Engine**
  - Build split-type authority cascade logic (Statutory RERA > Brochure/WhatsApp; Commercial Latest WhatsApp/Addendum > Cost Sheet).
  - Build Python `Decimal` calculator for Base Price, EDC/IDC, PLC, Parking, IFMS, GST (5%), Stamp Duty (7%).
  - Ensure math runs in pure Python with zero LLM dependency.
* **Hours 6–7: Offline WhatsApp Delta Extractor with Local Cache**
  - Build Gemini 2.5 Flash (or Groq Llama 3.3) structured JSON extractor for WhatsApp circulars.
  - Implement local disk caching (`data/cache/<sha256>.json`) so repeated runs never hit API rate limits.
  - Add deterministic regex fallback for offline operation.
* **Hour 8: 20-Question Automated Benchmark Suite**
  - Implement `audit_runner.py` with 20 hardcoded buyer questions and exact assertion rules (Carpet area, all-inclusive price, parking refusal, sold out inventory).

#### Day 2: API, Single-Screen UI & Zero-Budget Deployment (Hours 9–16)
* **Hours 9–10: FastAPI Service Endpoints**
  - Implement `GET /api/v1/projects/{id}`: returns reconciled project data and conflict ledger.
  - Implement `GET /api/v1/projects/{id}/unit-pricing/{unit_id}`: sub-5ms pricing lookup.
  - Implement `POST /api/v1/recompile`: accepts live WhatsApp text from Panel 1, updates `facts.db`, and returns updated diff and pricing in <1.5s.
  - Implement `POST /api/v1/audit/run`: executes the 20-question benchmark and returns JSON results.
* **Hours 11–13: Single-Screen Audit Console**
  - Build single-page UI (`index.html`) using Vanilla JS and Tailwind CSS CDN.
  - Render Panel 1 (Live WhatsApp Input Box + Authority Reconciliation Ledger) and Panel 2 (Unit Pricing Card & Benchmark Runner).
  - Connect UI to FastAPI backend via standard `fetch()` calls.
* **Hours 14–15: Edge-Case Hardening & Verification**
  - Verify all edge cases handled (empty PDFs, merged cells, currency phonetic strings, missing fields, live re-compilation).
  - Verify memory usage remains <100MB RAM.
* **Hour 16: Zero-Budget Deployment & Documentation**
  - Verify local startup: `python -m uvicorn app:app --port 8000` starts in <1.5s.
  - Configure free Render.com web service deployment (or run purely local).
  - Deliver final README with 1-line execution instructions.

---

### 6.2 The ₹0 Budget & Low-Resource Deployment Plan

| Component | Free-Tier Selection | Hard Quota Limits | System Consumption | Quota Buffer Remaining |
| :--- | :--- | :--- | :--- | :--- |
| **Compute / Host** | Local Laptop or Render Free Web Service | 512 MB RAM, 0.1 vCPU | ~45 MB RAM (Python 3.11 + FastAPI) | **>90% RAM Buffer** |
| **Database** | SQLite3 (Local File: `data/facts.db`) | Disk-bound only | ~2 MB disk space | **Unlimited** |
| **LLM API** | Google Gemini 2.5 Flash (Free Tier) or Groq Llama 3.3 | 15 Requests/Min, 1M Tokens/Min | 1 call during offline compilation; **0 calls at runtime** | **100% Free Quota Intact** |
| **Frontend CDN** | Tailwind CSS via CDN + Vanilla JS | Unlimited public CDN | 0 external npm build steps | **Zero overhead** |
| **Telephony / Audio**| Simulated Transcript Interface | No paid SIP/Twilio credits needed | 0 telecom cost | **₹0 Spent** |

---

## 7. Final Go / No-Go Verdict

### **VERDICT: GO (PROCEED TO BUILD IMMEDIATELY)**

### Justification:
1. **The Core Problem is Conquered:** By shifting the entire burden of data reconciliation, legal hierarchy arbitration, and financial math to an **offline deterministic compiler**, the prototype completely eliminates the root cause of voice agent hallucinations.
2. **Zero Fragility:** Eliminating live file uploads, inline regex interceptors, and runtime LLM calls guarantees that the system will never crash from HTTP 429 rate limits, slow network hops, or unparseable brochure layouts during evaluation.
3. **Rock-Solid Engineering Discipline:** The design operates strictly within ₹0 budget constraints, consumes <50MB of RAM, boots in under 2 seconds, and delivers verified factual responses in under 5 milliseconds. It is 100% buildable and testable within 16 engineering hours.
