"""
pgvector retrieval backend for Supabase Postgres.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from psycopg2.extras import RealDictCursor

from ..db import connection, vector_literal


@dataclass
class PGChunk:
    """
    Shape-compatible chunk object for retrieval agent conversion.
    """
    chunk_id: str
    text: str
    document_id: str
    section: str
    metadata: Dict[str, Any]


class PGVectorStore:
    """
    Minimal pgvector search wrapper (connections come from src.db's pool).
    """

    @classmethod
    def from_settings(cls) -> "PGVectorStore":
        return cls()

    def search(
        self,
        query_embedding,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Tuple[PGChunk, float]]:
        """
        Query top-k chunks by cosine distance in pgvector.
        """
        filters = filters or {}
        jurisdiction = filters.get("jurisdiction")
        vector_param = vector_literal(query_embedding.tolist())

        sql = """
            select
                clause_id,
                section,
                text,
                document_id,
                metadata,
                1 - (embedding <=> %s::vector) as similarity
            from chunks
            where (%s is null or metadata->>'jurisdiction' = %s)
            order by embedding <=> %s::vector
            limit %s;
        """

        with connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    sql,
                    (
                        vector_param,
                        jurisdiction,
                        jurisdiction,
                        vector_param,
                        top_k,
                    ),
                )
                rows = cur.fetchall()

        results: List[Tuple[PGChunk, float]] = []
        for row in rows:
            chunk = PGChunk(
                chunk_id=row["clause_id"],
                text=row["text"],
                document_id=row["document_id"],
                section=row.get("section") or "",
                metadata=row.get("metadata") or {},
            )
            sim = float(row.get("similarity") or 0.0)
            # Bound to schema expectation [0,1]
            sim = max(0.0, min(1.0, sim))
            results.append((chunk, sim))

        logger.info(f"pgvector search returned {len(results)} results")
        return results
