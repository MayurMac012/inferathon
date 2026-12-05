"""
Task 1.3 / 1.4 -- Unified SIE Client wrapper (live + mock mode).

Live mode:  SIE_MODE=live  (default)  -- uses sie_sdk.SIEClient
Mock mode:  SIE_MODE=mock             -- returns fixtures from tests/fixtures/sie_mocks.py,
                                         never instantiates the SDK or opens a socket.

All nine pipeline methods are exposed here. Application code MUST NOT import
sie_sdk directly; always go through this module.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)


def _is_retryable(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status in (429, 503):
        return True
    msg = str(exc).lower()
    return "429" in msg or "503" in msg or "rate limit" in msg or "unavailable" in msg


_RETRY = dict(
    retry=retry_if_exception(_is_retryable),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    reraise=True,
)


def _input_hash(*args: Any, **kwargs: Any) -> str:
    payload = json.dumps(
        {"args": [str(a) for a in args], "kwargs": {k: str(v) for k, v in kwargs.items()}},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class SIEClient:
    """
    Thin wrapper around SIE Serverless API.

    In mock mode every call is intercepted by the fixture registry in
    tests/fixtures/sie_mocks.py keyed by (method_name, input_hash).
    In live mode calls are forwarded to sie_sdk.SIEClient with tenacity retries.
    """

    def __init__(self) -> None:
        self._mode = os.environ.get("SIE_MODE", "live").lower()
        self._sdk: Any = None

        if self._mode != "mock":
            from sie_sdk import SIEClient as _SDK  # type: ignore[import]
            self._sdk = _SDK(
                api_key=os.environ.get("SIE_API_KEY", ""),
                base_url=os.environ.get("SIE_BASE_URL", "https://api.superlinked.com"),
            )

    def _mock_response(self, method: str, *args: Any, **kwargs: Any) -> Any:
        from tests.fixtures.sie_mocks import get_mock
        h = _input_hash(*args, **kwargs)
        return get_mock(method, h, raw_args=args)

    @retry(**_RETRY)
    def _live_call(self, fn_name: str, *args: Any, **kwargs: Any) -> Any:
        fn = getattr(self._sdk, fn_name)
        return fn(*args, **kwargs)

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        if self._mode == "mock":
            return self._mock_response(method, *args, **kwargs)
        return self._live_call(method, *args, **kwargs)

    def transcribe(self, audio_bytes: bytes, fmt: str = "ogg") -> dict[str, Any]:
        """Transcribe audio bytes. Returns {text, model, raw}."""
        return self._call("transcribe", audio_bytes, fmt)

    def parse_image(self, image_bytes: bytes, fmt: str = "jpeg") -> dict[str, Any]:
        """OCR an image. Returns {markdown, model, raw}."""
        return self._call("parse_image", image_bytes, fmt)

    def parse_document(self, doc_bytes: bytes, fmt: str = "pdf") -> dict[str, Any]:
        """Parse a document to markdown. Returns {markdown, model, raw}."""
        return self._call("parse_document", doc_bytes, fmt)

    def classify_intent(self, text: str) -> dict[str, Any]:
        """Classify intent. Returns {intent, confidence, language, raw}."""
        return self._call("classify_intent", text)

    def extract_order(self, text: str) -> dict[str, Any]:
        """Extract structured order fields. Returns typed order dict."""
        return self._call("extract_order", text)

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Dense-embed a batch of texts. Returns list of float vectors."""
        return self._call("encode", texts)

    def rerank(self, query: str, candidates: list[str]) -> list[dict[str, Any]]:
        """Rerank candidates against query. Returns [{text, score}, ...]."""
        return self._call("rerank", query, candidates)

    def generate_reply(self, prompt: str, language: str = "english") -> dict[str, Any]:
        """Generate or translate a reply. Returns {text, model, raw}."""
        return self._call("generate_reply", prompt, language)

    def guard(self, text: str) -> dict[str, Any]:
        """Run safety guardrail. Returns {verdict: 'SAFE'|'UNSAFE', reason, raw}."""
        return self._call("guard", text)
