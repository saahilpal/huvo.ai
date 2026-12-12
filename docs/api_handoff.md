# Huvo OS · Fact Engine — API Specification

* **Version:** `1.0.0`
* **Base URL:** `http://localhost:8000` (Production: `https://huvoai.vercel.app`)
* **OpenAPI Docs:** `/docs`
* **Session Isolation:** Send `X-Session-ID: <id>` to isolate demo state per browser session.

```mermaid
flowchart LR
  client["Console / Voice Client (X-Session-ID)"] --> api["FastAPI REST Layer"]
  api --> store["Per-Session SQLite WAL (facts.db)"]
  api --> sim["Query Simulator (Groq Intent + Regex Fallback)"]
  api --> up["Upload Parser (.pdf / .csv / .txt)"]
```

---

## 1. Health & Discovery

| Method | Path | Purpose | Auth / Notes |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Service liveness check | Returns `{"status": "ONLINE"}` |
| `GET` | `/api/v1/projects` | List registered projects | Returns `PRJ-GGM-79`, `PRJ-NOI-150` |
| `GET` | `/api/v1/projects/{project_id}` | Full project metadata, diffs, constraints, units | `404 ERR_PROJECT_NOT_FOUND` |
| `GET` | `/api/v1/projects/{project_id}/units` | List unit typologies & pricing | `404 ERR_UNITS_NOT_FOUND` |
| `GET` | `/api/v1/samples/{filename}` | Download sample test files | `sample_brochure.pdf`, `sample_cost_sheet.csv` |

---

## 2. Unit Pricing Lookup (`< 5 ms`)

`GET /api/v1/projects/{project_id}/units/{unit_id}/pricing`

Returns itemized `Decimal` pricing, area efficiency, and phonetic TTS text.

```json
{
  "status": "success",
  "unit": {
    "unit_id": "TOW-B-3BHK-LUX",
    "tower": "Tower B",
    "name": "3BHK Luxury",
    "carpet_area_sqft": 1180.0,
    "balcony_area_sqft": 155.0,
    "super_area_sqft": 1850.0,
    "loading_percentage": 56.8,
    "carpet_efficiency_percentage": 63.8,
    "status": "AVAILABLE",
    "pricing": {
      "bsp_rate_sqft": 8600,
      "bsp_total": 15910000,
      "edc_idc_total": 832500,
      "car_parking_total": 400000,
      "open_parking_status": "UNAVAILABLE_BY_LAW",
      "open_parking_amount": 0,
      "club_total": 250000,
      "ifms_total": 185000,
      "gst_rate_pct": 5.0,
      "gst_amount": 869625,
      "stamp_duty_pct": 7.0,
      "stamp_duty_amount": 1230425,
      "total_taxes": 2100050,
      "total_all_inclusive": 19677550,
      "formatted_inr": "₹1,96,77,550",
      "phonetic_speech_text": "1 crore 96 lakh 78 thousand rupees"
    }
  }
}
```

*Note:* GST (`5%`) applies to `BSP + EDC/IDC + Covered Parking + Club` (excluding IFMS).

---

## 3. Incremental Recompilation

`POST /api/v1/projects/{project_id}/recompile`

* **Body:** `{"bulletin_text": "..."}` (alias: `whatsapp_text`, `update_text`; max `2,000` chars).
* **Behavior:** Layers deltas onto stored SQLite state. Preserves prior BSP, `SOLD_OUT` locks, and ancillary charges unless explicitly updated.
* **Responses:**
  * `200 status: "success"`: Applied valid commercial changes.
  * `200 status: "warning"`: Blocked statutory override (`Possession moved to December 2029`, `Carpet area`, `Open parking`).
  * `200 status: "needs_review"`: Ambiguous update; database unchanged.
  * `200 status: "no_change"`: No recognizable update.
  * `400 ERR_EMPTY_UPDATE` | `413 ERR_PAYLOAD_TOO_LARGE` | `422 ERR_INVALID_PRICE_RANGE`

---

## 4. Buyer Query Simulator

`POST /api/v1/projects/{project_id}/query`

* **Body:** `{"question": "...", "unit_id": "TOW-B-3BHK-LUX"}` (`question` max `500` chars).
* **Behavior:** Extracts BHK/tower from `question` (overriding `unit_id`), checks `SOLD_OUT` or missing units first, and routes unknown questions to `"I don't have that information. Our sales executive will confirm it."` without a `Verified` badge.

---

## 5. In-Memory File Upload

`POST /api/v1/projects/{project_id}/upload?filename=<name>`

* **Allowed Types:** `.pdf` (digital text layer, `>= 50` chars), `.csv` (`Category` & `Rate_INR` headers required), `.txt`. Max `2 MB`.
* **CSV Categories:** `BSP`, `EDC_IDC`, `CLUB`, `PARKING`, `IFMS`, `GST`, `STAMP_DUTY`.
* **Errors:** `400 ERR_EMPTY_FILE`, `400 ERR_INVALID_CSV_HEADERS`, `400 ERR_CORRUPT_PDF`, `413 ERR_FILE_TOO_LARGE`, `422 ERR_PDF_NO_TEXT`, `422 ERR_INVALID_PRICE_RANGE`.

---

## 6. Audit, Reset & Export

| Method | Path | Purpose | Notes |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/projects/{project_id}/reset` | Reset session DB to baseline fixtures | Per-session via `X-Session-ID` |
| `POST` | `/api/v1/audit/run` | Run 20 compliance assertions | Independently checks `cost_sheet.csv` math |
| `GET` | `/api/v1/audit/export?project_id=PRJ-GGM-79` | Download audit JSON | Same payload as `/audit/run` |
| `GET` | `/api/v1/db/export` | Export all 4 SQLite tables | Requires `X-Admin-Token` / `Bearer` if `ADMIN_TOKEN` is set (`403 ERR_FORBIDDEN`) |
