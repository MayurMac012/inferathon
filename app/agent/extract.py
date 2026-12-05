"""
Task 4.2 -- Intent classification and order extraction.

extract(text, conversation_id, conn, sie) → ExtractionResult

Steps:
  1. Classify intent via sie.classify_intent(text)
  2. Detect language from the result and persist to conversations.language
  3. For new_order / reorder: call sie.extract_order(text)
  4. All other intents: return stub result, no orders row created
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.services.sie_client import SIEClient

VALID_INTENTS = frozenset({
    "new_order", "reorder", "price_inquiry",
    "payment_status", "complaint", "other",
})

ORDER_INTENTS = frozenset({"new_order", "reorder"})
VALID_LANGUAGES = frozenset({"hinglish", "marathi", "english"})


@dataclass
class ExtractionResult:
    intent: str
    confidence: float
    language: str
    order_data: dict[str, Any] | None     # populated for order intents only
    raw_intent: dict[str, Any] = field(default_factory=dict)
    raw_extraction: dict[str, Any] = field(default_factory=dict)


def extract(
    text: str,
    conversation_id: str,
    conn: sqlite3.Connection,
    sie: SIEClient,
) -> ExtractionResult:
    """
    Classify intent and, for order intents, extract structured order data.
    Persists detected language to conversations table.
    Never creates an orders row — that is the pipeline's responsibility.
    """
    # 1. Classify intent
    intent_result = sie.classify_intent(text)

    intent = intent_result.get("intent", "other")
    # Normalise: if the returned intent is not in the valid set, coerce to "other"
    if intent not in VALID_INTENTS:
        intent = "other"

    confidence = float(intent_result.get("confidence", 0.0))

    # 2. Detect language
    language = intent_result.get("language", "hinglish")
    if language not in VALID_LANGUAGES:
        language = "hinglish"

    # 3. Persist language to conversations
    conn.execute(
        "UPDATE conversations SET language = ?, updated_at = datetime('now') WHERE id = ?",
        (language, conversation_id),
    )
    conn.commit()

    # 4. For order intents, extract structured fields
    order_data: dict[str, Any] | None = None
    raw_extraction: dict[str, Any] = {}

    if intent in ORDER_INTENTS:
        extraction = sie.extract_order(text)
        raw_extraction = extraction
        order_data = {
            "buyer_id": extraction.get("buyer_id"),
            "items": extraction.get("items", []),
            "delivery_date": extraction.get("delivery_date"),
            "payment_mode": extraction.get("payment_mode"),
            "notes": extraction.get("notes"),
        }

    return ExtractionResult(
        intent=intent,
        confidence=confidence,
        language=language,
        order_data=order_data,
        raw_intent=intent_result,
        raw_extraction=raw_extraction,
    )
