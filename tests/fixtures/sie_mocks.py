"""
Task 1.5 -- Deterministic SIE mock fixtures.

Registry keyed by method name -> dict of {input_hash: response}.
The fallback key "_default" is used when no hash matches.

get_mock(method, input_hash) is the only public API.
"""

from __future__ import annotations

import math
from typing import Any


def _make_vector(seed: int, dim: int = 768) -> list[float]:
    v = [math.sin(seed * i * 0.01) for i in range(1, dim + 1)]
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


_TRANSCRIBE: dict[str, Any] = {
    "_default": {
        "text": "Maggi 10 box aur sunflower oil 15 litre chahiye",
        "model": "openai/whisper-large-v3-turbo",
        "raw": {"duration_seconds": 4.2},
    },
    "marathi_voice": {
        "text": "mala Maggi 10 box ani sunflower oil 15 litre have ahe",
        "model": "openai/whisper-large-v3-turbo",
        "raw": {"duration_seconds": 5.1},
    },
}

_PARSE_IMAGE: dict[str, Any] = {
    "_default": {
        "markdown": "Maggi Noodles 12pk x 10\nSunflower Oil 15L x 2\nAriel 1kg x 5",
        "model": "lightonai/LightOnOCR-3-4B:markdown",
        "raw": {"pages": 1},
    },
}

_PARSE_DOCUMENT: dict[str, Any] = {
    "_default": {
        "markdown": "# Purchase Order\n\nMaggi Noodles 12pk | 10 boxes\nSunflower Oil 15L | 2 cans",
        "model": "docling",
        "raw": {"pages": 2},
    },
}

_CLASSIFY_INTENT: dict[str, Any] = {
    "_default": {
        "intent": "new_order",
        "confidence": 0.94,
        "language": "hinglish",
        "raw": {},
    },
    "price_inq": {
        "intent": "price_inquiry",
        "confidence": 0.91,
        "language": "english",
        "raw": {},
    },
    "pay_status": {
        "intent": "payment_status",
        "confidence": 0.88,
        "language": "hinglish",
        "raw": {},
    },
    "complaint": {
        "intent": "complaint",
        "confidence": 0.85,
        "language": "marathi",
        "raw": {},
    },
    "reorder": {
        "intent": "reorder",
        "confidence": 0.92,
        "language": "hinglish",
        "raw": {},
    },
}

_EXTRACT_ORDER: dict[str, Any] = {
    "_default": {
        "buyer_id": "buyer_001",
        "items": [
            {"raw_name": "Maggi 12 wala box", "qty": 10, "unit": "box", "pack_size": "12pk"},
            {"raw_name": "sunflower oil 15 litre", "qty": 2, "unit": "can", "pack_size": "15L"},
        ],
        "delivery_date": None,
        "payment_mode": "credit",
        "notes": None,
    },
    "reorder": {
        "buyer_id": "buyer_002",
        "items": [
            {"raw_name": "Ariel 1kg", "qty": 5, "unit": "packet", "pack_size": "1kg"},
        ],
        "delivery_date": "2025-02-10",
        "payment_mode": "cash",
        "notes": "urgent",
    },
}

_ENCODE: dict[str, Any] = {
    "_default": [_make_vector(1)],
    "batch_2": [_make_vector(1), _make_vector(2)],
    "batch_20": [_make_vector(i) for i in range(1, 21)],
}


def _encode_for_batch(texts: list[str]) -> list[list[float]]:
    """
    Return one pre-normalised vector per text deterministically.
    Used by the encode mock to handle arbitrary batch sizes without
    requiring a registered hash for every possible input.
    """
    return [_make_vector(abs(hash(t)) % 100 + 1) for t in texts]

_RERANK: dict[str, Any] = {
    "_default": [
        {"text": "Maggi Noodles 12pk Box", "score": 0.92},
        {"text": "Maggi Noodles 6pk", "score": 0.71},
        {"text": "Maggi Masala Noodles", "score": 0.65},
    ],
    "ambiguous": [
        {"text": "Sunflower Oil 15L Can", "score": 0.75},
        {"text": "Sunflower Oil 5L Bottle", "score": 0.68},
        {"text": "Sunflower Refined Oil 1L", "score": 0.42},
    ],
    "no_match": [
        {"text": "Coconut Oil 1L", "score": 0.31},
        {"text": "Mustard Oil 1L", "score": 0.28},
    ],
}

_GENERATE_REPLY: dict[str, Any] = {
    "_default": {
        "text": "Aapka order confirm ho gaya hai. Delivery kal hogi.",
        "model": "Qwen/Qwen3.5-4B",
        "raw": {},
    },
    "marathi": {
        "text": "Tumchi order confirm jhali ahe. Udya delivery hoil.",
        "model": "Qwen/Qwen3.5-4B",
        "raw": {},
    },
    "english": {
        "text": "Your order has been confirmed. Delivery tomorrow.",
        "model": "Qwen/Qwen3.5-4B",
        "raw": {},
    },
}

_GUARD: dict[str, Any] = {
    "_default": {
        "verdict": "SAFE",
        "reason": "",
        "raw": {},
    },
    "unsafe": {
        "verdict": "UNSAFE",
        "reason": "Contains prohibited content",
        "raw": {},
    },
}

_REGISTRY: dict[str, dict[str, Any]] = {
    "transcribe":      _TRANSCRIBE,
    "parse_image":     _PARSE_IMAGE,
    "parse_document":  _PARSE_DOCUMENT,
    "classify_intent": _CLASSIFY_INTENT,
    "extract_order":   _EXTRACT_ORDER,
    "encode":          _ENCODE,
    "rerank":          _RERANK,
    "generate_reply":  _GENERATE_REPLY,
    "guard":           _GUARD,
}

ALL_METHODS = list(_REGISTRY.keys())


def get_mock(method: str, input_hash: str, raw_args: Any = None) -> Any:
    if method not in _REGISTRY:
        raise KeyError(f"No mock registered for SIE method {method!r}")
    bucket = _REGISTRY[method]
    if input_hash in bucket:
        return bucket[input_hash]
    # For encode: if the first arg is a list, return one vector per element
    if method == "encode" and raw_args is not None:
        texts = raw_args[0] if raw_args else []
        if isinstance(texts, list) and len(texts) > 0:
            return _encode_for_batch(texts)
    return bucket["_default"]


def register_mock(method: str, input_hash: str, response: Any) -> None:
    if method not in _REGISTRY:
        _REGISTRY[method] = {}
    _REGISTRY[method][input_hash] = response
