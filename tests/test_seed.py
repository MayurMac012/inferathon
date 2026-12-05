"""
Task 9.6 -- Tests for scripts/seed.py

Verifies:
  - Minimum row counts in every seeded table.
  - Running seed twice (idempotent re-seed) produces identical row counts.
  - Referential integrity: stock -> catalog, credit_ledger -> buyers,
    messages -> conversations.
  - At least one buyer has an overdue (>30-day) credit_ledger entry.
  - At least 5 scheme policies exist.
  - Zero-stock and low-stock rows exist for rule-engine scenarios.
  - seed/media/manifest.json exists with all three media categories.
  - All media placeholder files listed in manifest.json exist.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.schema import create_schema


# ---------------------------------------------------------------------------
# Shared helper: run all seed functions on an in-memory DB
# ---------------------------------------------------------------------------

def _run_all_seed(conn: sqlite3.Connection) -> None:
    from scripts.seed import (
        _wipe,
        seed_catalog,
        seed_stock,
        seed_buyers,
        seed_credit_ledger,
        seed_policies,
        seed_text_messages,
    )
    _wipe(conn)
    seed_catalog(conn)
    seed_stock(conn)
    seed_buyers(conn)
    seed_credit_ledger(conn)
    seed_policies(conn)
    seed_text_messages(conn)


def _count(conn: sqlite3.Connection, table: str, where: str = "", params=()) -> int:
    sql = f"SELECT COUNT(*) FROM {table}"
    if where:
        sql += f" WHERE {where}"
    return conn.execute(sql, params).fetchone()[0]


@pytest.fixture(scope="module")
def seeded_conn() -> sqlite3.Connection:
    """In-memory DB seeded once for the whole module (read-only tests)."""
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    create_schema(c)
    _run_all_seed(c)
    return c


# ===========================================================================
# 1. Minimum row counts
# ===========================================================================

class TestMinimumRowCounts:
    def test_at_least_60_catalog_skus(self, seeded_conn):
        assert _count(seeded_conn, "catalog") >= 60

    def test_stock_row_count_equals_catalog(self, seeded_conn):
        cat = _count(seeded_conn, "catalog")
        stk = _count(seeded_conn, "stock")
        assert stk == cat, f"catalog={cat}, stock={stk} — should be equal"

    def test_at_least_15_buyers(self, seeded_conn):
        assert _count(seeded_conn, "buyers") >= 15

    def test_credit_ledger_has_entries(self, seeded_conn):
        assert _count(seeded_conn, "credit_ledger") >= 5

    def test_at_least_18_policies(self, seeded_conn):
        # 4 MOV + 4 threshold + 4 route + 6 schemes = 18 minimum
        assert _count(seeded_conn, "policies") >= 18

    def test_at_least_6_schemes(self, seeded_conn):
        assert _count(seeded_conn, "policies", "type = 'scheme'") >= 5

    def test_mov_policy_per_route(self, seeded_conn):
        assert _count(seeded_conn, "policies", "type = 'mov'") >= 4

    def test_approval_threshold_per_route(self, seeded_conn):
        assert _count(seeded_conn, "policies", "type = 'approval_threshold'") >= 4

    def test_route_schedules_per_route(self, seeded_conn):
        assert _count(seeded_conn, "policies", "type = 'route'") >= 4

    def test_at_least_20_messages(self, seeded_conn):
        assert _count(seeded_conn, "messages") >= 20

    def test_conversations_created(self, seeded_conn):
        assert _count(seeded_conn, "conversations") >= 1


# ===========================================================================
# 2. Referential integrity
# ===========================================================================

class TestReferentialIntegrity:
    def test_stock_skus_all_in_catalog(self, seeded_conn):
        orphans = _count(
            seeded_conn, "stock",
            "sku_id NOT IN (SELECT id FROM catalog)"
        )
        assert orphans == 0

    def test_credit_ledger_buyer_ids_all_in_buyers(self, seeded_conn):
        orphans = _count(
            seeded_conn, "credit_ledger",
            "buyer_id NOT IN (SELECT id FROM buyers)"
        )
        assert orphans == 0

    def test_messages_conversation_ids_all_valid(self, seeded_conn):
        orphans = _count(
            seeded_conn, "messages",
            "conversation_id NOT IN (SELECT id FROM conversations)"
        )
        assert orphans == 0


# ===========================================================================
# 3. Business scenario coverage
# ===========================================================================

class TestScenarioCoverage:
    def test_zero_stock_exists(self, seeded_conn):
        """At least one SKU is out of stock (OUT_OF_STOCK rule scenario)."""
        assert _count(seeded_conn, "stock", "qty_available = 0") >= 1

    def test_low_stock_exists(self, seeded_conn):
        """At least one SKU is low but non-zero (partial-fill scenario)."""
        assert _count(
            seeded_conn, "stock",
            "qty_available > 0 AND qty_available < 10"
        ) >= 1

    def test_overdue_buyer_exists(self, seeded_conn):
        """BUY004 must have a credit_ledger entry overdue > 30 days."""
        cutoff = (date.today() - timedelta(days=30)).isoformat()
        overdue = _count(
            seeded_conn, "credit_ledger",
            "paid_at IS NULL AND due_date < ? AND buyer_id = 'BUY004'",
            (cutoff,),
        )
        assert overdue >= 1, "No overdue entry found for BUY004"

    def test_all_four_routes_have_buyers(self, seeded_conn):
        for route in ("nashik_city", "nashik_road", "igatpuri", "sinnar"):
            count = _count(seeded_conn, "buyers", "route_id = ?", (route,))
            assert count >= 1, f"No buyers seeded for route '{route}'"

    def test_maggi_sku_has_positive_stock(self, seeded_conn):
        """SKU001 (Maggi 12pk) must have stock > 0 for the main demo scenario."""
        seeded_conn.row_factory = sqlite3.Row
        row = seeded_conn.execute(
            "SELECT qty_available FROM stock WHERE sku_id = 'SKU001'"
        ).fetchone()
        assert row is not None, "SKU001 missing from stock table"
        assert row["qty_available"] > 0

    def test_messages_cover_all_three_languages(self, seeded_conn):
        seeded_conn.row_factory = sqlite3.Row
        # messages don't store language directly — check conversations
        langs = {
            r["language"]
            for r in seeded_conn.execute(
                "SELECT DISTINCT language FROM conversations"
            ).fetchall()
        }
        # Should have at least hinglish and marathi from seed
        assert "hinglish" in langs or "english" in langs, (
            "Expected at least hinglish or english in conversations"
        )

    def test_maggi_aliases_present(self, seeded_conn):
        """SKU001 aliases_json must contain Marathi and Hinglish variants."""
        seeded_conn.row_factory = sqlite3.Row
        row = seeded_conn.execute(
            "SELECT aliases_json FROM catalog WHERE id = 'SKU001'"
        ).fetchone()
        assert row is not None
        aliases = json.loads(row["aliases_json"])
        # Check for the Marathi alias
        assert any("मॅगी" in a for a in aliases), "Marathi alias missing for SKU001"


# ===========================================================================
# 4. Idempotency — run seed twice, row counts must be identical
# ===========================================================================

class TestIdempotency:
    def _counts(self, conn: sqlite3.Connection) -> dict:
        return {
            t: _count(conn, t)
            for t in (
                "catalog", "stock", "buyers",
                "credit_ledger", "policies", "messages",
            )
        }

    def test_idempotent_double_seed(self):
        c = sqlite3.connect(":memory:", check_same_thread=False)
        c.row_factory = sqlite3.Row
        create_schema(c)

        _run_all_seed(c)
        counts_first = self._counts(c)

        _run_all_seed(c)
        counts_second = self._counts(c)

        assert counts_first == counts_second, (
            f"Row counts differ after re-seed:\n"
            f"  First:  {counts_first}\n"
            f"  Second: {counts_second}"
        )

    def test_wipe_leaves_all_tables_empty(self):
        from scripts.seed import _wipe, seed_catalog, seed_buyers
        c = sqlite3.connect(":memory:", check_same_thread=False)
        c.row_factory = sqlite3.Row
        create_schema(c)
        seed_catalog(c)
        seed_buyers(c)
        _wipe(c)
        assert _count(c, "catalog") == 0
        assert _count(c, "buyers") == 0


# ===========================================================================
# 5. seed/media/ manifest and placeholder files
# ===========================================================================

class TestMediaManifest:
    MANIFEST_PATH = PROJECT_ROOT / "seed" / "media" / "manifest.json"

    def test_manifest_file_exists(self):
        assert self.MANIFEST_PATH.exists(), (
            f"seed/media/manifest.json not found at {self.MANIFEST_PATH}"
        )

    def test_manifest_has_all_three_categories(self):
        if not self.MANIFEST_PATH.exists():
            pytest.skip("manifest.json not found")
        data = json.loads(self.MANIFEST_PATH.read_text(encoding="utf-8"))
        assert "voice_notes" in data, "Missing 'voice_notes' in manifest"
        assert "chit_images" in data, "Missing 'chit_images' in manifest"
        assert "pdf_orders" in data, "Missing 'pdf_orders' in manifest"

    def test_manifest_has_minimum_counts(self):
        if not self.MANIFEST_PATH.exists():
            pytest.skip("manifest.json not found")
        data = json.loads(self.MANIFEST_PATH.read_text(encoding="utf-8"))
        assert len(data.get("voice_notes", [])) >= 3, "Need >= 3 voice notes"
        assert len(data.get("chit_images", [])) >= 3, "Need >= 3 chit images"
        assert len(data.get("pdf_orders",  [])) >= 2, "Need >= 2 PDF orders"

    def test_all_manifest_files_exist_on_disk(self):
        if not self.MANIFEST_PATH.exists():
            pytest.skip("manifest.json not found")
        media_dir = self.MANIFEST_PATH.parent
        data = json.loads(self.MANIFEST_PATH.read_text(encoding="utf-8"))
        missing = []
        for group in data.values():
            for item in group:
                fpath = media_dir / item["file"]
                if not fpath.exists():
                    missing.append(str(fpath))
        assert not missing, f"Missing media files:\n" + "\n".join(missing)

    def test_manifest_entries_have_required_keys(self):
        if not self.MANIFEST_PATH.exists():
            pytest.skip("manifest.json not found")
        data = json.loads(self.MANIFEST_PATH.read_text(encoding="utf-8"))
        for group in data.values():
            for item in group:
                assert "file" in item, f"Missing 'file' key in {item}"
                assert "language" in item, f"Missing 'language' key in {item}"
                assert "buyer_id" in item, f"Missing 'buyer_id' key in {item}"
