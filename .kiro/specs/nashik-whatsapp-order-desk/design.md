# Design Document

## Overview

The Nashik Wholesale Kirana AI WhatsApp Order Desk is a FastAPI application that turns unstructured WhatsApp messages (text, voice, images, PDFs) into structured, policy-checked orders ready for owner approval. All perception and matching work passes through a single SIE Client wrapper; all business rules live in deterministic Python functions. The system is designed so a live WhatsApp Cloud API webhook can replace the mock adapter with a one-line config change.

### Key Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Pipeline execution model | Synchronous on `POST /webhook/whatsapp` | Simplifies the simulator UI and pytest suite — no polling or SSE needed for an MVP |
| SIE model IDs | Env-var configurable, defaulting from `sie_models_verified.json` | Task 1 produces verified IDs at setup time; no string literals baked into code |
| SKU retrieval index | In-process cosine similarity over numpy arrays (catalog cached in memory at startup) | Avoids running a separate vector DB for the demo; swap path to pgvector/Chroma is obvious |
| Policy rules | Pure Python functions returning `{outcome, explanation}` | Deterministic, testable in isolation, auditable — no LLM involved in rule decisions |
| Database | SQLite with sqlite3 + plain DDL | Zero-dependency persistence sufficient for 100 req/day demo scale |
| Frontend | Jinja2 + HTMX | Single-page feel with zero JS build toolchain; trace panel updates via HTMX swap after each webhook call |
| Guard model | `SIE_GUARD_MODEL` env var, default verified at startup | Safety-critical path; model ID must be explicit and auditable |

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

    UI -->|"send message / upload"| WH
    WH --> PIPE
    PIPE -->|"transcribe / OCR / extract\nencode / score / generate"| SIE
    PIPE -->|"stock / credit / scheme\nMOV / route / threshold"| RULES
    PIPE -->|"read/write"| DB
    PIPE -->|"send reply after guard"| WA
    WA -->|"mock or Meta API"| UI
    OA -->|"approve / reject"| DB
    DB -->|"pending approvals"| OA
```

### Request Lifecycle

```
POST /webhook/whatsapp
  │
  ├─ 1. Validate payload (Pydantic) → 422 if invalid
  ├─ 2. Persist raw message to messages table
  ├─ 3. Perceive: transcribe / OCR / doc-parse (SIE extract)
  ├─ 4. Detect language (SIE extract — intent model or heuristic)
  ├─ 5. Classify intent (SIE extract — intent model)
  │       ├─ non-order intent → route to handler → guard → reply
  │       └─ new_order / reorder ↓
  ├─ 6. Extract typed order JSON (SIE extract — extract model)
  ├─ 7. Per-item SKU matching loop:
  │       ├─ encode raw_name (SIE encode — embed model)
  │       ├─ ANN retrieval → top-20 candidates
  │       ├─ rerank (SIE score — rerank model)
  │       └─ decide: matched / ambiguous / no_match
  ├─ 8. Stock check (rules/stock.py) — partial fill, OUT_OF_STOCK
  ├─ 9. Scheme evaluation (rules/scheme.py) — applied to confirmed quantities
  ├─ 10. Policy checks: credit → MOV → route → threshold (rules/)
  ├─ 11. Compose draft reply (SIE generate — generate model, Hinglish/Marathi)
  ├─ 12. Guard check (SIE generate — guard model)
  │       ├─ SAFE → send via WhatsApp adapter
  │       └─ UNSAFE → fallback message
  ├─ 13. Persist order, order_items, trace to DB
  └─ 14. Return {status, order_id, trace_id, reply_text} HTTP 200
```

---

## Components and Interfaces

### `app/main.py`
FastAPI application factory. Runs DDL at startup (`app/db/schema.py`), loads SIE model config from `sie_models_verified.json` (overridable by env vars), and mounts routers.

### `app/api/webhook.py`
```python
@router.post("/webhook/whatsapp")
async def inbound(payload: WhatsAppPayload) -> WebhookResponse:
    ...

@router.get("/webhook/whatsapp")
async def verify(
    hub_mode: str      = Query(alias="hub.mode"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
) -> PlainTextResponse:
    # FastAPI Query(alias=...) is required because dotted parameter names
    # are not valid Python identifiers; without it FastAPI would 422 the
    # real WhatsApp Cloud API verification request.
    ...
```
`WebhookResponse` shape: `{status: str, order_id: str | None, trace_id: str, reply_text: str}`.

### `app/api/orders.py`
```python
@router.get("/orders/{order_id}") -> OrderDetail
@router.get("/orders")           -> Page[OrderSummary]
@router.get("/traces/{trace_id}") -> ReasoningTrace
```

### `app/api/approvals.py`
```python
@router.get("/approvals")                     -> list[ApprovalRecord]
@router.post("/approvals/{approval_id}/approve") -> ApprovalResult
@router.post("/approvals/{approval_id}/reject")  -> ApprovalResult
```

### `app/agent/pipeline.py`
Orchestrates the full request lifecycle described above. Returns a `PipelineResult` dataclass containing the order state, reasoning trace, and reply text. Synchronous — no background tasks.

### `app/agent/perceive.py`
Dispatches to the correct SIE call based on message type:
- `audio` → `sie_client.transcribe(audio_bytes, fmt)`
- `image` → `sie_client.parse_image(image_bytes, fmt)`
- `document` → `sie_client.parse_document(doc_bytes, fmt)`
- `text` → pass-through

### `app/agent/extract.py`
Calls `sie_client.classify_intent(text)` then `sie_client.extract_order(text)` for order-type intents.

### `app/agent/match.py`
Maintains an in-memory catalog index (numpy arrays of encoded SKU documents, built at startup by `app/agent/indexer.py`). Per-item flow: encode query → cosine retrieval top-20 → rerank → threshold decision.

### `app/agent/indexer.py`
Called once at startup. Loads all `catalog` rows and `policies` rows, encodes them with `SIE_EMBED_MODEL`, and stores the embedding matrix in memory alongside the row IDs.

### `app/agent/reply.py`
Builds the draft reply string given pipeline state and language. Calls `sie_client.generate_reply(draft, language)` for Hinglish/Marathi tone adjustment, then `sie_client.guard(draft)` for safety.

### `app/services/sie_client.py`

The single gateway for all SIE calls. Wraps `sie_sdk.SIEClient` (live) or returns fixture responses (mock).

```python
class SIEClient:
    # Perception
    def transcribe(self, audio: bytes, fmt: str) -> str
    def parse_image(self, image: bytes, fmt: str) -> str
    def parse_document(self, doc: bytes, fmt: str) -> str

    # Extraction
    def classify_intent(self, text: str) -> IntentResult
    def extract_order(self, text: str) -> OrderExtraction

    # Retrieval
    def encode(self, texts: list[str]) -> list[np.ndarray]

    # Reranking
    def rerank(self, query: str, candidates: list[Candidate]) -> list[RankedCandidate]

    # Generation
    def generate_reply(self, draft: str, language: str) -> str
    def guard(self, text: str) -> GuardResult   # {verdict: "SAFE"|"UNSAFE", reason: str}
```

In mock mode (`SIE_MODE=mock`) every method returns a fixture from `tests/fixtures/sie_mocks.py` keyed by method name and input hash. The underlying `SIEClient` from the SDK is never instantiated.

Retry logic: `tenacity.retry` with `wait_exponential(multiplier=1, min=1, max=8)`, `stop_after_attempt(3)`, retrying on HTTP 503 and 429.

### `app/services/whatsapp.py`
```python
class MockWhatsAppAdapter:
    def send(self, to: str, text: str) -> None  # stores in DB, echoes to UI

class MetaWhatsAppAdapter:
    def send(self, to: str, text: str) -> None  # calls Meta Cloud API
```
Selected by `WHATSAPP_MODE=mock|live`.

### `app/rules/`

Each module exposes one public function returning `RuleResult(outcome: str, explanation: str, data: dict)`.

| Module | Function | Checks |
|---|---|---|
| `stock.py` | `check_stock(order_items, session)` | qty vs stock table; partial fill; OUT_OF_STOCK |
| `scheme.py` | `apply_scheme(order_items, session)` | evaluates active type=scheme policies against confirmed quantities; returns best discount |
| `credit.py` | `check_credit(buyer_id, order_total, session)` | outstanding balance; overdue (> 30 days); credit limit |
| `mov.py` | `check_mov(route_id, discounted_total, session)` | discounted total vs MOV for buyer's route |
| `route.py` | `check_route(route_id, delivery_date, session)` | delivery date vs allowed days |
| `threshold.py` | `check_threshold(route_id, discounted_total, session)` | total vs approval threshold |
| `escalation.py` | `should_escalate(rule_results)` | aggregates all PENDING_APPROVAL triggers |

Execution order: `stock → scheme → credit → mov → route → threshold → escalation`.

Stock runs first so that `apply_scheme`, `check_credit`, `check_mov`, and `check_threshold` all operate on confirmed (partially-filled) quantities and the correctly discounted net total, not the originally requested quantities.

### `app/db/`

#### `schema.py` — DDL (CREATE TABLE IF NOT EXISTS)

```sql
buyers          (id, name, phone, route_id, credit_limit, created_at)
catalog         (id, name, category, unit, pack_size, price_per_unit, aliases_json, active)
stock           (sku_id PK FK catalog, qty_available, qty_reserved, updated_at)
credit_ledger   (id, buyer_id FK, amount, due_date, paid_at, invoice_ref)
policies        (id, route_id, type, name, params_json, active)
conversations   (id, buyer_phone, language, current_order_id, state DEFAULT 'IDLE',
                 context_json, turn_count, escalated, updated_at)
messages        (id, conversation_id FK, message_id, direction, type, body, media_ref, raw_payload, created_at)
orders          (id, buyer_id FK, conversation_id FK, status, gross_total, discount_amount,
                 net_total, scheme_name, result_json, created_at, updated_at)
order_items     (id, order_id FK, raw_name, sku_id FK nullable, qty_requested, qty_confirmed,
                 unit, pack_size, confidence, match_decision, status)
approvals       (id, order_id FK, token, reason, snapshot_json, decided_by, decided_at, created_at)
agent_traces    (id, message_id FK, order_id FK nullable, trace_json, created_at)
```

#### `repositories.py`
Thin data-access functions using `sqlite3` with parameterised queries. No ORM. Each function takes a `connection` argument for testability.

---

## Data Models

```python
class WhatsAppPayload(BaseModel):
    from_: str = Field(alias="from")
    message_id: str
    timestamp: int | str
    type: Literal["text", "audio", "image", "document"]
    body: str | None = None
    media_ref: MediaRef | None = None

class MediaRef(BaseModel):
    data: str          # base64
    format: str        # "ogg", "jpeg", "pdf", etc.

class WebhookResponse(BaseModel):
    status: str
    order_id: str | None
    trace_id: str
    reply_text: str

class OrderDetail(BaseModel):
    order_id: str
    buyer_id: str
    status: str
    created_at: str
    items: list[OrderItemDetail]
    unmatched_items: list[UnmatchedItem]
    rule_checks: list[RuleCheckResult]
    scheme_applied: SchemeApplied | None
    approval_state: str | None
    reply_text: str
    trace_id: str

class ReasoningTrace(BaseModel):
    trace_id: str
    message_id: str
    perception: PerceptionStep | None
    language: str
    intent: str
    extraction: ExtractionStep | None
    matches: list[MatchStep]
    scheme: SchemeStep
    rule_checks: list[RuleCheckResult]
    guard: GuardStep
    reply_text: str
```

---

## SIE Model Configuration

All model IDs are resolved at startup in this order of precedence:
1. Environment variable (e.g. `SIE_TRANSCRIBE_MODEL`)
2. `sie_models_verified.json` field for the role
3. Hard-coded fallback constant in `app/config.py` (used only if the JSON is absent — development convenience only)

| Pipeline Role | Env Var | Suggested Default | SIE Primitive |
|---|---|---|---|
| Transcription | `SIE_TRANSCRIBE_MODEL` | `openai/whisper-large-v3-turbo` | `extract` |
| OCR | `SIE_OCR_MODEL` | `lightonai/LightOnOCR-2-1B` | `extract` |
| Document parse | `SIE_DOC_MODEL` | `docling` | `extract` |
| Intent classification | `SIE_INTENT_MODEL` | `urchade/gliner_multi-v2.1` | `extract` |
| Order field extraction | `SIE_EXTRACT_MODEL` | `urchade/gliner_multi-v2.1` | `extract` |
| Embedding | `SIE_EMBED_MODEL` | `BAAI/bge-m3` | `encode` |
| Reranking | `SIE_RERANK_MODEL` | `BAAI/bge-reranker-v2-m3` | `score` |
| Reply generation | `SIE_GENERATE_MODEL` | `Qwen/Qwen3-4B-Instruct-2507` | `generate` |
| Guardrail | `SIE_GUARD_MODEL` | `Qwen/Qwen3-4B-Instruct-2507` | `generate` |

> Exact IDs for `SIE_OCR_MODEL`, `SIE_DOC_MODEL`, `SIE_INTENT_MODEL`, and `SIE_GUARD_MODEL` must be confirmed by running `scripts/check_sie_models.py` in Task 1 and updating `sie_models_verified.json` and the README before any other task proceeds.

---

## Catalog Index Design

At startup, `app/agent/indexer.py`:
1. Loads all active `catalog` rows and all `policies` rows from SQLite.
2. For each catalog row, builds a document string: `"{name} {aliases_json joined} {pack_size} {category}"`, tagged `row_type="catalog"`.
3. For each policy row of type `scheme` or `route`, builds a document string from `name + params_json`, tagged `row_type="policy"`.
4. Calls `sie_client.encode(all_documents)` in a single batch.
5. Stores the resulting matrix `(N × D float32)` and a parallel list of `(row_type, row_id)` pairs in a module-level `CatalogIndex` object.

Query time (per `raw_name`):
1. `sie_client.encode([raw_name])` → query vector.
2. `np.dot(query_vec, catalog_matrix.T)` → cosine scores (vectors are pre-normalised).
3. Filter indices by `row_type == "catalog"`, then `argsort` descending → top-20 SKU candidates.
4. `sie_client.rerank(raw_name, top20_docs)` → re-ordered with cross-encoder scores.
5. Apply threshold logic.

For policy/scheme retrieval (e.g. answering "what is the MOV for my route?"), the same cosine step is performed but filtered to `row_type == "policy"` before taking the top-20, so catalog SKUs and policy documents never pollute each other's candidate lists.

---

## Scheme Evaluation Logic

`rules/scheme.py` evaluates all `policies` rows with `type='scheme'`. Each row's `params_json` follows:

```json
{
  "sku_id": "SKU042",          // null means applies to entire order
  "category": null,             // or "noodles" — SKU-level takes precedence
  "min_qty": 10,
  "min_qty_unit": "carton",
  "discount_pct": 5.0,
  "stackable": false
}
```

Algorithm:
1. Collect all qualifying schemes (sku_id or category match, min_qty met).
2. Sort by `discount_pct` descending.
3. If top scheme has `stackable=false`, apply only that scheme.
4. Return `SchemeResult(scheme_name, discount_pct, discount_amount, gross_total, net_total)`.

---

## Conversation State Machine

```
IDLE
  │  new_order / reorder intent
  ▼
EXTRACTING
  │  all items matched
  ├─────────────────────► DRAFT
  │                          │  buyer confirms
  │                          ▼
  │  ambiguous item      PENDING_APPROVAL ──► CONFIRMED
  ├──────────────────────►   │               │
CLARIFYING                   │  owner rejects▼
  │  buyer selects            └──────────────REJECTED
  └──► DRAFT (resume)
```

The `conversations.current_order_id`, `conversations.state` (one of `IDLE`, `EXTRACTING`, `CLARIFYING`, `DRAFT`, `PENDING_APPROVAL`, `CONFIRMED`, `REJECTED`), and `conversations.context_json` (arbitrary turn-level data such as the pending clarification options) drive the pipeline's branch logic on each incoming message. All three are stored directly in the `conversations` table.

---

## Error Handling

| Scenario | Behaviour |
|---|---|
| SIE 503 / 429 | Exponential-backoff retry (3 attempts). After exhaustion, return HTTP 200 with `status="error"` and a buyer-facing fallback message. Never surface a stack trace to the buyer. |
| SIE `ModelLoadFailedError` | Log, escalate to owner, send fallback message to buyer. |
| Payload validation failure | HTTP 422 with `{error: "validation_error", detail: [...]}`. |
| Guard returns UNSAFE | Discard draft, send neutral fallback, log in `agent_traces`, create approval record. |
| Ambiguous match | Compose clarifying question, persist `CLARIFYING` state, return immediately. |
| DB write failure | Roll back transaction, return HTTP 500, log. Never double-commit. |
| Unknown buyer phone | Create a new `buyers` stub record with zero credit; require owner approval for first order. |

---

## Testing Strategy

### End-to-end tests (`tests/test_e2e.py`)
Use FastAPI `TestClient`. All 10 scenarios from Requirement 15.1 run with `SIE_MODE=mock`. Each test posts a payload to `POST /webhook/whatsapp` and asserts on the synchronous JSON response plus DB state.

### Unit tests — SIE Client (`tests/test_sie_client.py`)
Mock the underlying `SIEClient` from `sie_sdk` with `unittest.mock.patch`. Verify: mock-mode interception never calls the SDK, retry fires on 503/429 up to 3 times, timeout propagates as `SIEConnectionError`, each wrapper method passes the correct model env var to the underlying SDK call.

### Unit tests — Rules (`tests/test_rules.py`)
Each rule function is called with synthetic DB fixtures constructed in-memory (sqlite3 `:memory:`). Covers every boundary condition in Requirement 15.3.

### Integration tests — Scheme (`tests/test_scheme.py`)
Verifies scheme discount arithmetic, stacking behaviour, and the `no-scheme` path.

### Mock fixtures (`tests/fixtures/sie_mocks.py`)
One fixture per SIE method, keyed by a `(method_name, input_hash)` tuple. The hash is computed over the first argument so different inputs can return different canned responses in the multi-turn tests.

---

## Correctness Properties

These tests use `hypothesis`. E2E webhook properties use `@settings(max_examples=15)` to keep the full suite fast; pure unit properties (rules, arithmetic, retrieval) use `@settings(max_examples=50)`.

---

### Property 1: Message persistence invariant

For any well-formed `WhatsAppPayload` (arbitrary `from_`, `message_id`, `timestamp`, `type`, and matching `body`/`media_ref`), after `POST /webhook/whatsapp` returns HTTP 200, exactly one row exists in `messages` with the submitted `message_id`.

```python
@settings(max_examples=15)
@given(payload=st.builds(WhatsAppPayload, ...))
def test_message_always_persisted(payload):
    response = client.post("/webhook/whatsapp", json=payload.dict(by_alias=True))
    assert response.status_code == 200
    assert db_count("messages", message_id=payload.message_id) == 1
```
**Validates: Requirements 1.5**

---

### Property 2: Perception result always reaches the trace

For any non-text message (audio, image, document), the pipeline's reasoning trace must contain a non-empty `perception.text` field regardless of the specific content.

```python
@settings(max_examples=15)
@given(msg_type=st.sampled_from(["audio", "image", "document"]),
       data=st.binary(min_size=1, max_size=512))
def test_perception_in_trace(msg_type, data):
    response = client.post("/webhook/whatsapp", json=make_media_payload(msg_type, data))
    trace = get_trace(response.json()["trace_id"])
    assert trace["perception"]["text"]  # non-empty string
```
**Validates: Requirements 2.4**

---

### Property 3: Mock mode never opens a network socket

In `SIE_MODE=mock`, for any call to any SIE Client method with any arguments, the method must return without opening a TCP connection.

```python
@settings(max_examples=15)
@given(method=st.sampled_from(["transcribe","parse_image","parse_document",
                                "classify_intent","extract_order","encode",
                                "rerank","generate_reply","guard"]))
def test_mock_no_network(method, monkeypatch):
    monkeypatch.setattr("socket.socket.connect", raises(AssertionError))
    getattr(sie_client, method)(*MOCK_ARGS[method])  # must not raise
```
**Validates: Requirements 2.5, 14.3**

---

### Property 4: Intent output is always a valid enum member

For any text string, `sie_client.classify_intent` (in mock mode) must return one of the six defined intent values.

```python
VALID_INTENTS = {"new_order","reorder","price_inquiry","payment_status","complaint","other"}

@settings(max_examples=50)
@given(text=st.text(min_size=1))
def test_intent_always_valid(text):
    result = sie_client.classify_intent(text)
    assert result.intent in VALID_INTENTS
```
**Validates: Requirements 4.1**

---

### Property 5: Extracted order schema always valid

For any text classified as `new_order`, `sie_client.extract_order` must return a dict that passes the `OrderExtraction` Pydantic schema.

```python
@settings(max_examples=50)
@given(text=st.text(min_size=5))
def test_extraction_schema(text):
    result = sie_client.extract_order(text)
    OrderExtraction(**result)  # raises ValidationError if schema violated
```
**Validates: Requirements 4.2**

---

### Property 6: No order created for non-order intents

For any message whose mock-mode intent is not `new_order` or `reorder`, the `orders` table count must remain unchanged after the webhook call.

```python
@settings(max_examples=15)
@given(intent=st.sampled_from(["price_inquiry","payment_status","complaint","other"]))
def test_no_order_for_non_order_intent(intent, monkeypatch):
    monkeypatch.setattr(sie_client, "classify_intent",
                        lambda _: IntentResult(intent=intent))
    before = db_count("orders")
    client.post("/webhook/whatsapp", json=text_payload("anything"))
    assert db_count("orders") == before
```
**Validates: Requirements 4.4**

---

### Property 7: Retrieval candidate count is always ≤ 20

For any `raw_name` string, the catalog retrieval step (filtered to `row_type="catalog"`) returns at most 20 candidates.

```python
@settings(max_examples=50)
@given(raw_name=st.text(min_size=1, max_size=200))
def test_retrieval_bounded(raw_name):
    candidates = catalog_index.retrieve(raw_name, top_k=20, row_type="catalog")
    assert len(candidates) <= 20
```
**Validates: Requirements 5.1**

---

### Property 8: Reranker scores are sorted descending

For any list of candidate documents and any query, the output of `sie_client.rerank` must be sorted by score in non-increasing order.

```python
@settings(max_examples=50)
@given(query=st.text(min_size=1),
       candidates=st.lists(st.builds(Candidate), min_size=1, max_size=20))
def test_rerank_sorted(query, candidates):
    ranked = sie_client.rerank(query, candidates)
    scores = [c.score for c in ranked]
    assert scores == sorted(scores, reverse=True)
```
**Validates: Requirements 5.2**

---

### Property 9: No-match never commits an SKU

For any item whose mock reranker top score is < 0.50, the resulting order item must have `sku_id=null` and `match_decision="no_match"`.

```python
@settings(max_examples=15)
@given(score=st.floats(min_value=0.0, max_value=0.499))
def test_no_match_never_commits_sku(score, monkeypatch):
    monkeypatch.setattr(sie_client, "rerank",
                        lambda q, c: [RankedCandidate(c[0].id, score)])
    response = client.post("/webhook/whatsapp", json=single_item_text_payload())
    item = get_order_items(response.json()["order_id"])[0]
    assert item["sku_id"] is None
    assert item["match_decision"] == "no_match"
```
**Validates: Requirements 5.5**

---

### Property 10: Partial fill respects available stock

For any `(qty_requested, qty_available)` pair where `0 < qty_available < qty_requested`, `check_stock` must return `qty_confirmed == qty_available`.

```python
@settings(max_examples=50)
@given(qty_req=st.integers(min_value=2, max_value=1000),
       qty_avail=st.integers(min_value=1))
def test_partial_fill(qty_req, qty_avail):
    assume(qty_avail < qty_req)
    result = check_stock([OrderItem(sku_id="SKU001", qty_requested=qty_req)],
                         fake_stock({"SKU001": qty_avail}))
    assert result.items[0].qty_confirmed == qty_avail
```
**Validates: Requirements 6.1**

---

### Property 11: Outstanding balance computation is exact

For any list of `credit_ledger` rows, `compute_outstanding(buyer_id, conn)` must equal the exact sum of `amount` for all unpaid rows belonging to that buyer.

```python
@settings(max_examples=50)
@given(entries=st.lists(st.builds(LedgerEntry, paid_at=st.none()), min_size=0, max_size=50))
def test_balance_exact(entries):
    with memory_db() as conn:
        insert_ledger(conn, entries)
        expected = sum(e.amount for e in entries)
        assert compute_outstanding("B001", conn) == pytest.approx(expected)
```
**Validates: Requirements 6.3**

---

### Property 12: Credit limit exceeded always escalates

For any triple `(outstanding, order_value, credit_limit)` where `outstanding + order_value > credit_limit`, `check_credit` must return outcome `PENDING_APPROVAL` with reason `CREDIT_LIMIT_EXCEEDED`.

```python
@settings(max_examples=50)
@given(outstanding=st.floats(min_value=0, max_value=1_000_000),
       order_value=st.floats(min_value=0.01, max_value=1_000_000),
       credit_limit=st.floats(min_value=0, max_value=1_000_000))
def test_credit_limit_always_escalates(outstanding, order_value, credit_limit):
    assume(outstanding + order_value > credit_limit)
    result = check_credit_limit(outstanding, order_value, credit_limit)
    assert result.outcome == "PENDING_APPROVAL"
    assert result.reason == "CREDIT_LIMIT_EXCEEDED"
```
**Validates: Requirements 6.5**

---

### Property 13: MOV rejection for any sub-minimum order

For any `(order_total, mov)` pair where `order_total < mov`, `check_mov` must return outcome `REJECTED`.

```python
@settings(max_examples=50)
@given(order_total=st.floats(min_value=0, max_value=99_999),
       mov=st.floats(min_value=0.01, max_value=100_000))
def test_mov_rejection(order_total, mov):
    assume(order_total < mov)
    result = check_mov_rule(order_total, mov)
    assert result.outcome == "REJECTED"
```
**Validates: Requirements 6.6**

---

### Property 14: Approval threshold always escalates

For any `(order_total, threshold)` pair where `order_total > threshold`, `check_threshold` must return `PENDING_APPROVAL` with reason `EXCEEDS_APPROVAL_THRESHOLD`.

```python
@settings(max_examples=50)
@given(order_total=st.floats(min_value=0.01, max_value=10_000_000),
       threshold=st.floats(min_value=0, max_value=10_000_000))
def test_threshold_always_escalates(order_total, threshold):
    assume(order_total > threshold)
    result = check_threshold_rule(order_total, threshold)
    assert result.outcome == "PENDING_APPROVAL"
    assert result.reason == "EXCEEDS_APPROVAL_THRESHOLD"
```
**Validates: Requirements 6.8**

---

### Property 15: Scheme discount arithmetic is correct

For any `(gross_total, discount_pct)` where a scheme applies, `net_total == gross_total * (1 - discount_pct / 100)` within floating-point tolerance.

```python
@settings(max_examples=50)
@given(gross=st.floats(min_value=1.0, max_value=1_000_000.0),
       pct=st.floats(min_value=0.1, max_value=50.0))
def test_scheme_discount_arithmetic(gross, pct):
    result = apply_discount(gross, pct)
    assert result.net_total == pytest.approx(gross * (1 - pct / 100), rel=1e-6)
```
**Validates: Requirements 6.9**

---

### Property 16: UNSAFE guard never delivers the draft

For any draft message string where the guard mock returns `UNSAFE`, the WhatsApp adapter's `send` method must never be called with that exact draft string.

```python
@settings(max_examples=15)
@given(draft=st.text(min_size=1))
def test_unsafe_guard_blocks_send(draft, monkeypatch):
    monkeypatch.setattr(sie_client, "guard",
                        lambda _: GuardResult(verdict="UNSAFE", reason="test"))
    sent = []
    monkeypatch.setattr(wa_adapter, "send", lambda to, text: sent.append(text))
    client.post("/webhook/whatsapp", json=text_payload("kuch bhi"))
    assert draft not in sent
```
**Validates: Requirements 8.3, 8.5**

---

### Property 17: GET /orders/{id} response always has required fields

For any valid `order_id` that exists in the DB, the response body must contain all fields defined in `OrderDetail`.

```python
REQUIRED_FIELDS = {"order_id","buyer_id","status","created_at","items",
                   "unmatched_items","rule_checks","approval_state","reply_text","trace_id"}

@settings(max_examples=15)
@given(payload=st.builds(WhatsAppPayload, ...))
def test_order_detail_complete(payload):
    r = client.post("/webhook/whatsapp", json=payload.dict(by_alias=True))
    order_id = r.json().get("order_id")
    assume(order_id is not None)
    detail = client.get(f"/orders/{order_id}").json()
    assert REQUIRED_FIELDS.issubset(detail.keys())
```
**Validates: Requirements 10.1**

---

### Property 18: SIE Client retry behaviour matches stop_after_attempt(3)

`stop_after_attempt(3)` allows at most 3 attempts total (1 original + 2 retries). The client succeeds when `n_failures < 3` (the third attempt goes through) and raises when `n_failures >= 3` (all 3 attempts fail).

```python
@settings(max_examples=50)
@given(n_failures=st.integers(min_value=0, max_value=5))
def test_retry_count(n_failures, mock_sdk):
    mock_sdk.set_failures(n_failures)
    if n_failures < 3:
        # At least one of the 3 attempts succeeds
        sie_client.encode(["test"])
        assert mock_sdk.call_count == n_failures + 1
    else:
        # All 3 attempts fail; tenacity raises after the 3rd
        with pytest.raises(SIEError):
            sie_client.encode(["test"])
        assert mock_sdk.call_count == 3
```
**Validates: Requirements 14.5**
