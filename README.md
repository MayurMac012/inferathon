## SIE Models

All model IDs are resolved at startup in precedence order:
env var → `sie_models_verified.json` → hard-coded fallback.
Run `scripts/check_sie_models.py` once against the live SIE tenant to regenerate
`sie_models_verified.json` and update this table.

| Role | Env Var | Default Model ID | SIE Primitive |
|---|---|---|---|
| Speech-to-text | `SIE_TRANSCRIBE_MODEL` | `openai/whisper-large-v3-turbo` | `transcribe` |
| Image OCR | `SIE_OCR_MODEL` | `lightonai/LightOnOCR-3-4B:markdown` | `extract` |
| Document parse | `SIE_DOC_MODEL` | `docling` | `extract` |
| Intent classification | `SIE_INTENT_MODEL` | `fastino/GLiNER2.5-Decide` | `extract` |
| Order entity extraction | `SIE_EXTRACT_MODEL` | `urchade/gliner_multi-v2.1` | `extract` |
| Dense embedding | `SIE_EMBED_MODEL` | `BAAI/bge-m3` | `encode` |
| Reranking | `SIE_RERANK_MODEL` | `Qwen/Qwen3-Reranker-4B` | `score` |
| Reply generation | `SIE_GENERATE_MODEL` | `Qwen/Qwen3.5-4B` | `generate` |
| Safety guardrail | `SIE_GUARD_MODEL` | `Qwen/Qwen3Guard-Gen-4B` | `generate` |
