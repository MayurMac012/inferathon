"""
Task 1.2 -- ModelConfig
Loads SIE model IDs with the following precedence for each role:
  1. Environment variable (highest priority)
  2. sie_models_verified.json produced by scripts/check_sie_models.py
  3. Hard-coded fallback constant (lowest priority)

Call get_model_config() anywhere a ModelConfig is needed.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

_FALLBACKS: dict[str, str] = {
    "SIE_TRANSCRIBE_MODEL": "openai/whisper-large-v3-turbo",
    "SIE_OCR_MODEL":        "lightonai/LightOnOCR-3-4B:markdown",
    "SIE_DOC_MODEL":        "docling",
    "SIE_INTENT_MODEL":     "fastino/GLiNER2.5-Decide",
    "SIE_EXTRACT_MODEL":    "urchade/gliner_multi-v2.1",
    "SIE_EMBED_MODEL":      "BAAI/bge-m3",
    "SIE_RERANK_MODEL":     "Qwen/Qwen3-Reranker-4B",
    "SIE_GENERATE_MODEL":   "Qwen/Qwen3.5-4B",
    "SIE_GUARD_MODEL":      "Qwen/Qwen3Guard-Gen-4B",
}

_ENV_TO_ROLE: dict[str, str] = {
    "SIE_TRANSCRIBE_MODEL": "transcribe",
    "SIE_OCR_MODEL":        "ocr",
    "SIE_DOC_MODEL":        "doc_parse",
    "SIE_INTENT_MODEL":     "intent",
    "SIE_EXTRACT_MODEL":    "extract",
    "SIE_EMBED_MODEL":      "embed",
    "SIE_RERANK_MODEL":     "rerank",
    "SIE_GENERATE_MODEL":   "generate",
    "SIE_GUARD_MODEL":      "guard",
}

_VERIFIED_JSON = Path(__file__).parent.parent / "sie_models_verified.json"


def _load_verified_json() -> dict[str, str]:
    if _VERIFIED_JSON.is_file():
        try:
            return json.loads(_VERIFIED_JSON.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _resolve(env_var: str, verified: dict[str, str]) -> str:
    value = os.environ.get(env_var, "").strip()
    if value:
        return value
    role = _ENV_TO_ROLE[env_var]
    if role in verified:
        return verified[role]
    return _FALLBACKS[env_var]


@dataclass(frozen=True)
class ModelConfig:
    transcribe_model: str
    ocr_model: str
    doc_model: str
    intent_model: str
    extract_model: str
    embed_model: str
    rerank_model: str
    generate_model: str
    guard_model: str

    _by_env: dict[str, str] = field(default_factory=dict, compare=False, repr=False)

    @classmethod
    def load(cls) -> "ModelConfig":
        verified = _load_verified_json()
        resolved = {env_var: _resolve(env_var, verified) for env_var in _ENV_TO_ROLE}
        return cls(
            transcribe_model=resolved["SIE_TRANSCRIBE_MODEL"],
            ocr_model=resolved["SIE_OCR_MODEL"],
            doc_model=resolved["SIE_DOC_MODEL"],
            intent_model=resolved["SIE_INTENT_MODEL"],
            extract_model=resolved["SIE_EXTRACT_MODEL"],
            embed_model=resolved["SIE_EMBED_MODEL"],
            rerank_model=resolved["SIE_RERANK_MODEL"],
            generate_model=resolved["SIE_GENERATE_MODEL"],
            guard_model=resolved["SIE_GUARD_MODEL"],
            _by_env=resolved,
        )

    def get_model(self, env_var: str) -> str:
        if env_var not in self._by_env:
            raise KeyError(f"Unknown model env var: {env_var!r}")
        return self._by_env[env_var]


@lru_cache(maxsize=1)
def get_model_config() -> ModelConfig:
    """Cached accessor -- call this instead of ModelConfig.load() after startup."""
    return ModelConfig.load()
