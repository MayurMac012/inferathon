"""
Task 5.3 -- SKU matching via retrieve -> rerank -> threshold.

match_item(raw_name, catalog_index, sie) -> MatchResult

Steps per item:
  1. catalog_index.retrieve(raw_name, 20, "catalog") -> top-20 candidates.
  2. sie.rerank(raw_name, [cand["document"] for cand in candidates]) -> ranked list.
  3. Apply threshold logic:
       matched   : top score >= 0.85  (auto-commit, single winner)
       ambiguous : top score >= 0.50 AND < 0.85, OR top-two scores within 0.10
       no_match  : top score < 0.50  (never commit a SKU ID)

MatchResult.sku_id is None unless decision == "matched".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agent.indexer import CatalogIndex
from app.services.sie_client import SIEClient

# Thresholds (from design.md)
MATCH_THRESHOLD: float = 0.85
AMBIGUOUS_LOW: float = 0.50
TIE_DELTA: float = 0.10


@dataclass
class MatchResult:
    decision: str                       # "matched" | "ambiguous" | "no_match"
    sku_id: str | None                  # None unless decision == "matched"
    confidence: float                   # top reranker score
    candidates_with_scores: list[dict[str, Any]] = field(default_factory=list)
    # [{sku_id, name, score}, ...]


def _resolve_sku(
    reranker_text: str,
    candidates: list[dict[str, Any]],
) -> str | None:
    """
    Map a reranker result text back to a sku_id using four strategies:

    (a) Exact match on candidate["document"]
    (b) Case-insensitive: reranker_text contained in document, or document
        starts with reranker_text
    (c) Case-insensitive: document contained in reranker_text (reranker echoed
        a name that is a prefix of the compound document string)
    (d) Fallback: first (highest cosine-similarity) candidate

    Returns the row_id (sku_id) of the best match, or None if no candidates.
    """
    if not candidates:
        return None

    low_text = reranker_text.strip().lower()

    # (a) Exact match
    for c in candidates:
        if c["document"] == reranker_text:
            return c["row_id"]

    # (b) reranker_text is a substring of the document (case-insensitive)
    for c in candidates:
        low_doc = c["document"].lower()
        if low_text and low_text in low_doc:
            return c["row_id"]

    # (b2) document starts with reranker_text
    for c in candidates:
        low_doc = c["document"].lower()
        if low_text and low_doc.startswith(low_text):
            return c["row_id"]

    # (c) document is a substring of reranker_text (inverted containment)
    for c in candidates:
        low_doc = c["document"].lower()
        if low_doc and low_doc in low_text:
            return c["row_id"]

    # (d) Fallback: best cosine candidate (first in retrieve() order)
    return candidates[0]["row_id"]


def _apply_threshold(
    ranked: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> tuple[str, str | None, float]:
    """
    Apply threshold logic to reranker output.

    Returns (decision, sku_id_or_None, top_score).
    `candidates` is the original retrieve() output (parallel order preserved).
    `ranked` is the reranker output: [{text, score}, ...] sorted descending.
    """
    if not ranked:
        return ("no_match", None, 0.0)

    top_score = float(ranked[0]["score"])

    if top_score >= MATCH_THRESHOLD:
        # Confident match -- resolve sku_id robustly
        top_text = ranked[0].get("text", "")
        sku_id = _resolve_sku(top_text, candidates)
        return ("matched", sku_id, top_score)

    if top_score < AMBIGUOUS_LOW:
        return ("no_match", None, top_score)

    # top_score in [0.50, 0.85) -- check for tie within top-2
    if len(ranked) >= 2:
        second_score = float(ranked[1]["score"])
        if (top_score - second_score) <= TIE_DELTA:
            return ("ambiguous", None, top_score)

    # Single score in [0.50, 0.85) with no close competitor is still ambiguous
    return ("ambiguous", None, top_score)


def match_item(
    raw_name: str,
    catalog_index: CatalogIndex,
    sie: SIEClient,
) -> MatchResult:
    """
    Match a single raw item name against the catalog.

    Returns a MatchResult with decision, sku_id (if matched), confidence, and
    a list of candidates_with_scores.
    """
    # 1. Retrieve top-20 catalog candidates
    candidates = catalog_index.retrieve(raw_name, top_k=20, row_type="catalog", sie=sie)

    if not candidates:
        return MatchResult(
            decision="no_match",
            sku_id=None,
            confidence=0.0,
            candidates_with_scores=[],
        )

    # 2. Rerank
    candidate_texts = [c["document"] for c in candidates]
    ranked = sie.rerank(raw_name, candidate_texts)

    # 3. Build candidates_with_scores (resolve sku_id for display)
    candidates_with_scores = [
        {
            "sku_id": _resolve_sku(r.get("text", ""), candidates),
            "name": r.get("text", ""),
            "score": float(r.get("score", 0.0)),
        }
        for r in ranked
    ]

    # 4. Apply threshold
    decision, sku_id, confidence = _apply_threshold(ranked, candidates)

    return MatchResult(
        decision=decision,
        sku_id=sku_id,
        confidence=confidence,
        candidates_with_scores=candidates_with_scores,
    )
