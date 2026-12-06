# Implementation Plan: Nashik Wholesale Kirana AI WhatsApp Order Desk

## Overview

This plan implements the full Nashik Wholesale Kirana AI WhatsApp Order Desk in twelve top-level tasks, ordered so each task's tests pass before the next task begins. Task 1 must run against the live SIE Serverless API to verify model IDs; all subsequent tasks run entirely in mock mode.

## Tasks

- [x] 1. SIE Model Check and SIE Client Foundation
  - [x] 1.1 Create `scripts/check_sie_models.py`: instantiate `SIEClient` from env vars, call `client.list_models()`, print availability table, write `sie_models_verified.json` with confirmed model ID per pipeline role
    _Requirements: 14.1, 14.2_
  - [x] 1.2 Create `app/config.py` with `ModelConfig` dataclass loading model IDs in precedence order: env var → `sie_models_verified.json` → hard-coded fallback constant
    _Requirements: 14.2_
  - [x] 1.3 Create `app/services/sie_client.py` with all nine wrapper methods (`transcribe`, `parse_image`, `parse_document`, `classify_intent`, `extract_order`, `encode`, `rerank`, `generate_reply`, `guard`), live mode via `sie_sdk.SIEClient`, and `tenacity` retry (3 attempts, 1 s initial delay, exponential backoff) on 503/429
    _Requirements: 14.4, 14.5_
  - [x] 1.4 Implement mock mode in `SIEClient`: when `SIE_MODE=mock` intercept all calls with fixtures from `tests/fixtures/sie_mocks.py` keyed by `(method_name, input_hash)`; never instantiate the SDK or open any socket
    _Requirements: 2.5, 14.3_
  - [x] 1.5 Write `tests/fixtures/sie_mocks.py` with deterministic responses covering all nine methods and all 10 E2E test scenarios
    _Requirements: 2.5, 14.3_
  - [x] 1.6 Write `tests/test_sie_client.py`: mock-mode interception for all nine methods, retry fires `n+1` times for `n < 3` failures, raises after 3 failures (Property 18), timeout propagation, each wrapper passes correct model ID from `ModelConfig`
    _Requirements: 15.2_
  - [x] 1.7 Update `README.md` with verified model IDs under a "SIE Models" table (role, env var, default model ID, SIE primitive)
    _Requirements: 14.2, 16.3_
  - [x] 1.8 Run `pytest tests/test_sie_client.py` and confirm all tests pass
    _Requirements: 15.5_

- [x] 2. Database Schema and Repository Layer
  - [x] 2.1 Create `app/db/schema.py` with all 11 `CREATE TABLE IF NOT EXISTS` DDL statements; include `state TEXT NOT NULL DEFAULT 'IDLE'` and `context_json TEXT` on `conversations`; add all FK constraints; run `PRAGMA foreign_keys = ON`
    _Requirements: 11.1, 11.2, 11.3, 11.5_
  - [x] 2.2 Add indexes: `messages(conversation_id)`, `messages(message_id)`, `orders(buyer_id, status)`, `credit_ledger(buyer_id, paid_at)`, `order_items(order_id)`, `approvals(order_id)`, `agent_traces(message_id)`
    _Requirements: 11.2_
  - [x] 2.3 Create `app/db/repositories.py` with parameterised `sqlite3` data-access functions for all 12 operations (get_or_create_conversation, save_message, save_order, save_order_items, save_trace, get_buyer, get_stock, get_credit_ledger, get_policies, save_approval, get_approval, update_approval); each accepts an explicit `conn` argument
    _Requirements: 11.1, 11.2_
  - [x] 2.4 Write `tests/test_db.py` using in-memory SQLite: verify schema creation, FK enforcement, and each repository function round-trips correctly
    _Requirements: 11.1, 11.2_
  - [x] 2.5 Run `pytest tests/test_db.py` and confirm all tests pass
    _Requirements: 15.5_

- [ ] 3. FastAPI Application Shell and API Endpoints
  - [x] 3.1 Create `app/main.py`: run DDL at startup, load `ModelConfig`, mount routers, serve `web/` as static files
    _Requirements: 1.1, 11.3_
  - [x] 3.2 Create `app/api/webhook.py`: `POST /webhook/whatsapp` accepting `WhatsAppPayload` (Pydantic, `from` aliased to `from_`), returning `WebhookResponse`; HTTP 422 on malformed payload
    _Requirements: 1.1, 1.3, 1.4_
  - [x] 3.3 Implement `GET /webhook/whatsapp` with `Query(alias="hub.mode")`, `Query(alias="hub.verify_token")`, `Query(alias="hub.challenge")`; return HTTP 200 + challenge on valid token, HTTP 403 otherwise
    _Requirements: 1.2_
  - [x] 3.4 Create `app/api/orders.py`: `GET /orders/{order_id}` (full `OrderDetail`), `GET /orders` (paginated, filters by `buyer_id`/`status`), `GET /traces/{trace_id}`
    _Requirements: 10.1, 10.2, 10.4_
  - [x] 3.5 Create `app/api/approvals.py`: `GET /approvals`, `POST /approvals/{id}/approve`, `POST /approvals/{id}/reject`
    _Requirements: 7.2_
  - [x] 3.6 Create `app/services/whatsapp.py` with `MockWhatsAppAdapter` (stores outgoing message in DB) and `MetaWhatsAppAdapter` (calls Meta Cloud API); select via `WHATSAPP_MODE` env var
    _Requirements: 7.3, 7.4_
  - [x] 3.7 Write `tests/test_api.py`: 422 on bad payload, 200+challenge for valid verify token, 403 for invalid token, 403 for wrong hub.mode
    _Requirements: 1.2, 1.4_
  - [ ] 3.8 Run `pytest tests/test_api.py` and confirm all tests pass
    _Requirements: 15.5_

- [ ] 4. Agent Pipeline — Perception and Extraction
  - [x] 4.1 Create `app/agent/perceive.py`: dispatch to `sie_client.transcribe` / `parse_image` / `parse_document` by message type; return `PerceptionResult(text, model_used, raw_output)`; store perceived text in `messages.body`
    _Requirements: 2.1, 2.2, 2.3, 2.4_
  - [x] 4.2 Create `app/agent/extract.py`: call `sie_client.classify_intent`; for order intents call `sie_client.extract_order`; persist detected language to `conversations.language`; route non-order intents to stub handler
    _Requirements: 3.1, 3.2, 3.5, 4.1, 4.2, 4.3, 4.4, 4.5_
  - [x] 4.3 Create the initial `app/agent/pipeline.py` stub: get/create `conversations` row, call `perceive`, call `extract`, persist message, return `PipelineResult` with `trace_id`
    _Requirements: 1.3, 1.5, 9.1_
  - [x] 4.4 Write `tests/test_perceive.py` and `tests/test_extract.py`: each message type routes to correct SIE method, intent enum always valid (Property 4), extraction returns schema-conforming output (Property 5), non-order intent produces no order row (Property 6)
    _Requirements: 4.1, 4.2, 4.4_
  - [ ] 4.5 Run `pytest tests/test_perceive.py tests/test_extract.py` and confirm all tests pass
    _Requirements: 15.5_

- [x] 5. Catalog Indexer and SKU Matching
  - [x] 5.1 Create `app/agent/indexer.py`: load `catalog` rows (tagged `row_type="catalog"`) and `policies` rows of type `scheme`/`route` (tagged `row_type="policy"`); build document strings; call `sie_client.encode` in a single batch; store `(N×D float32)` matrix and `(row_type, row_id)` list in module-level `CatalogIndex`
    _Requirements: 5.1, 5.7_
  - [x] 5.2 Implement `CatalogIndex.retrieve(query_text, top_k, row_type)`: `sie_client.encode` on query, pre-normalised cosine similarity, filter by `row_type` before `argsort`, return top-k entries
    _Requirements: 5.1, 5.7_
  - [x] 5.3 Create `app/agent/match.py`: per-item loop calling `retrieve(raw_name, 20, "catalog")` then `sie_client.rerank` then threshold logic; return `MatchResult(decision, sku_id, confidence, candidates_with_scores)`
    _Requirements: 5.2, 5.3, 5.4, 5.5, 5.6_
  - [x] 5.4 Integrate matching into `pipeline.py`: populate `order_items` rows; set `conversations.state = 'CLARIFYING'` and store options in `context_json` when any item is `ambiguous`
    _Requirements: 5.3, 5.4, 5.5, 9.1, 9.2_
  - [x] 5.5 Write `tests/test_match.py`: retrieval ≤ 20 results (Property 7), `row_type` filter isolates catalog from policy, reranker sorted descending (Property 8), `no_match` never commits SKU (Property 9), `ambiguous` triggers `CLARIFYING` state, `matched` at ≥ 0.85 commits correct SKU
    _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5_
  - [x] 5.6 Run `pytest tests/test_match.py` and confirm all tests pass
    _Requirements: 15.5_

- [ ] 6. Deterministic Rules Engine
  - [x] 6.1 Create `app/rules/stock.py`: `check_stock(order_items, conn)` — `qty_confirmed = min(requested, available)`, mark `OUT_OF_STOCK` when available is zero; return `StockResult` with updated items and explanation
    _Requirements: 6.1, 6.2, 6.11, 6.12_
  - [x] 6.2 Create `app/rules/scheme.py`: `apply_scheme(order_items, conn)` — query `type='scheme'` policies, evaluate `params_json` against confirmed quantities, pick highest qualifying `discount_pct` (respect `stackable`); return `SchemeResult` or no-scheme result
    _Requirements: 6.9, 6.10, 6.11, 6.12_
  - [x] 6.3 Create `app/rules/credit.py`: `check_credit(buyer_id, net_total, conn)` — sum unpaid ledger, check overdue entries (> 30 days), compare outstanding + net_total vs credit_limit; return `CreditResult`
    _Requirements: 6.3, 6.4, 6.5, 6.11, 6.12_
  - [x] 6.4 Create `app/rules/mov.py`: `check_mov(route_id, net_total, conn)` — query MOV policy, return `REJECTED` if net_total < MOV
    _Requirements: 6.6, 6.11, 6.12_
  - [x] 6.5 Create `app/rules/route.py`: `check_route(route_id, delivery_date, conn)` — validate delivery_date against allowed weekdays from route policy
    _Requirements: 6.7, 6.11, 6.12_
  - [x] 6.6 Create `app/rules/threshold.py`: `check_threshold(route_id, net_total, conn)` — return `PENDING_APPROVAL / EXCEEDS_APPROVAL_THRESHOLD` if net_total exceeds threshold policy
    _Requirements: 6.8, 6.11, 6.12_
  - [x] 6.7 Create `app/rules/escalation.py`: `should_escalate(rule_results)` — aggregate all `PENDING_APPROVAL` outcomes into one escalation decision
    _Requirements: 6.11, 6.12_
  - [x] 6.8 Integrate rules into `pipeline.py` in order: `check_stock → apply_scheme → check_credit → check_mov → check_route → check_threshold → should_escalate`; write outcomes to `orders` row and trace
    _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 6.10, 6.11, 6.12, 9.3_
  - [x] 6.9 Write `tests/test_rules.py` covering every boundary condition and Properties 10–15: partial fill qty, zero stock, balance sum exact, overdue at 30 vs 31 days, credit limit boundary, MOV boundary, scheme trigger at exact quantity and one below, threshold boundary
    _Requirements: 15.3_
  - [ ] 6.10 Run `pytest tests/test_rules.py` and confirm all tests pass
    _Requirements: 15.5_

- [ ] 7. Reply Generation, Guard, and Multi-Turn State
  - [x] 7.1 Create `app/agent/reply.py`: `compose_reply(pipeline_state, language, conn)` — build draft string; call `sie_client.generate_reply` for Hinglish/Marathi; call `sie_client.guard` before sending; on `UNSAFE` verdict substitute neutral fallback and log violation to `agent_traces`
    _Requirements: 3.3, 3.4, 8.1, 8.2, 8.3, 8.4, 8.5_
  - [x] 7.2 Implement multi-turn routing in `pipeline.py`: on `CLARIFYING` state parse buyer selection → resolve item → continue from rules; on `DRAFT` state detect confirmation tokens (`yes`, `haan`, `ho`, `confirm`) → transition to `PENDING_APPROVAL`; detect edit commands → update existing order
    _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6_
  - [x] 7.3 Implement approval handlers in `app/api/approvals.py`: approve → `CONFIRMED`, decrement stock, guard-checked buyer reply; reject → `REJECTED`, guard-checked cancellation reply
    _Requirements: 7.1, 7.3, 7.4, 7.6_
  - [x] 7.4 Write `tests/test_reply.py`: SAFE guard sends draft (Property 16 safe path), UNSAFE guard sends fallback not draft (Property 16), Hinglish reply stays Roman, Marathi triggers `generate_reply`, confirmation token transitions to `PENDING_APPROVAL`
    _Requirements: 8.2, 8.3, 8.5, 9.3_
  - [ ] 7.5 Run `pytest tests/test_reply.py` and confirm all tests pass
    _Requirements: 15.5_

- [ ] 8. Order API and Full Reasoning Trace
  - [x] 8.1 Complete `GET /orders/{order_id}` to return all `OrderDetail` fields including `scheme_applied`, `rule_checks` list, `unmatched_items`, and `trace_id`
    _Requirements: 10.1_
  - [x] 8.2 Complete `GET /orders` with `buyer_id`/`status` filters and offset pagination (default page size 20)
    _Requirements: 10.2_
  - [x] 8.3 Complete `GET /traces/{trace_id}` returning full `ReasoningTrace` JSON from `agent_traces.trace_json`
    _Requirements: 10.4_
  - [x] 8.4 Ensure `pipeline.py` writes a complete `ReasoningTrace` after each message covering: perception, language, intent, extraction, matches with scores, scheme, rule checks, guard verdict, reply text
    _Requirements: 2.4, 3.5, 4.5, 5.6, 6.12, 8.4, 9.6, 10.3_
  - [x] 8.5 Write `tests/test_orders_api.py`: `GET /orders/{id}` has all required fields (Property 17), `GET /orders` filters correctly, `GET /traces/{id}` returns non-empty trace
    _Requirements: 10.1, 10.2, 10.4_
  - [ ] 8.6 Run `pytest tests/test_orders_api.py` and confirm all tests pass
    _Requirements: 15.5_

- [x] 9. Seed Data
  - [x] 9.1 Create `scripts/seed.py` with `seed_catalog()`: insert ≥ 60 SKUs across categories (Maggi variants, Parle-G, oils, Surf Excel, atta, dal, rice, biscuits, detergents) with English names, Hindi aliases, Marathi aliases, pack sizes, unit prices
    _Requirements: 12.1_
  - [x] 9.2 Add `seed_buyers()`: insert 15–20 Nashik-area buyers with names, phones, route assignments (`nashik_city`, `nashik_road`, `igatpuri`, `sinnar`), credit limits, outstanding dues, some entries > 30 days overdue
    _Requirements: 12.2_
  - [x] 9.3 Add `seed_policies()`: one `mov` row per route, one `approval_threshold` row per route, one `route` row per route (delivery days), ≥ 5 `scheme` rows (Maggi carton discount, oil bulk discount, atta bag tier, biscuit volume discount, detergent monthly scheme)
    _Requirements: 12.3_
  - [x] 9.4 Create `seed/media/` with 3 `.ogg` voice notes, 3 `.jpg` chit images, 2 `.pdf` PO files; write `seed/media/manifest.json` with metadata for each file
    _Requirements: 12.4_
  - [x] 9.5 Add `seed_text_messages()`: insert ≥ 20 sample text message records covering Hinglish, Marathi, English, messy references, edge cases
    _Requirements: 12.4_
  - [x] 9.6 Implement idempotent re-seeding: `DELETE FROM` each table in FK-safe order before inserting; run `python scripts/seed.py` twice and assert row counts are identical
    _Requirements: 12.5_

- [ ] 10. Simulator UI
  - [x] 10.1 Create `web/index.html` (Jinja2 template): two-column layout — left: WhatsApp-style chat bubble list with text input, file/audio upload, send button; right: reasoning trace panel
    _Requirements: 13.1_
  - [x] 10.2 Wire send button via HTMX `hx-post` to `POST /webhook/whatsapp`; on response append buyer and agent bubbles to chat and swap in new trace JSON — driven by the synchronous webhook response body
    _Requirements: 1.3, 13.1, 13.2_
  - [x] 10.3 Build trace panel template rendering: detected language, transcription/OCR text, extracted entities, candidates with scores, match decisions with confidence, scheme applied, rule check outcomes with explanations, guard verdict, final reply
    _Requirements: 13.2_
  - [x] 10.4 Add Owner Approval tab: load `GET /approvals` on tab activation; render each pending approval with full order detail and Approve/Reject buttons calling approval endpoints via HTMX
    _Requirements: 7.5, 13.3_
  - [x] 10.5 Add order JSON expansion: clicking an order bubble fetches `GET /orders/{order_id}` and renders structured JSON in a collapsible panel
    _Requirements: 13.5_
  - [ ] 10.6 Manually verify UI renders correctly for one text order, one file upload, and one approval action
    _Requirements: 13.1, 13.2, 13.3_

- [ ] 11. End-to-End and Property-Based Tests
  - [x] 11.1 Write `tests/test_e2e.py` with all 10 E2E tests using `TestClient` and `SIE_MODE=mock`, asserting on synchronous JSON response and DB state: (1) Hinglish text order, (2) Marathi voice note, (3) chit image, (4) PDF PO partial fill, (5) messy reference matched, (6) ambiguous item → `CLARIFYING`, (7) unknown item → `no_match`, (8) overdue credit → `PENDING_APPROVAL`, (9) guard blocks unsafe message, (10) two-turn conversation
    _Requirements: 15.1_
  - [x] 11.2 Write `tests/test_properties.py` implementing Properties 1–18 from the design with `@settings(max_examples=15)` for E2E webhook properties and `@settings(max_examples=50)` for unit properties
    _Requirements: 15.1, 15.2, 15.3_
  - [ ] 11.3 Verify all 10 E2E tests and all 18 property tests pass with `SIE_MODE=mock` and no network access
    _Requirements: 15.4_
  - [ ] 11.4 Run `pytest` (full suite) and confirm exit code 0
    _Requirements: 15.5_

- [ ] 12. Demo Runner and Submission Deliverables
  - [x] 12.1 Create `scripts/demo.py` with five labelled cases posting to the webhook and printing reply text and order JSON: (1) Hinglish messy reference matched, (2) Marathi voice note fixture, (3) handwritten chit image, (4) ambiguous item — agent asks rather than guesses, (5) overdue-credit order held with explanation
    _Requirements: 16.8_
  - [x] 12.2 Add `GET /demo/run` endpoint in `app/api/demo.py` and a "Run Demo" button in `web/index.html` that plays the five cases into the chat and trace panel sequentially
    _Requirements: 13.4, 13.5_
  - [x] 12.3 Write final `README.md`: four workflow lines at top, "What already exists" section (Wati, Interakt, Udaan, Jumbotail — and what this agent adds), "SIE Usage" table, Mermaid architecture diagram, setup instructions including `scripts/check_sie_models.py` step, sentence "Superlinked has permission to republish this project as an example."
    _Requirements: 16.1, 16.2, 16.3, 16.4, 16.5, 16.7_
  - [x] 12.4 Add `LICENSE` file with MIT license text
    _Requirements: 16.6_
  - [ ] 12.5 Run `python scripts/demo.py` confirming all five cases complete; run `pytest` confirming exit code 0
    _Requirements: 16.8, 15.5_

## Notes

- Run `pytest` after every top-level task before beginning the next one (enforced by the `pytest` step at the end of each task group).
- Task 1 requires a live SIE Serverless API key (`SIE_API_KEY` in `.env`). All other tasks run with `SIE_MODE=mock`.
- The `sie_models_verified.json` produced by Task 1.1 must be committed to the repo before Task 4 begins so model IDs are stable across all subsequent tasks.
- Tasks 2 and 3 can be worked in parallel (wave 1). Tasks 5 and 6 can be worked in parallel (wave 3). Tasks 7 and 8 can be worked in parallel (wave 4). Tasks 9 and 10 can be worked in parallel (wave 5).
- Property-based tests in Task 11.2 require `hypothesis` to be in `requirements.txt`.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8"] },
    { "id": 1, "tasks": ["2.1", "2.2", "2.3", "2.4", "2.5", "3.1", "3.2", "3.3", "3.4", "3.5", "3.6", "3.7", "3.8"] },
    { "id": 2, "tasks": ["4.1", "4.2", "4.3", "4.4", "4.5"] },
    { "id": 3, "tasks": ["5.1", "5.2", "5.3", "5.4", "5.5", "5.6", "6.1", "6.2", "6.3", "6.4", "6.5", "6.6", "6.7", "6.8", "6.9", "6.10"] },
    { "id": 4, "tasks": ["7.1", "7.2", "7.3", "7.4", "7.5", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6"] },
    { "id": 5, "tasks": ["9.1", "9.2", "9.3", "9.4", "9.5", "9.6", "10.1", "10.2", "10.3", "10.4", "10.5", "10.6"] },
    { "id": 6, "tasks": ["11.1", "11.2", "11.3", "11.4"] },
    { "id": 7, "tasks": ["12.1", "12.2", "12.3", "12.4", "12.5"] }
  ]
}
```
