# Technical Rules & SIE Usage
- Backend: Python 3.12 + FastAPI inside a local `.venv` virtual environment.
- Frontend / Demo UI: Next.js or lightweight React/HTML simulator for live WhatsApp thread testing and agent trace inspection.
- SIE Integration (Required): Use Superlinked Inference Engine (`sie-sdk` or HTTP client) for at least 3 primitives:
  1. `extract`: Pull structured entities (customer intent, SKU/item names, quantities, dates, amounts) from unstructured WhatsApp messages.
  2. `encode`: Generate embeddings for catalog items, FAQs, and past order context.
  3. `score`: Rerank top retrieval candidates with a multilingual reranker (e.g., `BAAI/bge-reranker-v2-m3`) before the agent replies.
  4. `generate`: Optional small-model generation for fast replies or routing.
- Architecture Rule: Keep all SIE calls behind a single `app/services/sie_client.py` wrapper with retry logic and structured logging.
- Testing: Write `pytest` tests for the webhook parser, SIE client wrapper (with mocked fixtures), and agent state transitions. Run `pytest` before marking any task complete.