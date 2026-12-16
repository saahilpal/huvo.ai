# Huvo WhatsApp Simulator

Standalone signed-webhook simulator for the Huvo Fact Engine. It renders a responsive WhatsApp-style 2-chat Inbox (`Sector 79 Heights, Gurugram` and `Green Meadows, Noida`) with per-property `localStorage` chat history, builds Meta Cloud API `text` and `interactive` payloads, signs raw request bytes server-side with HMAC-SHA256, and forwards requests to `HUVO_ENGINE_URL/api/v1/webhooks/whatsapp`.

## Why It Exists

Meta Business Verification blocked live outbound WhatsApp delivery during development. This separate app lets reviewers exercise the real signed-webhook pipeline, interactive lists, reply buttons, and PIN confirmation flow without Meta vendor approval.

## Architecture

```mermaid
flowchart LR
  UI["Browser Chat UI (static/)"] -->|"POST /api/send"| SIM["simulator/app.py"]
  SIM -->|"HMAC-SHA256 + X-Session-ID + X-Huvo-Snapshot"| ENG["Huvo Engine (/api/v1/webhooks/whatsapp)"]
  ENG -->|"outbound_messages + X-Huvo-Snapshot"| SIM
  SIM -->|"HttpOnly huvo_sim_state + JSON"| UI
```

Zero pricing math, RERA guards, or PIN state live in `simulator/`. All domain logic runs in the Engine.

## Run Locally

```bash
cp simulator/.env.example simulator/.env
SIMULATOR_MODE=true HUVO_ENGINE_URL=http://127.0.0.1:8000 HUVO_WEBHOOK_SECRETS=replace-with-random-local-secret .venv/bin/uvicorn simulator.app:app --host 127.0.0.1 --port 8001
```

## Test

```bash
./simulator/scripts/verify.sh
```

`simulator/scripts/verify.sh` runs `ruff check simulator/`, `mypy simulator/app.py`, and `pytest simulator/tests/ -v`.

## Deploy to Vercel

```bash
cd simulator && vercel --prod
```

Configure `SIMULATOR_MODE=true`, `HUVO_ENGINE_URL`, and `HUVO_WEBHOOK_SECRETS` (matching the Engine) in Vercel project settings.

## Honest Limitations

- Simulates the Meta Cloud API transport only; it does not send messages to real WhatsApp handsets.
- Rate limiting (`30` requests per `60s` per IP) uses per-instance in-memory buckets.
- Session continuity across serverless cold starts depends on the `huvo_sim_state` `HttpOnly` cookie (`1800s` TTL).
