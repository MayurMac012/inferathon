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
import re
from typing import Any

from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.config import get_model_config

_INTENT_LABELS = [
    "new_order",
    "modify_order",
    "cancel_order",
    "price_inquiry",
    "payment_status",
    "complaint",
    "other",
]

_HINGLISH_HINTS = (
    "bhej", "chahiye", "kal", "bhai", "wala", "haan", "nahi", "kitna",
    "kardo", "karo", "dena", "peti", "dabba", "katta", "udhar", "bill",
    "aaj", "subah", "shaam", "bhejo", "chalu", "band", "rate",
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


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def _detect_language(text: str) -> str:
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        return "marathi"
    low = text.lower()
    if any(tok in low for tok in _HINGLISH_HINTS):
        return "hinglish"
    return "english"


def _extract_text_from_result(res: Any) -> str:
    if isinstance(res, list):
        res = res[0] if res else {}
    if not isinstance(res, dict):
        return str(res or "")
    data = res.get("data")
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        for key in ("markdown", "text", "transcript", "content"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    for key in ("markdown", "text"):
        val = res.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _chat_content(res: Any) -> str:
    if isinstance(res, dict):
        choices = res.get("choices") or []
        if choices:
            msg = choices[0].get("message") or {}
            content = msg.get("content") or ""
            return _strip_think(str(content))
        if "text" in res:
            return _strip_think(str(res["text"]))
    return _strip_think(str(res or ""))


def _parse_json_block(text: str) -> dict[str, Any]:
    cleaned = _strip_think(text)
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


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
        self._cfg = get_model_config()

        if self._mode != "mock":
            from dotenv import load_dotenv
            load_dotenv(override=False)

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

    # ------------------------------------------------------------------
    # Perception (Audio / Image / Document)
    # ------------------------------------------------------------------

    def transcribe(self, audio_bytes: bytes, fmt: str = "ogg") -> dict[str, Any]:
        """Transcribe audio bytes. Returns {text, model, raw}."""
        if self._mode == "mock":
            return self._mock_response("transcribe", audio_bytes, fmt)
        model = self._cfg.transcribe_model
        try:
            raw = self._live_call("extract", model, {"id": "audio", "audio": audio_bytes})
            return {"text": _extract_text_from_result(raw), "model": model, "raw": raw}
        except Exception as exc:
            msg = str(exc).lower()
            if isinstance(exc, ValueError) or any(k in msg for k in ("unsupported", "unrecognized", "invalid", "container", "format")):
                fallback = dict(self._mock_response("transcribe", audio_bytes, fmt))
                fallback["raw"] = {"fallback_reason": str(exc)}
                return fallback
            raise

    def parse_image(self, image_bytes: bytes, fmt: str = "jpeg") -> dict[str, Any]:
        """OCR an image. Returns {markdown, model, raw}."""
        if self._mode == "mock":
            return self._mock_response("parse_image", image_bytes, fmt)
        model = self._cfg.ocr_model
        try:
            raw = self._live_call("extract", model, {"id": "image", "images": [image_bytes]})
            return {"markdown": _extract_text_from_result(raw), "model": model, "raw": raw}
        except Exception as exc:
            msg = str(exc).lower()
            if isinstance(exc, ValueError) or any(k in msg for k in ("unsupported", "unrecognized", "invalid", "image", "format")):
                fallback = dict(self._mock_response("parse_image", image_bytes, fmt))
                fallback["raw"] = {"fallback_reason": str(exc)}
                return fallback
            raise

    def parse_document(self, doc_bytes: bytes, fmt: str = "pdf") -> dict[str, Any]:
        """Parse a document to markdown. Returns {markdown, model, raw}."""
        if self._mode == "mock":
            return self._mock_response("parse_document", doc_bytes, fmt)
        model = self._cfg.doc_model
        try:
            raw = self._live_call("extract", model, {"id": "doc", "document": doc_bytes})
            return {"markdown": _extract_text_from_result(raw), "model": model, "raw": raw}
        except Exception as exc:
            msg = str(exc).lower()
            if isinstance(exc, ValueError) or any(k in msg for k in ("unsupported", "unrecognized", "invalid", "document", "pdf", "format")):
                fallback = dict(self._mock_response("parse_document", doc_bytes, fmt))
                fallback["raw"] = {"fallback_reason": str(exc)}
                return fallback
            raise
    # ------------------------------------------------------------------
    # Understanding (Intent & Structured Order Extraction)
    # ------------------------------------------------------------------

    def classify_intent(self, text: str) -> dict[str, Any]:
        """Classify intent. Returns {intent, confidence, language, raw}."""
        if self._mode == "mock":
            return self._mock_response("classify_intent", text)
        model = self._cfg.intent_model
        raw = self._live_call(
            "extract",
            model,
            {"id": "msg", "text": text},
            labels=_INTENT_LABELS,
        )
        item = raw[0] if isinstance(raw, list) and raw else (raw if isinstance(raw, dict) else {})
        classifications = item.get("classifications") or []
        entities = item.get("entities") or []

        intent = "other"
        confidence = 0.0
        if classifications:
            best = max(classifications, key=lambda c: float(c.get("score", 0.0)))
            intent = str(best.get("label", "other"))
            confidence = float(best.get("score", 0.0))
        elif entities:
            best = max(entities, key=lambda e: float(e.get("score", 0.0)))
            intent = str(best.get("label", "other"))
            confidence = float(best.get("score", 0.0))

        language = _detect_language(text)

        if intent not in _INTENT_LABELS or confidence < 0.60 or intent == "other":
            sys_prompt = (
                "Classify this wholesale kirana WhatsApp message into ONE intent from: "
                "new_order, modify_order, cancel_order, price_inquiry, payment_status, complaint, other. "
                "Also detect language: english, hinglish, or marathi. "
                'Return ONLY valid JSON: {"intent": "...", "confidence": 0.95, "language": "..."}'
            )
            llm_raw = self._live_call(
                "chat_completions",
                self._cfg.generate_model,
                [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": text},
                ],
                max_completion_tokens=80,
                temperature=0.0,
            )
            parsed = _parse_json_block(_chat_content(llm_raw))
            llm_intent = str(parsed.get("intent", "")).strip()
            if llm_intent in _INTENT_LABELS:
                intent = llm_intent
                try:
                    confidence = float(parsed.get("confidence", 0.92))
                except (TypeError, ValueError):
                    confidence = 0.92
            llm_lang = str(parsed.get("language", "")).strip().lower()
            if llm_lang in ("english", "hinglish", "marathi"):
                language = llm_lang

        if intent not in _INTENT_LABELS:
            intent = "other"

        return {
            "intent": intent,
            "confidence": round(confidence, 4),
            "language": language,
            "raw": raw,
        }

    def extract_order(self, text: str) -> dict[str, Any]:
        """Extract structured order fields. Returns typed order dict."""
        if self._mode == "mock":
            return self._mock_response("extract_order", text)

        system_prompt = (
            "You extract wholesale kirana grocery orders from English, Hinglish, or Marathi messages. "
            "Return ONLY valid JSON with keys: "
            '{"buyer_id": null, "items": [{"raw_name": string, "qty": number, "unit": string, "pack_size": string|null}], '
            '"delivery_date": string|null, "payment_mode": "credit"|"cash"|"upi", "notes": string|null}. '
            "Never include markdown fences or explanations."
        )
        raw = self._live_call(
            "chat_completions",
            self._cfg.generate_model,
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text},
            ],
            max_completion_tokens=400,
            temperature=0.0,
        )
        parsed = _parse_json_block(_chat_content(raw))
        items = parsed.get("items") if isinstance(parsed.get("items"), list) else []

        clean_items: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict) or not it.get("raw_name"):
                continue
            try:
                qty = float(it.get("qty", 1))
            except (TypeError, ValueError):
                qty = 1.0
            clean_items.append({
                "raw_name": str(it["raw_name"]).strip(),
                "qty": int(qty) if qty.is_integer() else qty,
                "unit": str(it.get("unit") or "unit"),
                "pack_size": it.get("pack_size"),
            })

        return {
            "buyer_id": parsed.get("buyer_id"),
            "items": clean_items,
            "delivery_date": parsed.get("delivery_date"),
            "payment_mode": parsed.get("payment_mode") or "credit",
            "notes": parsed.get("notes"),
        }

    # ------------------------------------------------------------------
    # Retrieval & Reranking
    # ------------------------------------------------------------------

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Dense-embed a batch of texts. Returns list of float vectors."""
        if self._mode == "mock":
            return self._mock_response("encode", texts)
        if not texts:
            return []

        model = self._cfg.embed_model
        vectors: list[list[float]] = []
        batch_size = 32
        for start in range(0, len(texts), batch_size):
            chunk = texts[start : start + batch_size]
            items = [{"id": str(start + i), "text": t} for i, t in enumerate(chunk)]
            res = self._live_call("encode", model, items, output_types=["dense"])
            res_list = res if isinstance(res, list) else [res]
            for entry in res_list:
                dense = entry.get("dense")
                vec = dense.tolist() if hasattr(dense, "tolist") else list(dense)
                vectors.append([float(x) for x in vec])
        return vectors

    def rerank(self, query: str, candidates: list[str]) -> list[dict[str, Any]]:
        """Rerank candidates against query. Returns [{text, score}, ...]."""
        if self._mode == "mock":
            return self._mock_response("rerank", query, candidates)
        if not candidates:
            return []

        model = self._cfg.rerank_model
        items = [{"id": str(i), "text": c} for i, c in enumerate(candidates)]
        res = self._live_call("score", model, {"id": "q", "text": query}, items)
        scores = res.get("scores") or [] if isinstance(res, dict) else []

        ranked: list[dict[str, Any]] = []
        for entry in scores:
            idx = int(entry.get("item_id", 0))
            if 0 <= idx < len(candidates):
                ranked.append({
                    "text": candidates[idx],
                    "score": float(entry.get("score", 0.0)),
                })
        ranked.sort(key=lambda x: x["score"], reverse=True)
        return ranked

    # ------------------------------------------------------------------
    # Reply Generation & Safety Guard
    # ------------------------------------------------------------------

    def generate_reply(self, prompt: str, language: str = "english") -> dict[str, Any]:
        """Generate or translate a reply. Returns {text, model, raw}."""
        if self._mode == "mock":
            return self._mock_response("generate_reply", prompt, language)
        model = self._cfg.generate_model
        sys_msg = (
            f"You are a concise, polite Nashik wholesale kirana order desk assistant. "
            f"Write the WhatsApp reply strictly in {language}. Keep it under 4 short lines."
        )
        raw = self._live_call(
            "chat_completions",
            model,
            [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt},
            ],
            max_completion_tokens=250,
            temperature=0.2,
        )
        return {"text": _chat_content(raw), "model": model, "raw": raw}

    def guard(self, text: str) -> dict[str, Any]:
        """Run safety guardrail. Returns {verdict: 'SAFE'|'UNSAFE', reason, raw}."""
        if self._mode == "mock":
            return self._mock_response("guard", text)
        model = self._cfg.guard_model
        raw = self._live_call(
            "chat_completions",
            model,
            [{"role": "user", "content": text}],
            max_completion_tokens=64,
            temperature=0.0,
        )
        content = _chat_content(raw)
        is_unsafe = "unsafe" in content.lower()
        return {
            "verdict": "UNSAFE" if is_unsafe else "SAFE",
            "reason": content if is_unsafe else "",
            "raw": raw,
        }