"""
Task 5.1 / 5.2 -- Catalog Indexer and vector retrieval.

CatalogIndex is a module-level singleton built by calling build(conn, sie).

Build phase (5.1):
  1. Load all active catalog rows from SQLite, tagged row_type="catalog".
  2. Load all policies rows of type 'scheme' or 'route', tagged row_type="policy".
  3. Build a document string per row.
  4. Call sie_client.encode(all_documents) in a single batch.
  5. Store the resulting N×D float32 matrix and a parallel list of
     (row_type, row_id) pairs in the module-level CatalogIndex object.

Query phase (5.2):
  retrieve(query_text, top_k, row_type):
    1. sie_client.encode([query_text]) → query vector.
    2. np.dot(query_vec, catalog_matrix.T) → cosine scores (pre-normalised).
    3. Filter indices by row_type, argsort descending, take top_k.
    4. Return list of dicts: {row_type, row_id, document, score}.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.services.sie_client import SIEClient


@dataclass
class _IndexEntry:
    row_type: str   # "catalog" | "policy"
    row_id: str
    document: str


class CatalogIndex:
    """
    Holds the dense embedding matrix and row metadata for fast vector retrieval.
    """

    def __init__(self) -> None:
        self._entries: list[_IndexEntry] = []
        self._matrix: np.ndarray | None = None   # shape (N, D) float32
        self._built: bool = False

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self, conn: sqlite3.Connection, sie: SIEClient) -> None:
        """
        Load catalog + policy rows, embed in one batch, store matrix.
        Safe to call multiple times; each call rebuilds from scratch.
        """
        entries: list[_IndexEntry] = []

        # -- catalog rows ------------------------------------------------
        conn.row_factory = sqlite3.Row
        cur = conn.execute(
            "SELECT id, name, category, unit, pack_size, aliases_json "
            "FROM catalog WHERE active = 1"
        )
        for row in cur.fetchall():
            aliases: list[str] = []
            try:
                aliases = json.loads(row["aliases_json"] or "[]")
            except (json.JSONDecodeError, TypeError):
                aliases = []
            aliases_str = " ".join(aliases) if aliases else ""
            doc = f"{row['name']} {aliases_str} {row['pack_size']} {row['category']}".strip()
            entries.append(_IndexEntry(
                row_type="catalog",
                row_id=row["id"],
                document=doc,
            ))

        # -- policy rows (scheme / route) --------------------------------
        cur = conn.execute(
            "SELECT id, name, params_json "
            "FROM policies WHERE (type = 'scheme' OR type = 'route') AND active = 1"
        )
        for row in cur.fetchall():
            params_str = row["params_json"] or "{}"
            doc = f"{row['name']} {params_str}".strip()
            entries.append(_IndexEntry(
                row_type="policy",
                row_id=row["id"],
                document=doc,
            ))

        if not entries:
            self._entries = []
            self._matrix = None
            self._built = True
            return

        documents = [e.document for e in entries]
        raw_vectors = sie.encode(documents)

        # Normalise each vector (sie_client may return pre-normalised, but be safe)
        matrix = np.array(raw_vectors, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1.0, norms)   # avoid div-by-zero
        matrix = matrix / norms

        self._entries = entries
        self._matrix = matrix
        self._built = True

    # ------------------------------------------------------------------
    # Query (5.2)
    # ------------------------------------------------------------------

    def retrieve(
        self,
        query_text: str,
        top_k: int,
        row_type: str,
        sie: SIEClient | None = None,
    ) -> list[dict[str, Any]]:
        """
        Encode query_text, compute cosine similarity, filter by row_type,
        return up to top_k entries sorted by descending score.

        Parameters
        ----------
        query_text : str
            Raw SKU name or search query.
        top_k : int
            Maximum number of results to return.
        row_type : str
            "catalog" or "policy".  Only rows of this type are returned.
        sie : SIEClient
            Required to encode the query.  Must be provided.

        Returns
        -------
        list[dict]  each with keys: row_type, row_id, document, score.
        """
        if sie is None:
            raise ValueError("sie (SIEClient) must be provided to retrieve()")

        if not self._built or self._matrix is None or len(self._entries) == 0:
            return []

        # Encode query
        raw_q = sie.encode([query_text])
        q_vec = np.array(raw_q[0], dtype=np.float32)
        q_norm = np.linalg.norm(q_vec)
        if q_norm > 0:
            q_vec = q_vec / q_norm

        # Cosine similarity: matrix rows are pre-normalised
        scores = self._matrix @ q_vec   # shape (N,)

        # Filter indices by row_type
        filtered_indices = [
            i for i, e in enumerate(self._entries) if e.row_type == row_type
        ]

        if not filtered_indices:
            return []

        # Sort filtered indices by descending score
        filtered_indices_sorted = sorted(
            filtered_indices,
            key=lambda i: float(scores[i]),
            reverse=True,
        )

        top_indices = filtered_indices_sorted[:top_k]

        return [
            {
                "row_type": self._entries[i].row_type,
                "row_id": self._entries[i].row_id,
                "document": self._entries[i].document,
                "score": float(scores[i]),
            }
            for i in top_indices
        ]

    # ------------------------------------------------------------------
    # Convenience
    # ------------------------------------------------------------------

    @property
    def is_built(self) -> bool:
        return self._built

    @property
    def size(self) -> int:
        return len(self._entries)


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

catalog_index = CatalogIndex()
