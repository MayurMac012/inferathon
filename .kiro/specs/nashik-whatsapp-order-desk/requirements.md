# Requirements Document

## Introduction

This document specifies the requirements for the **Nashik Wholesale Kirana AI WhatsApp Order Desk**, an agentic order-processing system built for the Infer-a-thon Track 1 (Agentic Businesses in India).

A FMCG wholesale distributor in Nashik, Maharashtra receives 100+ orders per day from kirana retailers primarily over WhatsApp, in Hinglish (Roman-script Hindi mixed with English), Marathi, and plain English. Orders arrive as text messages, voice notes, photos of handwritten chits, and PDF purchase orders. Today a staff member retypes each message, checks stock and credit from memory, and manually relays the decision — a slow, error-prone process.

This system eliminates that manual step. It ingests each incoming message, perceives its content through the Superlinked Inference Engine (SIE), extracts a typed order, matches items to catalog SKUs with confidence scores, runs deterministic policy checks, and either confirms the order (pending owner approval) or asks the buyer a targeted clarifying question — all in the buyer's own language. Every step is recorded in a structured trace visible in a web UI.

## Glossary

| Term | Definition |
|---|---|
| **System** | The Nashik Wholesale Kirana AI WhatsApp Order Desk software and all its components |
| **SIE** | Superlinked Inference Engine — the hosted inference API used for perception and matching |
| **SIE Client** | The `app/services/sie_client.py` wrapper that routes all SIE calls with retries and mock mode |
| **SIE Model Config** | The set of SIE model IDs configured in `.env` and verified by `scripts/check_sie_models.py`; no model ID is hardcoded in application logic |
| **Buyer** | A kirana retailer, general store owner, or similar small-business customer of the distributor |
| **Owner** | The wholesale distributor business owner who approves orders and manages exceptions |
| **SKU** | A specific product variant in the distributor's catalog (e.g., Maggi Noodles 12-pack box) |
| **Alias** | A Hindi or Marathi alternate name for an SKU recorded in the catalog |
| **Confidence Score** | A numeric score (0–1) produced by the matching pipeline indicating how certain the System is that a raw item name maps to a specific SKU |
| **High-Confidence Match** | Confidence ≥ 0.85 — the System proceeds automatically |
| **Medium-Confidence Match** | Confidence 0.5–0.84 — the System asks a clarifying question |
| **Low / No Match** | Confidence < 0.5 or zero candidates — the System reports no match |
| **MOV** | Minimum Order Value — the policy minimum monetary value required for an order to be dispatched |
| **Scheme** | A volume or carton discount rule stored in the `policies` table that reduces the order total when triggered |
| **Credit Limit** | The maximum outstanding balance a Buyer is allowed to carry |
| **Overdue Balance** | Any portion of a Buyer's outstanding balance that has remained unpaid for more than 30 days |
| **PENDING_APPROVAL** | An order status meaning the order is fully drafted but held for the Owner to review and confirm |
| **Guard Check** | A safety pass run by SIE `generate(...)` before every outgoing message, using a small guardrail model whose ID comes from SIE Model Config |
| **Reasoning Trace** | A structured JSON record of every perception, extraction, retrieval, reranking, rule evaluation, scheme application, and guard decision for a single inbound message |
| **Conversation State** | The persisted multi-turn context for a Buyer stored in SQLite |
| **Mock Mode** | An operating mode in which the SIE Client returns deterministic synthetic responses, allowing tests to run offline |
| **Demo Runner** | A script or UI button that plays five pre-scripted cases covering all required input types and languages |
| **Webhook** | The HTTP endpoint `POST /webhook/whatsapp` that receives incoming WhatsApp-style messages |

---

## Requirements

### Requirement 1: Webhook and Message Ingestion

**User Story:** As a system integrator, I want a single HTTP endpoint to accept WhatsApp-style messages in any supported format so that inbound traffic from both a live WhatsApp Cloud API and the simulator UI can be processed identically.

#### Acceptance Criteria

**1.1** THE System SHALL expose a `POST /webhook/whatsapp` endpoint that accepts a JSON payload containing at minimum: `from` (phone number string), `message_id` (string), `timestamp` (ISO-8601 or Unix epoch), `type` (one of `text`, `audio`, `image`, `document`), and either a `body` string (for text) or a `media_ref` object containing base64-encoded bytes and a `format` hint (for audio, image, document).

**1.2** WHEN a `GET /webhook/whatsapp` request arrives, THE System SHALL verify that the `hub.mode` query parameter equals `"subscribe"` and that `hub.verify_token` matches the `WHATSAPP_VERIFY_TOKEN` environment variable; if both checks pass THE System SHALL respond HTTP 200 with the plain-text value of `hub.challenge`, and IF either check fails THEN THE System SHALL respond HTTP 403.

**1.3** WHEN the webhook receives a valid message, THE System SHALL process the full agent pipeline synchronously and return HTTP 200 with a JSON body containing `status`, `order_id` (nullable), `trace_id`, and `reply_text` so that the Simulator UI and pytest suite receive results without polling.

**1.4** IF the webhook payload is malformed or missing required fields, THEN THE System SHALL return HTTP 422 with a structured error body and SHALL NOT crash or leave a dangling transaction.

**1.5** THE System SHALL record every inbound message in the `messages` table with its raw payload, `message_id`, `from`, `timestamp`, `type`, and processing status.

---

### Requirement 2: Multi-Format Input Perception via SIE

**User Story:** As a buyer, I want to send my order as a text message, voice note, photo of a handwritten chit, or PDF purchase order and have the System understand it, so I do not need to type a formatted list.

#### Acceptance Criteria

**2.1** WHEN a message of type `audio` arrives, THE System SHALL call SIE `extract(SIE_TRANSCRIBE_MODEL, ...)` via the SIE Client — where `SIE_TRANSCRIBE_MODEL` is a configurable environment variable defaulting to the model ID verified by `scripts/check_sie_models.py` — and store the returned transcript in the `messages` table alongside the original audio reference.

**2.2** WHEN a message of type `image` arrives, THE System SHALL call SIE `extract(SIE_OCR_MODEL, ...)` via the SIE Client — where `SIE_OCR_MODEL` is a configurable environment variable defaulting to the OCR model ID verified by `scripts/check_sie_models.py` — and store the resulting Markdown text.

**2.3** WHEN a message of type `document` with format `pdf` arrives, THE System SHALL call SIE `extract(SIE_DOC_MODEL, ...)` using `DocumentInput` via the SIE Client — where `SIE_DOC_MODEL` is a configurable environment variable defaulting to the document-parse model ID verified by `scripts/check_sie_models.py` — and store the resulting Markdown text.

**2.4** THE System SHALL surface the transcription, OCR output, or document parse result in the Reasoning Trace for every non-text message type.

**2.5** WHERE `SIE_MODE=mock`, THE System SHALL use pre-recorded mock responses for all SIE calls so the full pipeline runs offline and no network request is made.

---

### Requirement 3: Language Detection and Reply Register

**User Story:** As a buyer who writes in Hinglish, Marathi, or English, I want the System to detect my language and reply in the same language and script so the conversation feels natural.

#### Acceptance Criteria

**3.1** THE System SHALL detect the language of each inbound message (after transcription/OCR when applicable) and classify it as one of `hinglish`, `marathi`, or `english`.

**3.2** THE System SHALL persist the detected language as the `language` field on the `conversations` table and use it for all subsequent replies in that conversation.

**3.3** WHEN generating a reply, THE System SHALL produce the response text in the Buyer's detected language and script register (Roman-script Hinglish stays Roman-script; Devanagari Marathi stays Devanagari).

**3.4** IF the detected language is `hinglish` or `marathi`, THEN THE System SHALL pass the draft reply to SIE `generate(SIE_GENERATE_MODEL, ...)` for translation or tone adjustment before the guard step, where `SIE_GENERATE_MODEL` is a configurable environment variable.

**3.5** THE System SHALL record the detected language in the Reasoning Trace.

---

### Requirement 4: Structured Order Extraction via SIE

**User Story:** As an order desk operator, I want every inbound message automatically converted to a typed JSON order so I never have to retype a buyer's message.

#### Acceptance Criteria

**4.1** THE System SHALL call SIE `extract(SIE_INTENT_MODEL, ...)` — where `SIE_INTENT_MODEL` is a configurable environment variable defaulting to the intent classification model ID verified by `scripts/check_sie_models.py` — on the perceived text to classify intent as one of: `new_order`, `reorder`, `price_inquiry`, `payment_status`, `complaint`, or `other`.

**4.2** WHEN intent is `new_order` or `reorder`, THE System SHALL call SIE `extract(SIE_EXTRACT_MODEL, ...)` with an output schema to produce a typed order JSON containing: `buyer_id`, `items` (list of `{raw_name, qty, unit, pack_size}`), `delivery_date` (nullable), `payment_mode` (nullable), and `notes` (nullable).

**4.3** THE System SHALL store the extracted order JSON in the `orders` table with status `DRAFT` and each extracted line in the `order_items` table.

**4.4** WHEN intent is `price_inquiry`, `payment_status`, `complaint`, or `other`, THE System SHALL route the message to the appropriate non-order handler and SHALL NOT create an order record.

**4.5** THE System SHALL record all extraction outputs, including raw entity spans and confidence values, in the Reasoning Trace.

---

### Requirement 5: SKU Matching with Honest Confidence

**User Story:** As a buyer, I want the System to correctly match informal product references like "Maggi 12 wala box" or "tel 15 litre dabba" to real catalog SKUs, and to ask me for clarification rather than guess when it is not sure.

#### Acceptance Criteria

**5.1** THE System SHALL call SIE `encode(SIE_EMBED_MODEL, ...)` on each extracted `raw_name` and retrieve the top-20 candidate SKUs and policy documents from the catalog by cosine similarity, where `SIE_EMBED_MODEL` is a configurable environment variable defaulting to the embedding model ID verified by `scripts/check_sie_models.py`; policy documents from the `policies` table SHALL be indexed alongside SKUs so that scheme, route, and policy questions can also be answered via SIE retrieval.

**5.2** THE System SHALL call SIE `score(SIE_RERANK_MODEL, ...)` on the top-20 candidates to produce a reranked list with per-candidate relevance scores before making any match decision, where `SIE_RERANK_MODEL` is a configurable environment variable defaulting to the reranking model ID verified by `scripts/check_sie_models.py`.

**5.3** WHEN the top reranked candidate's confidence score is ≥ 0.85, THE System SHALL auto-match the item to that SKU and record the decision as `matched`.

**5.4** WHEN the top candidate's confidence score is ≥ 0.50 and < 0.85, THE System SHALL record the decision as `ambiguous`, present the top 2–3 candidates with their names and pack sizes to the Buyer as a clarifying question, and pause the order until the Buyer replies.

**5.5** WHEN no candidate exceeds a confidence score of 0.50, THE System SHALL record the decision as `no_match`, reply to the Buyer with an explanation that the item was not found, and SHALL NOT auto-select any SKU.

**5.6** THE System SHALL record the retrieved candidates, their embedding similarity scores, their reranker scores, and the final match decision in the Reasoning Trace.

**5.7** THE System SHALL use SKU aliases (Hindi and Marathi alternate names, pack-size descriptions) stored in the `catalog` table when encoding catalog documents to improve multilingual recall.

---

### Requirement 6: Deterministic Policy and Rule Checks

**User Story:** As the Owner, I want the System to automatically enforce stock limits, credit rules, minimum order value, scheme discounts, and delivery-route policies so that no rule-violating order is confirmed without my review and all applicable discounts are applied before the total is committed.

#### Acceptance Criteria

**6.1** THE System SHALL check available stock for each matched SKU against the `stock` table before confirming any order line, partially filling when stock is less than the requested quantity and back-ordering the remainder.

**6.2** WHEN available stock for a matched SKU is zero, THE System SHALL mark that order line `OUT_OF_STOCK` and SHALL NOT promise delivery.

**6.3** THE System SHALL compute the Buyer's current outstanding balance from the `credit_ledger` table and compare it against the Buyer's `credit_limit`.

**6.4** WHEN the Buyer has an Overdue Balance (any ledger entry unpaid for > 30 days), THE System SHALL place the entire order in `PENDING_APPROVAL` status with reason `CREDIT_OVERDUE` and notify the Owner.

**6.5** WHEN the Buyer's current outstanding balance plus the new order value exceeds the Buyer's `credit_limit`, THE System SHALL place the order in `PENDING_APPROVAL` with reason `CREDIT_LIMIT_EXCEEDED`.

**6.6** WHEN the total order value is less than the MOV defined in the `policies` table for the Buyer's route, THE System SHALL reject the order and inform the Buyer of the minimum order value.

**6.7** THE System SHALL check the Buyer's delivery route against the `policies` table and SHALL NOT promise delivery on a day not served by the Buyer's route.

**6.8** WHEN an order value exceeds the approval threshold defined in the `policies` table, THE System SHALL place the order in `PENDING_APPROVAL` with reason `EXCEEDS_APPROVAL_THRESHOLD` regardless of other checks.

**6.9** THE System SHALL evaluate all active Scheme records from the `policies` table against the order and SHALL apply the highest-value qualifying discount (e.g., "buy 10+ cartons of Maggi, get 5% off") to the order total before credit and approval checks run; the applied scheme name, trigger condition, and discount amount SHALL be recorded in the Reasoning Trace.

**6.10** WHEN no Scheme applies, THE System SHALL record `scheme: none` in the Reasoning Trace and use the undiscounted order total for all subsequent checks.

**6.11** THE System SHALL implement all policy and scheme checks as deterministic Python functions in `app/rules/`, with each function returning a structured result containing the check outcome and a human-readable explanation string.

**6.12** THE System SHALL record all rule check outcomes, scheme application results, and explanation strings in the Reasoning Trace.

---

### Requirement 7: Owner Approval Workflow

**User Story:** As the Owner, I want to review and approve or reject any order that commits money or triggers a rule hold, via a dashboard tab, so nothing is confirmed without my knowledge.

#### Acceptance Criteria

**7.1** THE System SHALL persist every order that commits money (confirmation, credit exception, price quote) in `PENDING_APPROVAL` status in the `approvals` table with a unique approval token, the order snapshot, and the reason for escalation.

**7.2** THE System SHALL expose a `GET /approvals` endpoint returning all pending approval records and a `POST /approvals/{id}/approve` and `POST /approvals/{id}/reject` endpoint for Owner actions.

**7.3** WHEN the Owner approves an order, THE System SHALL transition the order status to `CONFIRMED`, persist the approval action in the `approvals` table, send a confirmation reply to the Buyer (via the WhatsApp adapter, after a guard check), and update stock accordingly.

**7.4** WHEN the Owner rejects an order, THE System SHALL transition the order status to `REJECTED`, persist the rejection action, and send a cancellation reply to the Buyer in their language.

**7.5** THE System SHALL display all pending approvals in the Owner Approval tab of the simulator UI with the full order JSON, matched SKUs, rule-check reasons, and Reasoning Trace.

**7.6** WHILE an order is in `PENDING_APPROVAL`, THE System SHALL accept follow-up messages from the Buyer and append them to the existing conversation rather than creating a new order.

---

### Requirement 8: Outgoing Message Safety via SIE Guard

**User Story:** As the Owner, I want every message the System sends to buyers to pass a content safety check so the brand is protected and no harmful or legally problematic text is sent.

#### Acceptance Criteria

**8.1** THE System SHALL pass every draft outgoing message through SIE `generate(SIE_GUARD_MODEL, ...)` — where `SIE_GUARD_MODEL` is a configurable environment variable defaulting to the guardrail model ID verified by `scripts/check_sie_models.py` — before delivery.

**8.2** WHEN the guard check returns a `SAFE` verdict, THE System SHALL send the message via the WhatsApp adapter.

**8.3** WHEN the guard check returns an `UNSAFE` verdict, THE System SHALL discard the draft reply, log the violation in the `agent_traces` table, escalate to the Owner, and send a neutral fallback message to the Buyer.

**8.4** THE System SHALL record the guard model identifier (from `SIE_GUARD_MODEL`), the guard verdict, and the guard score or reason in the Reasoning Trace for every outgoing message.

**8.5** THE System SHALL NEVER send a message to the Buyer that has not passed the guard check.

---

### Requirement 9: Multi-Turn Conversation State

**User Story:** As a buyer, I want to continue a conversation across multiple messages — answering a clarifying question, confirming a draft, or adding an item — without losing context.

#### Acceptance Criteria

**9.1** THE System SHALL create a `conversations` record for each unique Buyer `from` phone number and persist conversation state (language, current order id, turn count, escalation status) across messages.

**9.2** WHEN a Buyer replies to a clarifying question with a selection (a number, SKU name fragment, or affirmation), THE System SHALL resume the paused order, resolve the ambiguous item, and continue the pipeline from the rule-check step.

**9.3** WHEN a Buyer sends a confirmation token ("YES", "haan", "ho", "confirm", or similar affirmation in any supported language), THE System SHALL transition the order from `DRAFT` to `PENDING_APPROVAL` and notify the Owner.

**9.4** WHEN a Buyer sends a follow-up edit ("ek carton aur add kar do", "remove last item"), THE System SHALL update the existing `DRAFT` order rather than creating a new one.

**9.5** THE System SHALL persist the full message history for each conversation in the `messages` table with foreign keys to `conversations` and `orders`.

**9.6** THE System SHALL record the conversation state at each pipeline step in the `agent_traces` table for debugging and audit.

---

### Requirement 10: Structured Order Output and API

**User Story:** As a developer or operator, I want to retrieve a full structured order record over HTTP so I can verify what the agent decided and integrate with downstream systems.

#### Acceptance Criteria

**10.1** THE System SHALL expose a `GET /orders/{id}` endpoint returning a JSON response containing: `order_id`, `buyer_id`, `status`, `created_at`, `items` (list with `raw_name`, `sku_id`, `sku_name`, `qty_requested`, `qty_confirmed`, `confidence`, `match_decision`), `unmatched_items` (list with `raw_name`, `reason`), `rule_checks` (list with `check_name`, `outcome`, `explanation`), `scheme_applied` (nullable, with `scheme_name`, `discount_amount`), `approval_state`, `reply_text`, and `trace_id`.

**10.2** THE System SHALL expose a `GET /orders` endpoint with optional query parameters `buyer_id` and `status` returning a paginated list of order summaries.

**10.3** THE System SHALL store the structured order output JSON in the `orders` table as a `result_json` TEXT field, updated after every pipeline step.

**10.4** THE System SHALL expose a `GET /traces/{trace_id}` endpoint returning the full Reasoning Trace for a given message, including all SIE call inputs/outputs, scores, rule check results, scheme application, guard verdict, and final decision.

---

### Requirement 11: SQLite Database Schema

**User Story:** As a developer, I want a well-defined 11-table SQLite schema so that all state — buyers, catalog, stock, orders, conversations, traces — is reliably persisted and queryable.

#### Acceptance Criteria

**11.1** THE System SHALL maintain exactly the following tables: `buyers`, `catalog`, `stock`, `credit_ledger`, `policies`, `conversations`, `messages`, `orders`, `order_items`, `approvals`, `agent_traces`.

**11.2** THE System SHALL define foreign key constraints and indexes sufficient to look up a Buyer's open orders, credit balance, and conversation history in a single query each.

**11.3** THE System SHALL use plain `CREATE TABLE IF NOT EXISTS` DDL executed at startup, ensuring the database is created fresh when no existing file is found.

**11.4** THE System SHALL store SKU aliases as a JSON array in the `catalog` table so the encoding pipeline can index all name variants without a separate join.

**11.5** THE System SHALL store Scheme rules as structured JSON rows in the `policies` table with a `type` discriminator column (values: `mov`, `scheme`, `route`, `approval_threshold`) so the rules engine can query applicable schemes without a schema change.

---

### Requirement 12: Seed Data

**User Story:** As a demo runner, I want realistic FMCG product and retailer data pre-loaded so I can demonstrate the System without manual setup.

#### Acceptance Criteria

**12.1** THE System SHALL provide `scripts/seed.py` that populates at minimum 60 SKUs across categories (Maggi, Parle-G, Tata/Fortune/Saffola, Surf Excel, atta, dal, rice, biscuits, oil, detergents) with Hindi and Marathi aliases and pack sizes.

**12.2** THE System SHALL seed 15–20 Nashik-area buyer records with realistic credit limits, outstanding dues, payment history, and delivery route assignments.

**12.3** THE System SHALL seed policy records for each delivery route (minimum order value, approval threshold, delivery days) and at minimum 5 Scheme records (volume and carton discount rules across different SKU categories).

**12.4** THE System SHALL place at minimum 3 voice note fixtures, 3 handwritten-chit image fixtures, 2 PDF PO fixtures, and 20+ text message samples in `seed/media/` with matching metadata records.

**12.5** THE System SHALL be fully re-seedable: running `python scripts/seed.py` a second time SHALL drop and recreate all seed data without manual intervention.

---

### Requirement 13: Simulator UI

**User Story:** As a demo presenter, I want a web-based WhatsApp simulator with a live reasoning trace panel so I can demonstrate the full pipeline in a browser without a real phone.

#### Acceptance Criteria

**13.1** THE System SHALL serve a single-page simulator UI at `GET /` showing a WhatsApp-style chat bubble layout with an input box, file/audio upload button, and a send button.

**13.2** THE System SHALL display a reasoning-trace panel alongside the chat that updates immediately on message receipt (using the synchronous webhook response) for each message, showing: detected language, transcription/OCR output (if applicable), extracted entities, retrieved candidates with embedding similarity scores, reranker scores, match decisions with confidence, scheme applied (if any), rule check outcomes with explanations, guard verdict, and final reply decision.

**13.3** THE System SHALL include an Owner Approval tab in the UI listing all `PENDING_APPROVAL` orders with full order detail and Approve/Reject buttons that call the approval API endpoints.

**13.4** THE System SHALL include a Demo Runner button or trigger (or `scripts/demo.py`) that plays the five standard demo cases automatically, populating the chat and trace panel with results.

**13.5** WHEN demo case results are displayed, THE System SHALL show the final order JSON for each case in the UI alongside the chat message.

---

### Requirement 14: SIE Model Availability Check and Mock Mode

**User Story:** As a developer, I want Task 1 to be a live SIE model-availability check script that verifies exact Serverless model IDs for every pipeline step, so I know which models to configure before building the agent loop.

#### Acceptance Criteria

**14.1** THE System SHALL provide `scripts/check_sie_models.py` that calls `client.list_models()` against the live SIE Serverless API and prints a table of model IDs, availability status, and input/output types for all models used in the pipeline (transcription, OCR, document parse, entity extraction, intent classification, embedding, reranking, reply generation, guardrail).

**14.2** THE System SHALL emit a machine-readable `sie_models_verified.json` file from `scripts/check_sie_models.py` containing the confirmed model ID for each pipeline role; application code SHALL read default model IDs from this file or from environment variables, never from hardcoded string literals.

**14.3** WHEN `SIE_MODE=mock`, THE System SHALL intercept all SIE Client calls and return deterministic fixture responses defined in `tests/fixtures/sie_mocks.py`, without making any network request.

**14.4** WHEN `SIE_MODE=live`, THE System SHALL make real HTTP requests to SIE Serverless using the `SIE_API_KEY` and `SIE_BASE_URL` from the environment.

**14.5** THE SIE Client SHALL implement exponential-backoff retry (maximum 3 attempts, initial delay 1 s) for `503` and `429` responses, logging each retry attempt.

---

### Requirement 15: Test Suite

**User Story:** As a developer, I want a comprehensive pytest suite covering all 10 specified end-to-end webhook scenarios plus unit tests for the SIE Client and decision rules so I can verify correctness before every commit.

#### Acceptance Criteria

**15.1** THE System SHALL provide at minimum 10 end-to-end pytest tests exercising `POST /webhook/whatsapp` synchronously (asserting on the JSON response body), each covering one of the following scenarios: (1) clean Hinglish text order accepted and queued for owner approval; (2) Marathi voice note transcribed, matched, and confirmed in Marathi; (3) handwritten chit photo parsed into order lines; (4) PDF PO parsed and partially filled because of short stock; (5) messy reference matched to the correct SKU; (6) ambiguous item causing the agent to ask a clarifying question; (7) unknown item causing the agent to report no match; (8) order held for overdue credit; (9) guard blocking an unsafe outgoing message; (10) multi-turn state persistence and low-confidence escalation.

**15.2** THE System SHALL provide unit tests for the SIE Client covering: mock-mode interception, retry behaviour on 503/429, timeout handling, and all five SIE primitive wrappers (`transcribe`, `parse_document`, `extract`, `encode`/`score`, `generate`/`guard`).

**15.3** THE System SHALL provide unit tests for each decision-rule function in `app/rules/` covering boundary conditions (e.g., exactly at credit limit, exactly at 30 days overdue, exactly at MOV, exactly at scheme trigger quantity, one unit below scheme trigger quantity).

**15.4** WHEN `SIE_MODE=mock`, ALL 10 end-to-end tests SHALL pass without any network access.

**15.5** THE System SHALL run the full test suite with `pytest` and SHALL exit with code 0 when all tests pass.

---

### Requirement 16: Demo and Submission Deliverables

**User Story:** As a competition judge, I want a README with workflow context, architecture diagram, SIE usage table, and setup instructions, plus a runnable five-case demo, so I can evaluate the submission end-to-end in under 15 minutes.

#### Acceptance Criteria

**16.1** THE System SHALL include a `README.md` whose first four lines (after any badges) are exactly the four workflow lines: Workflow, Input, Action, Proof.

**16.2** THE System SHALL include a "What already exists" section in the README naming the closest comparable products (e.g., Wati, Interakt, Udaan, Jumbotail) and explicitly stating what this agent handles that they do not.

**16.3** THE System SHALL include a "SIE Usage" table in the README mapping each pipeline step to the SIE primitive, the environment variable used to configure it, and the default model ID verified by `scripts/check_sie_models.py`.

**16.4** THE System SHALL include an architecture diagram (Mermaid or image) in the README.

**16.5** THE System SHALL include setup instructions covering: Python environment creation, `pip install -r requirements.txt`, `.env` configuration, `scripts/check_sie_models.py` execution, seed script execution, and server start command.

**16.6** THE System SHALL include a `LICENSE` file containing the Apache 2.0 or MIT license text.

**16.7** THE System SHALL include the sentence "Superlinked has permission to republish this project as an example." in the README.

**16.8** THE System SHALL provide a five-case demo (via `scripts/demo.py` or a UI "Run Demo" button) that exercises at minimum: one messy reference matched correctly, one ambiguous case where the agent asks a clarifying question, one rule-blocked order, one voice/image/PDF input, and one Marathi-language exchange — and prints or displays the final order JSON and reply text for each case.
