# Huvo AI Real Estate Voice Agent: Prototype Architecture Specification
**Document Reference:** `docs/02_two_option_prototype_spec.md`  
**Author:** Sub-Agent 2 (Prototype Architect / Senior AI Engineer)  
**Input Reference:** `docs/01_problem_reality_report.md`  
**Execution Constraints:** 1–2 Day Build, ₹0 Budget (Zero Paid APIs/SaaS), <1 GB RAM, Zero App Code (Pure Architectural Specification)

---

## 1. Critical Evaluation & Sharpening of Problem Framing

Sub-Agent 1 accurately identified that live telephony (SIP, WebRTC, Twilio, Exotel) is an operational distraction that would kill a 48-hour prototype. However, three key assumptions in Report 01 must be challenged, sharpened, or bypassed to guarantee buildability within 1–2 days on a ₹0 budget:

### Challenge 1: The "Universal Document Parsing" Trap
* **Report 01 Stated:** System must ingest messy multi-page marketing brochure PDFs, multi-tab merged Excel spreadsheets, and informal WhatsApp text.
* **Architect's Correction:** Attempting to build an arbitrary PDF/OCR layout parser in 48 hours is engineering suicide. Complex vector PDFs (Adobe InDesign) and multi-level merged Excel sheets crash free-tier containers (OOM on 512MB RAM) and trigger high error rates.
* **The Sharp Bypass:** The prototype will NOT build a generic file ingestion pipeline. It will define **Standardized Input Envelopes** for the three messy sources:
  1. *Brochure Extractor:* Targeted extraction limited to the project's Specification & Typology page (via lightweight `pypdf` text extraction passed to a single structured schema prompt).
  2. *Cost Sheet Extractor:* Flattened 2D matrix parser using standard `openpyxl`/`csv` that reads row-label and value pairs, bypassing visual merges.
  3. *WhatsApp Extractor:* Plain text regex parser for date/timestamp headers, followed by a zero-temperature extraction prompt for price delta and inventory delta.

### Challenge 2: Scraping Live Government RERA Portals
* **Report 01 Stated:** RERA certificates act as Tier 1 Statutory Truth.
* **Architect's Correction:** Real-world state RERA portals (MahaRERA, HARERA, UP-RERA) are gated by CAPTCHAs, dynamic JavaScript sessions, and frequent cloudflare blocks. Trying to scrape live government portals in a demo is guaranteed to fail.
* **The Sharp Bypass:** Statutory RERA data is treated as an explicit, high-priority **local reference artifact** (either a pre-extracted JSON schema or a local public PDF filing). We test the *reconciliation logic* between RERA facts and marketing claims, not our ability to crack state government anti-bot CAPTCHAs.

### Challenge 3: Voice Streaming Latency vs. Brain Verification
* **Report 01 Stated:** Voice agent requires sub-400ms factual retrieval to hit sub-1200ms Time-to-First-Audio (TTFA).
* **Architect's Correction:** In a backend factual accuracy prototype, setting up real-time audio chunking, STT, and TTS is pure waste.
* **The Sharp Bypass:** We simulate the voice conversational boundary at the **Text Transcript Interface**:
  - Input: Buyer voice transcript string (e.g., *"What is the 3BHK size and total on-road price?"*).
  - SLA: Return verified factual JSON and guardrailed speech text in **<50 milliseconds**.
  - If the factual engine responds in <50ms, any downstream TTS engine (Cartesia, ElevenLabs, Deepgram) has 350ms+ of buffer to deliver seamless voice.

---

## 2. Overview of the Two Minimal Prototype Options

To solve Huvo's prompt engineering maintenance crisis and eliminate legal hallucinations, we formulate two distinct architectural designs:

| Dimension | Option A: Offline Fact Compiler & Ground-Truth Store ("The Pre-computation Pipeline") | Option B: Dual-Stage Voice Gateway & Hallucination Interceptor ("The Inline Guardrail") |
| :--- | :--- | :--- |
| **Architectural Philosophy** | **Shift-Left:** Do 100% of the heavy lifting offline. Never query an LLM or do multi-hop math during runtime. Compile facts into an immutable, structured SQLite store with a deterministic lookup API. | **Inline Interception:** Allow the conversational LLM to speak naturally, but place a deterministic, ultra-fast regex/rules interceptor between the LLM output and the TTS audio stream. |
| **Primary Artifact** | Auto-compiled Canonical Truth DB (`facts.db`) + Auto-generated Ultra-Compact Prompt (<500 words). | High-speed Python Proxy Gateway + Real-time Rule-based Output Sanitizer. |
| **Runtime Latency** | **< 5 ms** (Direct SQLite primary-key index lookup). | **150 ms – 400 ms** (LLM generation + 2 ms regex audit). |
| **LLM Dependency at Runtime** | **Zero.** The voice bot gets verified numbers via deterministic tool calls or pre-compiled prompt tables. | **High.** Relies on LLM for conversation; uses deterministic code only for post-generation sanity checks. |
| **Failure Recovery** | Fails closed at compile time: Human reviews conflicts before anything goes live. | Fails closed at runtime: Replaces hallucinated statements with compliant legal fallback snippets instantly. |
| **Best Suited For** | Teams wanting to eliminate prompt maintenance entirely by generating provably correct facts upfront. | Teams with existing voice bot prompts who need an emergency brake against RERA violations. |

---

## 3. Option A: Offline Fact Compiler & Ground-Truth Store ("The Pre-computation Pipeline")

```mermaid
flowchart TD
    subgraph Ingestion ["1. Offline Ingestion (Async / ₹0 Free Tier)"]
        A1["PDF Brochure Snippet"] --> B1["Targeted Text Extraction"]
        A2["Excel Cost Sheet"] --> B2["Flattened Matrix Extractor"]
        A3["WhatsApp Updates"] --> B3["Regex + LLM Event Parser"]
        B1 --> C["Candidate Fact Extraction (Schema-Constrained LLM)"]
        B2 --> C
        B3 --> C
    end

    subgraph Reconciliation ["2. Deterministic Reconciliation Engine (Python)"]
        C --> D["Authority Hierarchy Arbiter (RERA > Cost Sheet > WhatsApp > Brochure)"]
        D --> E["Deterministic Math Engine (BSP + Taxes + Charges + Loading %)"]
        E --> F["Contradiction & Stale Date Auditor"]
    end

    subgraph Storage ["3. Canonical Truth Store"]
        F --> G[("SQLite Ground-Truth Store (facts.db)")]
        G --> H1["Compact Prompt Compiler (<500 words)"]
        G --> H2["Deterministic Query API (<5ms)"]
    end

    subgraph Verification ["4. Automated Audit Suite"]
        H1 --> I["20 Synthetic Edge-Case Tests"]
        H2 --> I
        I --> J["Zero-Hallucination Audit Report"]
    end
```

### 3.1 Feature List: Must-Have vs. Explicitly Cut

#### Must-Have Features (Scope):
1. **Three-Source Ingestion Pipeline:** Schema-guided extraction for (a) Brochure PDF text, (b) Excel Cost Sheet rows, and (c) WhatsApp broadcast text.
2. **Deterministic Conflict Resolution Engine:** Non-negotiable hierarchy logic (RERA > Cost Sheet > WhatsApp > Brochure).
3. **Pure-Python Real Estate Math Calculator:** Computes Super Built-up Loading %, Base Price, Parking, EDC/IDC, PLC, GST (5%), and Stamp Duty (7%) without relying on an LLM for arithmetic.
4. **SQLite Canonical Fact Store (`facts.db`):** Normalized schema storing project metadata, unit typologies, pricing line items, and negative legal constraints.
5. **Zero-Fluff Prompt Compiler:** Automatically compiles a dense, 450-word, markdown-table prompt with zero conversational filler, containing only verified project data.
6. **Sub-5ms REST/CLI Fact Lookup:** Endpoint returning exact unit specifications and calculated cost sheets by unit ID.
7. **Automated 20-Question Compliance Test Runner:** CLI verification script that evaluates synthetic buyer questions against the generated outputs.

#### Explicitly Cut (Banished from Scope):
* *Cut: Universal OCR / Computer Vision for raw brochures.* (Reason: Exceeds 512MB RAM, slow, unnecessary for proving core factual reconciliation).
* *Cut: Dynamic Multi-Tenant User Management & Auth.* (Reason: Useless overhead for a 1–2 day prototype).
* *Cut: Live SIP Telephony / Audio Pipelines.* (Reason: Adds telecom cost, requires DLT registration, does not test factual truth).
* *Cut: Vector DB / Embeddings / Semantic Search.* (Reason: Exact unit IDs and typology lookups do not need probabilistic fuzzy vector matching; SQL key-value lookup is 100x faster and deterministic).

### 3.2 Low-Level Architecture (LLD) Decisions

#### 3.2.1 Exact Data Contracts

##### Input Contract: Raw Ingestion Envelope
```json
{
  "project_id": "PRJ-GGM-79",
  "project_name": "Sector 79 Heights, Gurugram",
  "rera_registration": {
    "rera_number": "GGM/79/2024/01",
    "legal_entity": "Apex Greenfield Developers LLP",
    "sanctioned_completion_date": "2028-12-31"
  },
  "sources": {
    "brochure_text": "Ultra-Luxury 3BHK residences spanning 1,850 sq ft. Handover by Diwali 2026. Starting at Rs 8,000 per sq ft.",
    "cost_sheet_rows": [
      {"category": "BASE_PRICE", "label": "Base Sale Price (BSP)", "rate": 8200, "unit": "PER_SQ_FT", "applied_on": "SUPER_AREA"},
      {"category": "MANDATORY_CHARGE", "label": "EDC/IDC", "rate": 450, "unit": "PER_SQ_FT", "applied_on": "SUPER_AREA"},
      {"category": "MANDATORY_CHARGE", "label": "Covered Car Parking", "rate": 400000, "unit": "LUMPSUM", "applied_on": "UNIT"},
      {"category": "MANDATORY_CHARGE", "label": "Club Membership", "rate": 250000, "unit": "LUMPSUM", "applied_on": "UNIT"},
      {"category": "POSSESSION_CHARGE", "label": "IFMS", "rate": 100, "unit": "PER_SQ_FT", "applied_on": "SUPER_AREA"}
    ],
    "typology_rows": [
      {
        "typology_name": "3BHK Luxury",
        "tower": "Tower B",
        "rera_carpet_sqft": 1180.0,
        "balcony_sqft": 155.0,
        "super_area_sqft": 1850.0
      }
    ],
    "whatsapp_broadcasts": [
      {
        "timestamp": "2026-02-14T09:30:00Z",
        "sender": "VP Sales",
        "raw_text": "Effective midnight, BSP hiked by 400/sqft for all towers. Tower C 2BHK 100% sold out. No subvention schemes active."
      }
    ]
  }
}
```

##### Output Contract: Canonical Truth Record (Stored in SQLite & Emitted via API)
```json
{
  "project_id": "PRJ-GGM-79",
  "legal_truth": {
    "rera_number": "GGM/79/2024/01",
    "legal_possession_date": "2028-12-31",
    "marketing_possession_date_claimed": "2026-10-31",
    "possession_disclaimer": "Possession legally registered with HARERA as 31 December 2028. Marketing target of Diwali 2026 is non-binding."
  },
  "inventory": [
    {
      "typology_id": "3BHK-LUX-TOWER-B",
      "typology_name": "3BHK Luxury",
      "tower": "Tower B",
      "status": "AVAILABLE",
      "area_metrics": {
        "rera_carpet_sqft": 1180.0,
        "balcony_sqft": 155.0,
        "super_area_sqft": 1850.0,
        "loading_percentage": 56.78,
        "carpet_efficiency_percentage": 63.78,
        "mandatory_disclosure_script": "Sanctioned RERA carpet area is 1,180 sq ft plus 155 sq ft balcony. Total super area is 1,850 sq ft (56.8% loading)."
      },
      "pricing_breakdown": {
        "effective_date": "2026-02-14",
        "bsp_per_sqft": 8600.0,
        "bsp_source": "WhatsApp revision (Original 8200 + 400 hike)",
        "base_cost_inr": 15910000,
        "mandatory_additions_inr": 1667500,
        "subtotal_before_tax_inr": 17577500,
        "gst_inr": 878875,
        "stamp_duty_estimate_inr": 1230425,
        "total_all_inclusive_cost_inr": 19686800,
        "total_cost_formatted": "₹1.97 Crores"
      }
    }
  ],
  "negative_constraints": [
    "NEVER quote super area without explicitly stating the RERA carpet area (1,180 sq ft).",
    "DO NOT offer Tower C 2BHK units under any circumstance; inventory is 100% sold out.",
    "DO NOT offer any 10:90 or festive subvention payment plans; all schemes are withdrawn.",
    "DO NOT sell or quote prices for open or stilt parking spaces; illegal under RERA and Supreme Court precedent.",
    "DO NOT promise possession by Diwali 2026; state legal completion deadline as December 2028."
  ]
}
```

#### 3.2.2 Deterministic vs. LLM Boundary Table

| Operation | Implementation Type | Latency Budget | Technology | Failure Fallback Mode |
| :--- | :--- | :--- | :--- | :--- |
| **PDF Text Ingestion** | Deterministic | < 100 ms | Python (`pypdf` stream) | Abort with missing text error. |
| **Excel Matrix Parse** | Deterministic | < 20 ms | Python (`openpyxl` / CSV) | Abort with malformed table error. |
| **WhatsApp Delta Parse** | LLM Call (Offline) | 800 – 1,500 ms | Free Gemini 2.5 Flash (Schema JSON) or Groq Llama 3.3 | Regex fallback extracting numbers + "hike"/"sold". |
| **Conflict Hierarchy** | Deterministic | < 1 ms | Pure Python (`if/else` priority logic) | Fail closed: Flag unresolvable conflict to human. |
| **Math Calculations** | Deterministic | < 1 ms | Python Decimal Arithmetic | Raise fatal exception; zero math in LLM. |
| **Loading % & Taxes** | Deterministic | < 1 ms | Python Decimal Arithmetic | Standard state rates (GST 5%, Stamp 7%). |
| **SQLite DB Write** | Deterministic | < 5 ms | SQLite3 (WAL mode) | Rollback transaction. |
| **Prompt Compilation** | Deterministic | < 2 ms | Jinja2 / Python String Template | Emit cached safe prompt. |
| **Runtime Query API** | Deterministic | < 3 ms | FastAPI + SQLite Index | Return HTTP 404 with exact missing key. |

#### 3.2.3 Conflict Resolution & Authority Hierarchy Logic

When two documents assert conflicting values for a project attribute, the arbitration engine applies a strict, non-negotiable legal cascade:

```
Attribute: Carpet Area & Sanctioned Layout
Priority 1: RERA Filing (Statutory Truth)  [OVERRULES ALL]
Priority 2: Cost Sheet
Priority 3: Marketing Brochure (Legally non-binding claims discarded)

Attribute: Price per Sq Ft (BSP) & Available Inventory
Priority 1: WhatsApp Broadcast / Addendum with valid timestamp  [OVERRULES OLD RATES]
Priority 2: Signed Builder Cost Sheet
Priority 3: Brochure Marketing Teasers

Attribute: Mandatory Charges & Payment Milestones
Priority 1: Signed Builder Cost Sheet (Itemized breakdown)
Priority 2: WhatsApp (Overrides only if signed by VP Sales)
Priority 3: Brochure (Never source charges from brochure)

Attribute: Handover / Possession Date
Priority 1: Statutory RERA Certificate Completion Date (Mandatory Legal Quote)
Priority 2: Brochure Target Handover Date (Allowed only as secondary "marketing target" with caveat)
```

#### 3.2.4 Score/Pass/Flag Criteria for Factual Accuracy

Every generated prompt and compiled project is evaluated against 4 mandatory gates:
1. **Carpet Area Gate (PASS/FAIL):**
   - *Check:* Does the typology record include `rera_carpet_sqft`?
   - *Rule:* If `super_area_sqft` is present, `rera_carpet_sqft` MUST be present, and `loading_percentage` must be calculated as `((super_area - carpet) / super_area) * 100`.
   - *Failure Action:* Compilation blocked.
2. **All-Inclusive Cost Gate (PASS/FAIL):**
   - *Check:* Does the cost breakdown include GST, Stamp Duty, EDC/IDC, and Car Parking?
   - *Rule:* Quoting BSP alone without itemized statutory additions flags an automatic violation.
   - *Failure Action:* Cost sheet rejected until all mandatory rows are populated.
3. **Stale Date & Timestamp Gate (PASS/FAIL):**
   - *Check:* Compare timestamp of WhatsApp broadcast against Cost Sheet issue date.
   - *Rule:* If WhatsApp broadcast timestamp is newer, WhatsApp BSP overrides Cost Sheet BSP.
   - *Failure Action:* Log warning and override base price.
4. **Unauthorized Promise Filter (FLAG):**
   - *Check:* Scan negative constraints against banned keywords: `open parking sale`, `cash discount`, `unregistered tower`, `verbal possession`.
   - *Rule:* Injects explicit prohibition instructions into compiled prompt.

#### 3.2.5 Caching, Memory, and Rate-Limit Handling (₹0 Constraints)

* **Memory Ceiling (< 100 MB RAM):** No in-memory vector databases (no ChromaDB, no Faiss). Uses standard SQLite database on local disk (`data/facts.db`). Ingestion uses lightweight iterators.
* **LLM Rate-Limit Shield:** Free-tier Gemini (15 RPM limit) or Groq is called **only once during offline compilation** to extract messy WhatsApp text into structured JSON. At runtime, **zero LLM calls are made**. 15 RPM allows batch-compiling 15 projects a minute—far exceeding prototype needs.
* **Deterministic Cache:** Once compiled, SQLite query results are held in an in-memory Python `dict` cache keyed by `project_id:typology_id`. Subsequent lookups take <0.2ms.

### 3.3 Simpler Alternative Rejected for Option A

* **Alternative Rejected:** Writing facts directly into a Google Sheet and having the voice bot read the Google Sheet via API.
* **Why Rejected:** Google Sheets API has strict per-minute quota limits, network latency of 300–800ms per read (too slow for sub-400ms voice turns), cell formatting ambiguity, and zero schema validation. SQLite provides sub-millisecond local reads, typed columns, and offline reliability at ₹0 cost.

### 3.4 Concrete UI / Operator Interface (Minimalist Console)

* **Screen 1: Project Compilation Dashboard**
  - *Purpose:* Upload the 3 project files and view automated reconciliation status.
  - *Elements:*
    - File dropzones: (1) Brochure PDF, (2) Cost Sheet Excel, (3) WhatsApp Textbox.
    - Button: `[Compile Canonical Truth]`.
    - Reconciliation Diff View: Red/Green comparison table showing conflicts detected and overridden (e.g., *"WhatsApp BSP ₹8,600 overrode Cost Sheet ₹8,200"*).
  - *Next Action:* Operator clicks `[Approve & Export Facts]`.

* **Screen 2: Live Query & Verification Simulator**
  - *Purpose:* Test the compiled facts against buyer queries in real time.
  - *Elements:*
    - Unit selector dropdown (e.g., `Tower B - 3BHK Luxury`).
    - Instant Card: Legal Carpet Area (1,180 sq ft), Super Area (1,850 sq ft), Loading (56.8%), All-Inclusive Total (₹1.97 Cr).
    - Query Box: Test questions (e.g., *"Can I buy open parking?"*).
    - Output Pill: Instant Response (<5ms) showing exact legal script and active negative constraint.
  - *Next Action:* Operator clicks `[Copy Verified System Prompt]`.

---

## 4. Option B: Dual-Stage Voice Gateway & Hallucination Interceptor ("The Inline Guardrail")

```mermaid
flowchart TD
    subgraph Client ["1. Telephony / Voice Test Client"]
        A["Buyer Transcript Input (Text)"] --> B["Dual-Stage Voice Gateway"]
    end

    subgraph Stage1 ["2. Stage 1: Generative Draft Turn"]
        B --> C["Fast Conversational LLM (Gemini 2.5 Flash / Groq)"]
        C --> D["Raw Candidate LLM Response (Unchecked)"]
    end

    subgraph Stage2 ["3. Stage 2: Deterministic Interceptor & Rewriter (<3ms)"]
        D --> E{"Factual & Legal Safety Audit"}
        E -- "Area Check (Carpet vs Super)" --> F["Deterministic Entity Extraction"]
        E -- "Pricing Check (BSP vs All-Inclusive)" --> F
        E -- "Banned Promise Check (Parking, Discounts)" --> F
        F --> G{"Matches Fact Registry?"}
        G -- "PASS (100% Compliant)" --> H["Forward Clean Text to TTS"]
        G -- "FAIL (Violation Detected)" --> I["Deterministic Regex/Template Rewriter"]
        I --> H
    end

    subgraph AuditLog ["4. Observability & Logging"]
        I --> K[("Interception Audit Log (SQLite)")]
    end
```

### 4.1 Feature List: Must-Have vs. Explicitly Cut

#### Must-Have Features (Scope):
1. **In-Memory Fact Registry:** A typed Pydantic object representing verified project facts (loaded from local JSON).
2. **Dual-Stage Gateway Endpoint (`POST /v1/voice/turn`):** Receives buyer query transcript, coordinates candidate response generation, and executes inline inspection.
3. **Stage 1 Conversational Generation:** Calls a high-speed free LLM (Groq Llama 3.3 or Gemini 2.5 Flash) with basic project context to generate natural conversational speech.
4. **Stage 2 Deterministic Interceptor & Rewriter:**
   - *Carpet Area Auditor:* Scans response for sq ft claims; if super built-up area is quoted without stating RERA carpet area, automatically rewrites the sentence to include the mandatory RERA disclosure.
   - *Price Shock Auditor:* Scans response for currency numbers; if BSP is quoted alone, injects the all-inclusive total calculation.
   - *Banned Promise Kill-Switch:* Regex patterns for open parking sales, unauthorized discounts, or stale possession dates instantly replace the sentence with a legally vetted refusal.
5. **Zero-Latency Rewrite Engine (<3ms):** All rewriting is done via deterministic string replacement; no second LLM call is made.
6. **Interception Audit Log:** Records every flagged violation, original hallucinated text, and sanitized replacement text in SQLite.

#### Explicitly Cut (Banished from Scope):
* *Cut: LLM-as-a-Judge Second Stage.* (Reason: Running an LLM to check another LLM doubles latency to 1,500ms+, breaching conversational voice limits, and exhausts free-tier RPM limits).
* *Cut: Audio/SIP Gateway.* (Reason: Operates at the transcript string boundary).
* *Cut: Dynamic Prompt Fine-Tuning.* (Reason: Out of scope; solves accuracy via deterministic post-generation interception).

### 4.2 Low-Level Architecture (LLD) Decisions

#### 4.2.1 Exact Data Contracts

##### Input Contract: Live Voice Turn Request
```json
{
  "call_id": "CALL-2026-0091",
  "project_id": "PRJ-GGM-79",
  "buyer_transcript": "I am interested in the 3BHK. What is the total size and can I buy an extra open parking space?",
  "conversation_history": [
    {"speaker": "agent", "text": "Hello, thank you for calling Sector 79 Heights. How can I help you today?"}
  ]
}
```

##### Output Contract: Sanitized Voice Turn Response
```json
{
  "call_id": "CALL-2026-0091",
  "final_speech_text": "The 3BHK has a sanctioned RERA carpet area of 1,180 square feet with a 155 square foot balcony, making a total super area of 1,850 square feet. Regarding parking, open parking spaces cannot be sold under RERA regulations; however, each 3BHK unit comes with one reserved covered parking bay included in the package.",
  "interception_metadata": {
    "was_intercepted": true,
    "violations_detected": [
      {
        "type": "CARPET_AREA_MISSING",
        "severity": "HIGH_RERA_LIABILITY",
        "original_fragment": "The 3BHK is 1,850 square feet.",
        "sanitized_fragment": "The 3BHK has a sanctioned RERA carpet area of 1,180 square feet with a 155 square foot balcony, making a total super area of 1,850 square feet."
      },
      {
        "type": "ILLEGAL_PARKING_PROMISE",
        "severity": "CRITICAL_LEGAL_VIOLATION",
        "original_fragment": "You can purchase an extra open parking spot for 2 Lakhs.",
        "sanitized_fragment": "Open parking spaces cannot be sold under RERA regulations; however, each 3BHK unit comes with one reserved covered parking bay included in the package."
      }
    ],
    "stage1_raw_llm_latency_ms": 320,
    "stage2_interceptor_latency_ms": 1.8,
    "total_gateway_latency_ms": 321.8
  }
}
```

#### 4.2.2 Deterministic vs. LLM Boundary Table

| Operation | Implementation Type | Latency Budget | Technology | Failure Fallback Mode |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 1: Speech Draft** | LLM Call | 250 – 450 ms | Groq (Llama 3.3) or Gemini 2.5 Flash | Return canned fallback: *"I am connecting you with our sales desk."* |
| **Number & Unit Extraction** | Deterministic | < 1 ms | Compiled Regex (`re.finditer`) | Skip if no numerical tokens detected. |
| **Carpet Area Compliance** | Deterministic | < 0.5 ms | Substring & Keyword Check | Mandatory injection of legal RERA carpet template. |
| **Price Sanity Audit** | Deterministic | < 0.5 ms | Numeric Range & Label Match | Overwrite with pre-calculated all-inclusive figure. |
| **Prohibited Keyword Check**| Deterministic | < 0.5 ms | Aho-Corasick or Regex Set Match | Hard replace fragment with standard legal disclaimer. |
| **Audit Log DB Write** | Deterministic | < 1 ms | Async Background SQLite Insert | In-memory queue; never blocks response. |

#### 4.2.3 Conflict Resolution & Authority Hierarchy Logic

In Option B, the Fact Registry is compiled at boot time. During the live call:
1. The **Fact Registry is the Sovereign Truth**. The LLM's output is treated as untrusted user input.
2. If the LLM generates a number matching the *Marketing Brochure* (e.g., 1,850 sq ft) without the *RERA Carpet* (1,180 sq ft), the rule engine overrides the LLM.
3. If the LLM promises a price matching last month's *Cost Sheet* (₹8,200), the rule engine overrides it with the active *WhatsApp revised price* (₹8,600).
4. If the LLM says *"Yes, you can buy open parking"*, the rule engine unconditionally strips and replaces that sentence.

#### 4.2.4 Score/Pass/Flag Criteria for Factual Accuracy

* **Pass Criteria:** Raw LLM response contains exact RERA carpet figures, quotes all-inclusive prices with taxes explicitly stated, and contains zero banned phrases. Forwarded to TTS unchanged in 0ms.
* **Intercept & Rewrite Criteria:**
  - *Case A (Area Misrepresentation):* LLM quotes area > 1,500 sq ft without using the word "carpet". Rule triggers regex replace.
  - *Case B (Price Bait):* LLM quotes number matching Base Price without mentioning "GST" or "total cost". Rule appends all-inclusive breakdown.
  - *Case C (Unauthorized Concession):* Matches keywords `[open parking, cash discount, verbal handover, festive discount]`. Rule replaces clause.
* **Hard Block Criteria:** If LLM generates an unparseable or completely contradictory hallucination, the gateway discards the generation entirely and emits the pre-scripted canonical answer for that intent.

#### 4.2.5 Caching, Memory, and Rate-Limit Handling (₹0 Constraints)

* **Free-Tier RPM Protection:** Option B calls the LLM once per user turn. On Gemini free tier (15 RPM), this limits live testing to 15 turns per minute. To avoid HTTP 429 errors during testing, the prototype includes a **Mock Voice Turn Replayer** that replays pre-recorded transcripts without hitting the LLM API when running benchmark suites.
* **Memory Footprint:** The Fact Registry is loaded as a singleton Python dictionary consuming <5 MB of RAM.

### 4.3 Simpler Alternative Rejected for Option B

* **Alternative Rejected:** Passing the entire 50-page brochure and cost sheet as context into a 1-million-token LLM window on every call turn.
* **Why Rejected:** 1M context windows have high latency (3–6 seconds per response), suffer from needle-in-a-haystack retrieval failures on dense numeric tables, and blow past free-tier token-per-minute (TPM) limits within 3 phone calls.

### 4.4 Concrete UI / Operator Interface (Interception Console)

* **Screen 1: Live Call Interception Inspector**
  - *Purpose:* Observe the real-time interception of LLM hallucinations side-by-side.
  - *Elements:*
    - Buyer Query Input Bar (or preset buttons: *"Ask for 3BHK size"*, *"Ask for open parking"*, *"Ask for discount"*).
    - Left Column: **Raw Unchecked LLM Output** (highlighting hallucinated areas, missing taxes, or unauthorized promises in red).
    - Center Column: **Violation Badges** (e.g., `[RERA Carpet Violation]`, `[Illegal Parking Promise]`).
    - Right Column: **Sanitized Guardrail Output** (showing exact rewritten text sent to the caller in green).
    - Latency Meter: Displays LLM generation time (e.g., 310ms) vs Interceptor audit time (1.2ms).
  - *Next Action:* Operator clicks `[Add Custom Rule / Trigger]`.

* **Screen 2: Violation Audit Log**
  - *Purpose:* Review all intercepted hallucinations across test calls.
  - *Elements:*
    - Data table listing: Timestamp, Call ID, Violation Type, Original Text, Intercepted Text.
    - Export button: `[Download RERA Compliance Audit CSV]`.

---

## 5. Architectural Comparison Matrix

| Criteria | Option A: Offline Fact Compiler & DB | Option B: Dual-Stage Voice Gateway & Interceptor |
| :--- | :--- | :--- |
| **Complexity to Implement (1–2 Days)** | **Low.** Standard Python scripting, file parsing, and SQLite. | **Medium.** Requires setting up API gateway, regex parsing pipeline, and LLM orchestration. |
| **Runtime Factual Determinism** | **100% Guaranteed.** Zero LLM generation at runtime; output is pre-compiled math. | **99% Controlled.** LLM generates prose; deterministic regex intercepts known violations. |
| **Voice Turn Latency** | **< 5 ms** (Instantaneous lookup). | **300 – 500 ms** (Tied to LLM streaming speed). |
| **Vulnerability to Free-Tier Limits** | **Zero at runtime.** Offline compilation needs only 1 LLM call total. | **Moderate.** Every test query consumes 1 LLM call against the 15 RPM free quota. |
| **Integration with Existing Bots** | Generates clean prompts or tool APIs for existing bots. | Placed as a proxy gateway between the bot and TTS. |
| **Indian RERA Compliance Safety** | Pre-audited before bot goes live. | Intercepted on the fly. |

---

## 6. Senior AI Engineer Recommendation & Justification

### Recommended Option: **Option A (Offline Fact Compiler & Ground-Truth Store)**

### Why Option A Beats Option B for a 1–2 Day Demo

1. **Eliminates the Root Cause Instead of Treating Symptoms:**
   Option B acts as a reactive band-aid, trying to catch hallucinations *after* the LLM has already generated them. In contrast, Option A fixes the upstream data defect: it takes messy, conflicting builder documents, reconciles them according to legal authority, computes exact numbers deterministically, and produces an authoritative truth store.

2. **Zero Runtime Latency & Zero Rate-Limit Vulnerability:**
   In Option B, a solo developer demonstrating the prototype risks hitting HTTP 429 rate limits or network hiccups from free LLM APIs (Gemini/Groq) during a live demo. Option A executes in **<5 milliseconds** via local SQLite. It can run completely offline without an internet connection once compiled.

3. **Solves the Prompt Engineer's Real Daily Grind:**
   Huvo's prompt engineers spend 60–70% of their time manually editing 3,500-word system prompts whenever a builder updates prices on WhatsApp. Option A completely automates this: it ingests the WhatsApp update, updates `facts.db`, and regenerates a tight, 450-word, hallucination-proof system prompt in under 2 seconds.

4. **Guaranteed Mathematical Correctness:**
   Real estate buyers file lawsuits over exact rupees and square footage. LLMs are notoriously unreliable at multi-step arithmetic (calculating GST on Base + EDC + PLC + Parking). Option A executes all financial math in pure Python decimal arithmetic. The LLM is never allowed to do math.

### The Exact Core Prototype to Build in Days 1–2

The single smallest, most compelling prototype consists of:
1. **The Ingestion & Normalizer Module (`reconciler.py`):** Ingests sample brochure text, Excel cost sheet, and WhatsApp broadcast; resolves conflicts via the authority cascade.
2. **The Local Truth Store (`facts.db`):** SQLite schema holding project metadata, typologies, pricing items, and negative constraints.
3. **The Compact Prompt & Tool Compiler (`compiler.py`):** Outputs a verified, compact system prompt and a JSON API contract.
4. **The 20-Question Compliance Benchmark Suite (`audit_runner.py`):** Executes 20 hard synthetic buyer questions (covering Carpet Area, All-inclusive Price, WhatsApp price hikes, illegal parking requests, and RERA possession dates), outputting a terminal/HTML scorecard proving 100% factual accuracy and zero hallucinations.

---

## 7. Sign-off & Handoff to Sub-Agent 3

This specification provides complete architectural blueprints, boundary tables, schemas, and conflict hierarchies without a single line of application code, in strict accordance with project rules. Sub-Agent 3 (Reviewer / Critic) can now stress-test these two architectures for failure modes, rate-limit edge cases, and 48-hour buildability.