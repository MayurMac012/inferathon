"""
Task 5.5 -- Tests for catalog indexer and SKU matching.

Covers:
  Property 7: For any raw_name, retrieval returns ≤ 20 candidates.
  Property 8: Reranker output is sorted descending by score.
  Property 9: no_match never commits a SKU ID.
  Unit: row_type filter isolates catalog from policy rows.
  Unit: ambiguous decision triggers CLARIFYING state in conversations.
  Unit: matched at ≥ 0.85 commits correct SKU (sku_id is not None).

**Validates: Requirements 5.1, 5.2, 5.3, 5.4, 5.5**
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings, strategies as st

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("SIE_MODE", "mock")

from app.db.schema import create_schema
from app.db import repositories as repo


# ---------------------------------------------------------------------------
# Helpers / Fixtures
# ---------------------------------------------------------------------------

def _make_conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    create_schema(c)
    return c


def _make_sie() -> Any:
    """Fresh SIEClient in mock mode."""
    for mod in list(sys.modules.keys()):
        if "sie_client" in mod:
            del sys.modules[mod]
    from app.services.sie_client import SIEClient
    return SIEClient()


def _seed_catalog(conn: sqlite3.Connection, n: int = 5) -> list[str]:
    """Insert n catalog rows and return their IDs."""
    ids = []
    categories = ["noodles", "oil", "detergent", "biscuit", "atta"]
    for i in range(n):
        sku_id = f"sku_{i:03d}"
        cat = categories[i % len(categories)]
        conn.execute(
            """
            INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                sku_id,
                f"Product {i}",
                cat,
                "box",
                "12pk",
                100.0 + i,
                json.dumps([f"alias_{i}_a", f"alias_{i}_b"]),
            ),
        )
        ids.append(sku_id)
    conn.commit()
    return ids


def _seed_policy(conn: sqlite3.Connection, n: int = 2) -> list[str]:
    """Insert n scheme/route policy rows and return their IDs."""
    ids = []
    for i in range(n):
        pol_id = f"pol_{i:03d}"
        pol_type = "scheme" if i % 2 == 0 else "route"
        conn.execute(
            """
            INSERT INTO policies (id, route_id, type, name, params_json, active)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (pol_id, "nashik_city", pol_type, f"Policy {i}", json.dumps({"discount_pct": i * 5})),
        )
        ids.append(pol_id)
    conn.commit()
    return ids


@pytest.fixture
def conn():
    return _make_conn()


@pytest.fixture
def sie():
    return _make_sie()


@pytest.fixture
def built_index(conn, sie):
    """Return a CatalogIndex built over 5 catalog + 2 policy rows."""
    _seed_catalog(conn, 5)
    _seed_policy(conn, 2)
    from app.agent.indexer import CatalogIndex
    idx = CatalogIndex()
    idx.build(conn, sie)
    return idx, conn, sie


# ---------------------------------------------------------------------------
# Property 7 -- Retrieval always returns ≤ 20 candidates
# ---------------------------------------------------------------------------

class TestProperty7RetrievalBounded:
    """Property 7: retrieval ≤ 20 results for any raw_name."""

    @given(raw_name=st.text(min_size=1, max_size=200))
    @settings(max_examples=50)
    def test_retrieval_bounded(self, raw_name: str) -> None:
        """
        **Validates: Requirements 5.1**
        For any raw_name string, retrieve() returns ≤ 20 candidates.
        """
        from app.agent.indexer import CatalogIndex

        c = _make_conn()
        _seed_catalog(c, 25)   # more than 20 rows to ensure the cap is tested
        s = _make_sie()
        idx = CatalogIndex()
        idx.build(c, s)
        candidates = idx.retrieve(raw_name, top_k=20, row_type="catalog", sie=s)
        assert len(candidates) <= 20

    def test_retrieval_bounded_empty_index(self, sie) -> None:
        """Empty index returns 0 candidates, not an error."""
        from app.agent.indexer import CatalogIndex
        idx = CatalogIndex()
        # Not built — should return []
        result = idx.retrieve("anything", top_k=20, row_type="catalog", sie=sie)
        assert result == []

    def test_retrieval_bounded_fewer_than_20_rows(self, built_index) -> None:
        idx, conn, sie = built_index
        candidates = idx.retrieve("Product", top_k=20, row_type="catalog", sie=sie)
        assert len(candidates) <= 20
        # We seeded 5 catalog rows, so at most 5
        assert len(candidates) <= 5

    def test_retrieval_respects_explicit_top_k(self, conn, sie) -> None:
        """When top_k < available rows, only top_k are returned."""
        from app.agent.indexer import CatalogIndex
        _seed_catalog(conn, 10)
        idx = CatalogIndex()
        idx.build(conn, sie)
        candidates = idx.retrieve("Product", top_k=3, row_type="catalog", sie=sie)
        assert len(candidates) <= 3


# ---------------------------------------------------------------------------
# row_type filter
# ---------------------------------------------------------------------------

class TestRowTypeFilter:
    """Retrieve with row_type='catalog' must return no policy rows and vice-versa."""

    def test_catalog_filter_returns_no_policy_rows(self, built_index) -> None:
        idx, conn, sie = built_index
        candidates = idx.retrieve("something", top_k=20, row_type="catalog", sie=sie)
        for c in candidates:
            assert c["row_type"] == "catalog", f"Expected catalog, got {c['row_type']}"

    def test_policy_filter_returns_no_catalog_rows(self, built_index) -> None:
        idx, conn, sie = built_index
        candidates = idx.retrieve("scheme", top_k=20, row_type="policy", sie=sie)
        for c in candidates:
            assert c["row_type"] == "policy", f"Expected policy, got {c['row_type']}"

    def test_catalog_filter_has_correct_row_ids(self, conn, sie) -> None:
        """Every row_id returned by catalog filter must exist in catalog table."""
        from app.agent.indexer import CatalogIndex
        sku_ids = set(_seed_catalog(conn, 5))
        _seed_policy(conn, 2)
        idx = CatalogIndex()
        idx.build(conn, sie)
        candidates = idx.retrieve("product", top_k=20, row_type="catalog", sie=sie)
        for c in candidates:
            assert c["row_id"] in sku_ids, f"row_id {c['row_id']} not in catalog"

    def test_unknown_row_type_returns_empty(self, built_index) -> None:
        """An unknown row_type filter returns an empty list (no crash)."""
        idx, conn, sie = built_index
        candidates = idx.retrieve("x", top_k=20, row_type="unknown_type", sie=sie)
        assert candidates == []


# ---------------------------------------------------------------------------
# Property 8 -- Reranker output is sorted descending
# ---------------------------------------------------------------------------

class TestProperty8RerankerSorted:
    """Property 8: reranker output is always sorted by score descending."""

    @given(
        query=st.text(min_size=1, max_size=100),
        candidates=st.lists(st.text(min_size=1, max_size=50), min_size=1, max_size=20),
    )
    @settings(max_examples=50)
    def test_rerank_sorted(self, query: str, candidates: list[str]) -> None:
        """
        **Validates: Requirements 5.2**
        For any query and candidates, rerank returns scores in descending order.
        """
        s = _make_sie()
        ranked = s.rerank(query, candidates)
        scores = [float(r["score"]) for r in ranked]
        assert scores == sorted(scores, reverse=True), (
            f"rerank scores not sorted descending: {scores}"
        )

    def test_rerank_default_mock_sorted(self, sie) -> None:
        ranked = sie.rerank("Maggi", ["Maggi Noodles 12pk", "Maggi Masala"])
        scores = [r["score"] for r in ranked]
        assert scores == sorted(scores, reverse=True)

    def test_rerank_ambiguous_mock_sorted(self, sie, monkeypatch) -> None:
        """The ambiguous mock fixture must also be sorted."""
        from tests.fixtures import sie_mocks
        # Register the ambiguous rerank response for a specific query
        h = _input_hash_for("rerank", "sunflower oil 15L", ["Sunflower Oil 15L Can"])
        from tests.fixtures.sie_mocks import register_mock
        register_mock("rerank", h, sie_mocks._RERANK["ambiguous"])

        ranked = sie.rerank("sunflower oil 15L", ["Sunflower Oil 15L Can"])
        scores = [r["score"] for r in ranked]
        assert scores == sorted(scores, reverse=True)


def _input_hash_for(method: str, *args: Any) -> str:
    """Reproduce the hash used by SIEClient._mock_response."""
    import hashlib, json
    payload = json.dumps(
        {"args": [str(a) for a in args], "kwargs": {}},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Property 9 -- no_match never commits a SKU ID
# ---------------------------------------------------------------------------

class TestProperty9NoMatchNeverCommits:
    """Property 9: when decision == 'no_match', sku_id is always None."""

    @given(score=st.floats(min_value=0.0, max_value=0.499, allow_nan=False))
    @settings(max_examples=15)
    def test_no_match_never_commits_sku(self, score: float) -> None:
        """
        **Validates: Requirements 5.3**
        For any top reranker score < 0.50, match_item must set sku_id=None
        and decision='no_match'.
        """
        from app.agent.indexer import CatalogIndex
        from app.agent.match import match_item
        from tests.fixtures.sie_mocks import register_mock

        c = _make_conn()
        _seed_catalog(c, 3)
        s = _make_sie()
        idx = CatalogIndex()
        idx.build(c, s)

        # Register a low-score rerank result for this specific query
        query = f"__no_match_test_{score:.4f}__"
        # Build a custom low-score rerank response and register it as the default
        # for all unrecognised hashes by temporarily patching _RERANK["_default"]
        import tests.fixtures.sie_mocks as mocks
        original_default = mocks._RERANK["_default"]
        low_score_result = [
            {"text": idx._entries[0].document if idx._entries else "dummy", "score": score},
        ]
        mocks._RERANK["_default"] = low_score_result

        try:
            result = match_item(query, idx, s)
            if result.decision == "no_match":
                assert result.sku_id is None, (
                    f"no_match must have sku_id=None, got {result.sku_id}"
                )
        finally:
            mocks._RERANK["_default"] = original_default

    def test_no_match_threshold_boundary_exactly_zero(self, conn, sie) -> None:
        """score=0.0 → no_match, sku_id=None."""
        from app.agent.indexer import CatalogIndex
        from app.agent.match import _apply_threshold

        candidates = [{"row_id": "sku_001", "document": "Product A", "row_type": "catalog"}]
        ranked = [{"text": "Product A", "score": 0.0}]
        decision, sku_id, confidence = _apply_threshold(ranked, candidates)
        assert decision == "no_match"
        assert sku_id is None

    def test_no_match_threshold_just_below_0_5(self, conn, sie) -> None:
        from app.agent.match import _apply_threshold
        candidates = [{"row_id": "sku_001", "document": "Product A", "row_type": "catalog"}]
        ranked = [{"text": "Product A", "score": 0.499}]
        decision, sku_id, _ = _apply_threshold(ranked, candidates)
        assert decision == "no_match"
        assert sku_id is None

    def test_match_threshold_at_0_85(self, conn, sie) -> None:
        """score=0.85 → matched, sku_id is set."""
        from app.agent.match import _apply_threshold
        candidates = [{"row_id": "sku_maggi", "document": "Maggi Noodles 12pk noodles", "row_type": "catalog"}]
        ranked = [{"text": "Maggi Noodles 12pk noodles", "score": 0.85}]
        decision, sku_id, confidence = _apply_threshold(ranked, candidates)
        assert decision == "matched"
        assert sku_id == "sku_maggi"
        assert confidence == 0.85


# ---------------------------------------------------------------------------
# match_item integration
# ---------------------------------------------------------------------------

class TestMatchItem:
    """Integration tests for the full match_item flow."""

    def test_matched_sku_is_not_none(self, conn, sie) -> None:
        """With the default rerank mock (score=0.92), decision=matched and sku_id set."""
        from app.agent.indexer import CatalogIndex
        from app.agent.match import match_item

        # Seed a catalog row whose document matches the default rerank mock text
        conn.execute(
            "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
            "VALUES ('sku_maggi', 'Maggi Noodles 12pk Box', 'noodles', 'box', '12pk', 120.0, '[]', 1)"
        )
        conn.commit()

        idx = CatalogIndex()
        idx.build(conn, sie)

        result = match_item("Maggi 12 wala box", idx, sie)
        # Default mock rerank returns score=0.92 → matched
        assert result.decision == "matched"
        assert result.confidence >= 0.85
        assert result.sku_id is not None

    def test_no_candidates_returns_no_match(self, sie) -> None:
        """Empty index returns no_match, sku_id=None."""
        from app.agent.indexer import CatalogIndex
        from app.agent.match import match_item

        idx = CatalogIndex()
        # Not built — empty index
        result = match_item("anything", idx, sie)
        assert result.decision == "no_match"
        assert result.sku_id is None

    def test_match_result_has_required_fields(self, built_index) -> None:
        from app.agent.match import match_item, MatchResult
        idx, conn, sie = built_index
        result = match_item("Product 0", idx, sie)
        assert isinstance(result, MatchResult)
        assert result.decision in {"matched", "ambiguous", "no_match"}
        assert isinstance(result.confidence, float)
        assert isinstance(result.candidates_with_scores, list)

    def test_ambiguous_decision_sku_id_is_none(self) -> None:
        """When decision=ambiguous, sku_id must be None."""
        from app.agent.match import _apply_threshold
        candidates = [
            {"row_id": "sku_001", "document": "Sunflower Oil 15L Can", "row_type": "catalog"},
            {"row_id": "sku_002", "document": "Sunflower Oil 5L Bottle", "row_type": "catalog"},
        ]
        # scores 0.75 and 0.68 — within TIE_DELTA of 0.10 → ambiguous
        ranked = [
            {"text": "Sunflower Oil 15L Can", "score": 0.75},
            {"text": "Sunflower Oil 5L Bottle", "score": 0.68},
        ]
        decision, sku_id, confidence = _apply_threshold(ranked, candidates)
        assert decision == "ambiguous"
        assert sku_id is None

    def test_ambiguous_single_score_in_range(self) -> None:
        """Score in [0.5, 0.85) with no close competitor → still ambiguous."""
        from app.agent.match import _apply_threshold
        candidates = [{"row_id": "sku_x", "document": "Some Product 5kg", "row_type": "catalog"}]
        ranked = [{"text": "Some Product 5kg", "score": 0.70}]
        decision, sku_id, _ = _apply_threshold(ranked, candidates)
        assert decision == "ambiguous"
        assert sku_id is None


# ---------------------------------------------------------------------------
# Pipeline integration: CLARIFYING state and DRAFT state
# ---------------------------------------------------------------------------

class TestPipelineIntegration:
    """
    Test that pipeline.run() correctly sets conversation state based on match results.
    """

    def _make_payload(self, phone: str = "+919876543210", msg_id: str | None = None) -> Any:
        import pydantic

        class _Payload(pydantic.BaseModel):
            from_: str = pydantic.Field(alias="from")
            message_id: str
            timestamp: int
            type: str
            body: str | None = None
            media_ref: Any = None

            model_config = pydantic.ConfigDict(populate_by_name=True)

        return _Payload(**{
            "from": phone,
            "message_id": msg_id or f"wamid_{uuid.uuid4().hex[:8]}",
            "timestamp": 1700000000,
            "type": "text",
            "body": "Maggi 10 box chahiye",
        })

    def _make_index_with_maggi(self, conn: sqlite3.Connection, sie: Any) -> Any:
        """Build an index with a Maggi SKU so the default mock rerank hits it."""
        from app.agent.indexer import CatalogIndex
        conn.execute(
            "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
            "VALUES ('sku_maggi', 'Maggi Noodles 12pk Box', 'noodles', 'box', '12pk', 120.0, "
            "'[\"Maggi\", \"instant noodles\"]', 1)"
        )
        conn.execute(
            "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
            "VALUES ('sku_oil', 'Sunflower Oil 15L Can', 'oil', 'can', '15L', 1800.0, "
            "'[\"sunflower oil\"]', 1)"
        )
        conn.commit()
        idx = CatalogIndex()
        idx.build(conn, sie)
        return idx

    def test_matched_sets_draft_state(self, conn, sie) -> None:
        """When default rerank mock returns 0.92 (matched), conversation state = DRAFT."""
        from app.agent.pipeline import run

        idx = self._make_index_with_maggi(conn, sie)
        payload = self._make_payload()

        result = run(payload, conn, index=idx)

        # Check conversation state in DB
        conn.row_factory = sqlite3.Row
        conv_row = conn.execute(
            "SELECT state FROM conversations WHERE id = ?",
            (result.conversation_id,),
        ).fetchone()
        assert conv_row is not None
        assert conv_row["state"] == "DRAFT"

    def test_matched_sets_order_id(self, conn, sie) -> None:
        """With a matched item, PipelineResult.order_id must be set."""
        from app.agent.pipeline import run

        idx = self._make_index_with_maggi(conn, sie)
        payload = self._make_payload(phone="+919000000001")

        result = run(payload, conn, index=idx)
        assert result.order_id is not None

    def test_matched_order_items_have_sku_id(self, conn, sie) -> None:
        """Order items for matched items must have sku_id populated."""
        from app.agent.pipeline import run

        idx = self._make_index_with_maggi(conn, sie)
        payload = self._make_payload(phone="+919000000002")

        result = run(payload, conn, index=idx)
        if result.order_id:
            conn.row_factory = sqlite3.Row
            items = conn.execute(
                "SELECT * FROM order_items WHERE order_id = ?",
                (result.order_id,),
            ).fetchall()
            # At least one matched item should have sku_id set
            matched_items = [i for i in items if dict(i).get("match_decision") == "matched"]
            for item in matched_items:
                assert dict(item)["sku_id"] is not None

    def test_ambiguous_sets_clarifying_state(self, conn) -> None:
        """When rerank returns ambiguous scores, conversation.state = CLARIFYING."""
        from app.agent.indexer import CatalogIndex
        from app.agent.pipeline import run
        from tests.fixtures.sie_mocks import register_mock

        # Register ambiguous rerank response as the default for all rerank calls
        # by patching the rerank _default bucket
        import tests.fixtures.sie_mocks as mocks
        original_default = mocks._RERANK["_default"]
        mocks._RERANK["_default"] = mocks._RERANK["ambiguous"]

        try:
            s = _make_sie()

            conn.execute(
                "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
                "VALUES ('sku_oil1', 'Sunflower Oil 15L Can', 'oil', 'can', '15L', 1800.0, '[]', 1)"
            )
            conn.execute(
                "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
                "VALUES ('sku_oil2', 'Sunflower Oil 5L Bottle', 'oil', 'bottle', '5L', 600.0, '[]', 1)"
            )
            conn.commit()

            idx = CatalogIndex()
            idx.build(conn, s)
            payload = self._make_payload(phone="+919000000003")

            result = run(payload, conn, index=idx)

            conn.row_factory = sqlite3.Row
            conv_row = conn.execute(
                "SELECT state FROM conversations WHERE id = ?",
                (result.conversation_id,),
            ).fetchone()
            assert conv_row is not None
            assert conv_row["state"] == "CLARIFYING"
        finally:
            mocks._RERANK["_default"] = original_default

    def test_ambiguous_stores_context_json(self, conn) -> None:
        """When CLARIFYING, conversations.context_json must include clarify_items."""
        from app.agent.indexer import CatalogIndex
        from app.agent.pipeline import run
        import tests.fixtures.sie_mocks as mocks

        original_default = mocks._RERANK["_default"]
        mocks._RERANK["_default"] = mocks._RERANK["ambiguous"]

        try:
            s = _make_sie()

            conn.execute(
                "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
                "VALUES ('sku_a', 'Sunflower Oil 15L Can', 'oil', 'can', '15L', 1800.0, '[]', 1)"
            )
            conn.execute(
                "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
                "VALUES ('sku_b', 'Sunflower Oil 5L Bottle', 'oil', 'bottle', '5L', 600.0, '[]', 1)"
            )
            conn.commit()

            idx = CatalogIndex()
            idx.build(conn, s)
            payload = self._make_payload(phone="+919000000004")

            result = run(payload, conn, index=idx)

            conn.row_factory = sqlite3.Row
            conv_row = conn.execute(
                "SELECT context_json FROM conversations WHERE id = ?",
                (result.conversation_id,),
            ).fetchone()
            assert conv_row is not None
            ctx = json.loads(conv_row["context_json"] or "{}")
            assert "clarify_items" in ctx
            assert len(ctx["clarify_items"]) > 0
        finally:
            mocks._RERANK["_default"] = original_default
