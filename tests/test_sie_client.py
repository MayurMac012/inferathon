"""
Task 1.6 -- Tests for app/services/sie_client.py

All tests run with SIE_MODE=mock so no network is needed.

Properties tested:
  - Mock interception: all nine methods return fixture data, never call the SDK.
  - Retry fires n+1 times for n < 3 failures (Property 18 partial).
  - Raises after exactly 3 consecutive failures (Property 18 full).
  - Each wrapper resolves the correct model ID via ModelConfig.
  - guard() returns a dict with 'verdict' key.
  - encode() returns a list of unit-normalised float vectors.
  - rerank() returns a list sorted by score descending.
"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIE_MODE", "mock")
    try:
        from app.config import get_model_config
        get_model_config.cache_clear()
    except Exception:
        pass
    if "app.services.sie_client" in sys.modules:
        del sys.modules["app.services.sie_client"]


def _make_client() -> Any:
    if "app.services.sie_client" in sys.modules:
        del sys.modules["app.services.sie_client"]
    from app.services.sie_client import SIEClient
    return SIEClient()


# ===========================================================================
# 1. Mock interception -- all nine methods return fixture data
# ===========================================================================

class TestMockInterception:
    def test_transcribe_returns_text(self) -> None:
        result = _make_client().transcribe(b"audio_bytes")
        assert isinstance(result, dict)
        assert isinstance(result.get("text"), str)
        assert len(result["text"]) > 0

    def test_parse_image_returns_markdown(self) -> None:
        result = _make_client().parse_image(b"image_bytes")
        assert isinstance(result, dict)
        assert "markdown" in result

    def test_parse_document_returns_markdown(self) -> None:
        result = _make_client().parse_document(b"doc_bytes")
        assert isinstance(result, dict)
        assert "markdown" in result

    def test_classify_intent_valid_intent(self) -> None:
        result = _make_client().classify_intent("Maggi 10 box chahiye")
        assert result["intent"] in {
            "new_order", "reorder", "price_inquiry",
            "payment_status", "complaint", "other",
        }
        assert 0.0 <= result["confidence"] <= 1.0

    def test_extract_order_returns_items(self) -> None:
        result = _make_client().extract_order("Maggi 10 box")
        assert isinstance(result.get("items"), list)

    def test_encode_returns_vectors(self) -> None:
        result = _make_client().encode(["Maggi Noodles"])
        assert isinstance(result, list)
        assert isinstance(result[0], list)
        assert all(isinstance(x, float) for x in result[0])

    def test_rerank_returns_scored_list(self) -> None:
        result = _make_client().rerank("Maggi box", ["Maggi Noodles 12pk", "Maggi 6pk"])
        assert isinstance(result, list)
        assert all("score" in item for item in result)

    def test_generate_reply_returns_text(self) -> None:
        result = _make_client().generate_reply("Confirm order")
        assert isinstance(result.get("text"), str)

    def test_guard_returns_verdict(self) -> None:
        result = _make_client().guard("Your order is confirmed.")
        assert result["verdict"] in {"SAFE", "UNSAFE"}

    def test_mock_mode_never_instantiates_sdk(self) -> None:
        fake_sdk_module = types.ModuleType("sie_sdk")
        constructor_spy = MagicMock(
            side_effect=RuntimeError("SDK must not be called in mock mode")
        )
        fake_sdk_module.SIEClient = constructor_spy

        with patch.dict(sys.modules, {"sie_sdk": fake_sdk_module}):
            if "app.services.sie_client" in sys.modules:
                del sys.modules["app.services.sie_client"]
            from app.services.sie_client import SIEClient
            client = SIEClient()
            client.transcribe(b"x")
            client.classify_intent("hi")
            client.guard("safe text")

        constructor_spy.assert_not_called()


# ===========================================================================
# 2. Retry behaviour (Property 18)
# ===========================================================================

class _RetryableError(Exception):
    status_code = 503


class TestRetryBehaviour:
    def _live_client(self, monkeypatch: pytest.MonkeyPatch, fake_sdk: Any) -> Any:
        monkeypatch.setenv("SIE_MODE", "live")
        if "app.services.sie_client" in sys.modules:
            del sys.modules["app.services.sie_client"]
        from app.services.sie_client import SIEClient
        client = SIEClient.__new__(SIEClient)
        client._mode = "live"
        client._sdk = fake_sdk
        return client

    def test_succeeds_after_one_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_sdk = MagicMock()
        fake_sdk.transcribe = MagicMock(
            side_effect=[_RetryableError("503"), {"text": "ok", "model": "m", "raw": {}}]
        )
        client = self._live_client(monkeypatch, fake_sdk)
        result = client._live_call("transcribe", b"audio", "ogg")
        assert result["text"] == "ok"
        assert fake_sdk.transcribe.call_count == 2

    def test_succeeds_after_two_failures(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_sdk = MagicMock()
        fake_sdk.transcribe = MagicMock(
            side_effect=[
                _RetryableError("503"),
                _RetryableError("503"),
                {"text": "ok", "model": "m", "raw": {}},
            ]
        )
        client = self._live_client(monkeypatch, fake_sdk)
        result = client._live_call("transcribe", b"audio", "ogg")
        assert result["text"] == "ok"
        assert fake_sdk.transcribe.call_count == 3

    def test_raises_after_three_failures(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_sdk = MagicMock()
        fake_sdk.transcribe = MagicMock(side_effect=_RetryableError("503"))
        client = self._live_client(monkeypatch, fake_sdk)
        with pytest.raises(_RetryableError):
            client._live_call("transcribe", b"audio", "ogg")
        assert fake_sdk.transcribe.call_count == 3

    def test_non_retryable_not_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class _BadRequest(Exception):
            status_code = 400

        fake_sdk = MagicMock()
        fake_sdk.transcribe = MagicMock(side_effect=_BadRequest("400"))
        client = self._live_client(monkeypatch, fake_sdk)
        with pytest.raises(_BadRequest):
            client._live_call("transcribe", b"audio", "ogg")
        assert fake_sdk.transcribe.call_count == 1


# ===========================================================================
# 3. ModelConfig resolves all nine roles correctly
# ===========================================================================

EXPECTED_MODELS = {
    "transcribe_model": "openai/whisper-large-v3-turbo",
    "ocr_model":        "lightonai/LightOnOCR-3-4B:markdown",
    "doc_model":        "docling",
    "intent_model":     "fastino/GLiNER2.5-Decide",
    "extract_model":    "urchade/gliner_multi-v2.1",
    "embed_model":      "BAAI/bge-m3",
    "rerank_model":     "Qwen/Qwen3-Reranker-4B",
    "generate_model":   "Qwen/Qwen3.5-4B",
    "guard_model":      "Qwen/Qwen3Guard-Gen-4B",
}

ENV_VARS = [
    "SIE_TRANSCRIBE_MODEL", "SIE_OCR_MODEL", "SIE_DOC_MODEL",
    "SIE_INTENT_MODEL", "SIE_EXTRACT_MODEL", "SIE_EMBED_MODEL",
    "SIE_RERANK_MODEL", "SIE_GENERATE_MODEL", "SIE_GUARD_MODEL",
]


class TestModelConfig:
    def test_all_roles_resolve_to_confirmed_ids(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for ev in ENV_VARS:
            monkeypatch.delenv(ev, raising=False)
        from app.config import ModelConfig, get_model_config
        get_model_config.cache_clear()
        cfg = ModelConfig.load()
        for attr, expected in EXPECTED_MODELS.items():
            assert getattr(cfg, attr) == expected, (
                f"ModelConfig.{attr} = {getattr(cfg, attr)!r}, expected {expected!r}"
            )

    def test_env_var_overrides_verified_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SIE_EMBED_MODEL", "my-custom-embed-model")
        from app.config import ModelConfig, get_model_config
        get_model_config.cache_clear()
        cfg = ModelConfig.load()
        assert cfg.embed_model == "my-custom-embed-model"

    def test_get_model_by_env_var_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for ev in ENV_VARS:
            monkeypatch.delenv(ev, raising=False)
        from app.config import ModelConfig, get_model_config
        get_model_config.cache_clear()
        cfg = ModelConfig.load()
        assert cfg.get_model("SIE_EMBED_MODEL") == "BAAI/bge-m3"
        assert cfg.get_model("SIE_GUARD_MODEL") == "Qwen/Qwen3Guard-Gen-4B"
        assert cfg.get_model("SIE_TRANSCRIBE_MODEL") == "openai/whisper-large-v3-turbo"

    def test_get_model_unknown_key_raises(self) -> None:
        from app.config import ModelConfig
        cfg = ModelConfig.load()
        with pytest.raises(KeyError):
            cfg.get_model("SIE_NONEXISTENT_MODEL")


# ===========================================================================
# 4. encode() invariants
# ===========================================================================

class TestEncodeInvariants:
    def test_returns_one_vector_for_one_text(self) -> None:
        result = _make_client().encode(["hello"])
        assert len(result) == 1
        assert isinstance(result[0], list)

    def test_vector_is_unit_normalised(self) -> None:
        import math
        result = _make_client().encode(["Maggi Noodles"])
        vec = result[0]
        norm = math.sqrt(sum(x * x for x in vec))
        assert abs(norm - 1.0) < 1e-6, f"norm={norm}"

    def test_all_elements_are_float(self) -> None:
        result = _make_client().encode(["test"])
        assert all(isinstance(x, float) for x in result[0])


# ===========================================================================
# 5. rerank() ordering invariant
# ===========================================================================

class TestRerankInvariants:
    def test_scores_descending(self) -> None:
        result = _make_client().rerank("Maggi box", ["Maggi 12pk", "Maggi 6pk", "Oil"])
        scores = [item["score"] for item in result]
        assert scores == sorted(scores, reverse=True), f"not descending: {scores}"

    def test_each_item_has_text_and_score(self) -> None:
        result = _make_client().rerank("query", ["a", "b"])
        for item in result:
            assert "text" in item
            assert isinstance(item["score"], float)


# ===========================================================================
# 6. guard() verdict invariant
# ===========================================================================

class TestGuardInvariants:
    def test_verdict_is_safe_or_unsafe(self) -> None:
        result = _make_client().guard("Your order is confirmed.")
        assert result["verdict"] in {"SAFE", "UNSAFE"}

    def test_has_reason_field(self) -> None:
        result = _make_client().guard("some text")
        assert "reason" in result
