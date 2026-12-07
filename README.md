# Nashik Wholesale Kirana AI — WhatsApp Order Desk

> **Four-line summary:**  
> A FMCG wholesale distributor in Nashik receives 100+ WhatsApp orders per day in Hinglish, Marathi, and English.  
> This agent ingests every message (text, voice note, image, PDF), extracts a typed order, matches SKUs with honest confidence scores, runs deterministic policy checks, and either confirms or escalates — all in the buyer's own language.  
> Every decision is recorded in a live reasoning trace visible in the simulator UI.  
> Superlinked has permission to republish this project as an example.
> **Demo Video:** [Watch the Live Demo on YouTube](https://www.youtube.com/watch?v=3sC_sFo0e8w)

---

## What already exists — and what this agent adds

| Existing tools | What they do | What this agent adds |
|---|---|---|
| **Wati / Interakt** | WhatsApp broadcast & CRM | Structured order extraction + SKU matching |
| **Udaan** | B2B e-commerce catalogue | Deterministic rule engine (credit, MOV, schemes) |
| **Jumbotail** | Distributor order management | Multilingual agent with guardrails + reasoning trace |
| **Manual staff** | Retype messages, check stock from memory | Zero-manual-step pipeline, owner dashboard |

---

## Architecture

```mermaid
flowchart TD
    UI["Simulator UI\n(Jinja2 + HTMX)"]
    WH["POST /webhook/whatsapp"]
    PIPE["Agent Pipeline\napp/agent/pipeline.py"]
    SIE["SIE Client\napp/services/sie_client.py"]
    RULES["Rules Engine\napp/rules/"]
    DB[("SQLite\napp/db/")]
    WA["WhatsApp Adapter\napp/services/whatsapp.py"]
    OA["Owner Approval UI\n/approvals"]

    UI -->|send message / upload| WH
    WH --> PIPE
    PIPE -->|extract / encode / score\nchat_completions| SIE
    PIPE -->|stock / credit / scheme\nMOV / route / threshold| RULES
    PIPE -->|read/write| DB
    PIPE -->|send reply after guard| WA
    WA -->|mock or Meta API| UI
    OA -->|approve / reject| DB
    DB -->|pending approvals| OA
```

**Pipeline steps per inbound message:**

```
POST /webhook/whatsapp
  1. Validate payload (Pydantic) → 422 if invalid
  2. Persist raw message to messages table
  3. Perceive: audio → extract(transcribe_model), image → extract(ocr_model), doc → extract(doc_model)
  4. Classify intent via extract(intent_model); if confidence < 0.60 or intent = other, re-classify via chat_completions(generate_model)
  5. Extract typed order JSON via chat_completions(generate_model)
  6. SKU matching: encode(embed_model) → cosine retrieval top-20 → score(rerank_model) → threshold
  7. Rules: stock → scheme → credit → MOV → route → threshold → escalation
  8. Compose reply via chat_completions(generate_model) for Hinglish/Marathi
  9. Guard check via chat_completions(guard_model)
 10. Persist outbound message, save reasoning trace
 11. Return {status, order_id, trace_id, reply_text} HTTP 200
```

---

## SIE Models

All model IDs are resolved at startup in precedence order:
env var → `sie_models_verified.json` → hard-coded fallback.
Run `scripts/check_sie_models.py` once against the live SIE tenant to regenerate
`sie_models_verified.json`.

| Pipeline Role | Env Var | Verified Model ID | SIE Primitive | Notes |
|---|---|---|---|---|
| Speech-to-text | `SIE_TRANSCRIBE_MODEL` | `openai/whisper-large-v3-turbo` | `extract` | |
| Image OCR | `SIE_OCR_MODEL` | `lightonai/LightOnOCR-3-4B:markdown` | `extract` | |
| Document parse | `SIE_DOC_MODEL` | `docling` | `extract` | |
| Intent classification | `SIE_INTENT_MODEL` | `fastino/GLiNER2.5-Decide` | `extract` → `chat_completions` | Falls back to `Qwen/Qwen3.5-4B` via `chat_completions` when confidence < 0.60 or intent = `other` |
| Order entity extraction | `SIE_EXTRACT_MODEL` | `urchade/gliner_multi-v2.1` *(configured)* | `chat_completions` | Structured JSON extraction always calls `Qwen/Qwen3.5-4B` via `chat_completions` |
| Dense embedding | `SIE_EMBED_MODEL` | `BAAI/bge-m3` | `encode` | |
| Reranking | `SIE_RERANK_MODEL` | `Qwen/Qwen3-Reranker-4B` | `score` | |
| Reply generation | `SIE_GENERATE_MODEL` | `Qwen/Qwen3.5-4B` | `chat_completions` | |
| Safety guardrail | `SIE_GUARD_MODEL` | `Qwen/Qwen3Guard-Gen-4B` | `chat_completions` | |

---

## Setup

### 1. Prerequisites

- Python 3.11+
- A Superlinked SIE API key (only needed for live mode; all tests run offline with `SIE_MODE=mock`)

### 2. Install

```bash
git clone https://github.com/MayurMac012/inferathon.git
cd inferathon
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
```

### 3. Configure `.env`

```env
SIE_API_KEY=sk-sie-<your-key>
SIE_BASE_URL=https://api.superlinked.com
SIE_MODE=live
WHATSAPP_MODE=mock
WHATSAPP_VERIFY_TOKEN=inferathon_mock_token_123
```

> `SIE_MODE=live` calls real SIE models (requires `SIE_API_KEY`). Set `SIE_MODE=mock` to run fully offline against local fixtures — no API key needed.

### 4. Verify SIE model availability (live mode only)

```bash
python scripts/check_sie_models.py
```

This writes `sie_models_verified.json` with the confirmed model IDs for your tenant.

### 5. Seed the database

```bash
python scripts/seed.py
```

Inserts 65 FMCG SKUs, 15 Nashik kirana buyers, credit ledger, policies, and 23 sample messages. Idempotent — safe to run multiple times.

### 6. Start the server

```bash
uvicorn app.main:app --reload
```

Open `http://localhost:8000` to see the simulator UI.

### 7. Run the demo (5 showcase cases)

```bash
python scripts/demo.py
```

Or click **▶ Run Demo** in the browser UI.

### 8. Run the test suite

```bash
pytest -v
```

All tests run with `SIE_MODE=mock` and `WHATSAPP_MODE=mock` — no network calls required.

---

## Project Layout

```
app/
  main.py              FastAPI entrypoint
  config.py            ModelConfig (env → JSON → fallback)
  api/
    webhook.py         POST /webhook/whatsapp, GET verify
    orders.py          GET /orders, GET /traces
    approvals.py       GET/POST /approvals
    ui.py              Simulator UI routes (HTMX)
    demo.py            GET /demo/run
  agent/
    pipeline.py        Full pipeline orchestrator
    perceive.py        Transcribe / OCR / doc-parse dispatch
    extract.py         Intent classification + order extraction
    indexer.py         CatalogIndex (cosine retrieval)
    match.py           SKU matching with threshold logic
    reply.py           Reply composition + guard check
  rules/               Deterministic rule functions (stock, scheme, credit, MOV, route, threshold, escalation)
  db/
    schema.py          11-table SQLite DDL + indexes
    repositories.py    Parameterised sqlite3 data-access functions
  services/
    sie_client.py      SIE wrapper (live + mock)
    whatsapp.py        MockWhatsAppAdapter / MetaWhatsAppAdapter
scripts/
  check_sie_models.py  Verify SIE model IDs against live tenant
  seed.py              Seed realistic FMCG demo data
  demo.py              5-case demo runner
web/
  index.html           Simulator UI (Jinja2 + HTMX)
  partials/            Chat, trace, approvals, order detail, demo results
tests/
  test_sie_client.py   25 SIE client unit tests
  test_db.py           Schema + repository tests
  test_api.py          API layer tests
  test_match.py        SKU matching + property tests
  test_rules.py        Rules engine boundary tests
  test_reply.py        Reply + guard tests
  test_e2e.py          10 end-to-end webhook scenarios
  test_properties.py   18 Hypothesis property tests
  test_seed.py         Seed idempotency tests
  test_ui.py           UI route tests
  test_orders_api.py   Orders/traces API tests
  fixtures/
    sie_mocks.py       Deterministic SIE mock fixtures
seed/
  media/
    manifest.json      Voice note, chit image, PDF PO metadata
```

---

## Attribution

## Attribution

**Team:** Phantom Troupe 
**Members:** Mayur Madhukar Machhi, Vaidik Patel, Shlok Jaiswal, Gauresh Patil

Superlinked has permission to republish this project as an example.

Built for **Infer-a-thon Track 1 — Agentic Businesses in India**.  
© 2026 Mayur Madhukar Machhi — MIT License.
