"""
Postgres access for pgvector mode (single access path: psycopg2 + a small pool).

Repository functions keep the names of the former supabase-py helpers so routes change minimally.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from loguru import logger
from psycopg2.extras import Json, RealDictCursor, execute_values
from psycopg2.pool import ThreadedConnectionPool

from .index_meta import IndexCompatibilityError, check_index_compatible
from .utils.config import get_settings

_pool: Optional[ThreadedConnectionPool] = None


def get_database_url() -> str:
    settings = get_settings()
    url = settings.database_url or settings.supabase_db_url
    if not url:
        raise ValueError("DATABASE_URL (or legacy SUPABASE_DB_URL) is required for pgvector mode.")
    return url


@contextmanager
def connection() -> Iterator[Any]:
    """Pooled connection; commits on success, rolls back on error."""
    global _pool
    if _pool is None:
        # shortcut: pool sized for one process; revisit with real concurrency numbers (M6 load test)
        _pool = ThreadedConnectionPool(1, 5, get_database_url(), connect_timeout=10)
    conn = _pool.getconn()
    try:
        with conn:
            yield conn
    finally:
        _pool.putconn(conn)


def reset_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.closeall()
        _pool = None


def vector_literal(values) -> str:
    """pgvector text input format: [0.1,0.2,...]"""
    return "[" + ",".join(str(float(x)) for x in values) + "]"


# ---------- documents / chunks ----------

def replace_document_chunks(
    document_id: str,
    filename: str,
    jurisdiction: Optional[str],
    storage_path: Optional[str],
    rows: List[Dict[str, Any]],
    *,
    embedding_model: str,
) -> None:
    """Upsert the document row and atomically replace all of its chunks."""
    with connection() as conn, conn.cursor() as cur:
        if rows:
            # lock first, then check: a concurrent re-ingest with another model can't slip in between
            cur.execute("lock table chunks in row exclusive mode")
            _ensure_index_meta_cur(cur, embedding_model, len(rows[0]["embedding"]))
        replace_document_chunks_cur(cur, document_id, filename, jurisdiction, storage_path, rows)


def replace_document_chunks_cur(cur, document_id, filename, jurisdiction, storage_path, rows) -> None:
    """Same as replace_document_chunks, inside the caller's transaction."""
    cur.execute(
        """
        insert into documents (document_id, filename, jurisdiction, storage_path)
        values (%s, %s, %s, %s)
        on conflict (document_id) do update
          set filename = excluded.filename,
              jurisdiction = excluded.jurisdiction,
              storage_path = excluded.storage_path
        """,
        (document_id, filename, jurisdiction, storage_path),
    )
    cur.execute("delete from chunks where document_id = %s", (document_id,))
    if rows:
        execute_values(
            cur,
            "insert into chunks (document_id, clause_id, section, text, metadata, embedding) values %s",
            [
                (document_id, r["clause_id"], r.get("section"), r["text"], Json(r.get("metadata") or {}),
                 vector_literal(r["embedding"]))
                for r in rows
            ],
            template="(%s, %s, %s, %s, %s, %s::vector)",
        )


def list_documents_with_chunk_counts() -> List[Dict[str, Any]]:
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            select d.document_id, d.filename, d.jurisdiction, d.storage_path, count(c.id) as chunk_count
            from documents d left join chunks c on c.document_id = d.document_id
            group by d.document_id, d.filename, d.jurisdiction, d.storage_path, d.created_at
            order by d.created_at desc
            """
        )
        rows = cur.fetchall()
    return [
        {
            "document_id": r["document_id"],
            "filename": r["filename"],
            "chunk_count": int(r["chunk_count"]),
            "jurisdiction": r["jurisdiction"] or "Unknown",
            "doc_type": "Unknown",
            "storage_path": r["storage_path"],
        }
        for r in rows
    ]


def get_document_record(document_id: str) -> Optional[Dict[str, Any]]:
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("select * from documents where document_id = %s", (document_id,))
        return cur.fetchone()


def delete_document_records(document_id: str) -> int:
    """Delete a document and its chunks in one transaction; return deleted chunk count."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("delete from chunks where document_id = %s", (document_id,))
        deleted = cur.rowcount
        cur.execute("delete from documents where document_id = %s", (document_id,))
        return deleted


# ---------- index metadata ----------

def _embedding_column_dim(cur) -> Optional[int]:
    # for pgvector, atttypmod is the declared dimension (-1 when undeclared)
    cur.execute(
        "select atttypmod from pg_attribute where attrelid = 'chunks'::regclass and attname = 'embedding'"
    )
    row = cur.fetchone()
    return row[0] if row and row[0] > 0 else None


def ensure_index_meta(model: str, dim: int) -> None:
    """
    Fail fast if stored vectors don't match the configured embedding identity/dimension.
    An empty, never-used database is stamped with the current settings.
    """
    with connection() as conn, conn.cursor() as cur:
        _ensure_index_meta_cur(cur, model, dim)


def _ensure_index_meta_cur(cur, model: str, dim: int) -> None:
    col_dim = _embedding_column_dim(cur)
    if col_dim != dim:
        raise IndexCompatibilityError(
            f"chunks.embedding is vector({col_dim}) but EMBEDDING_DIM={dim}. "
            "Run `python -m scripts.migrate`; a dimension change needs a destructive migration, then re-ingestion."
        )
    cur.execute("select embedding_model, embedding_dim from index_meta where id = 1")
    row = cur.fetchone()
    if row is None:
        cur.execute("select exists (select 1 from chunks)")
        if cur.fetchone()[0]:
            check_index_compatible(None, model, dim, "pgvector database")  # raises: unknown provenance
        set_index_meta(model, dim, cur=cur)
        logger.info(f"Stamped empty database with index_meta {model} ({dim}-dim)")
        return
    check_index_compatible({"embedding_model": row[0], "embedding_dim": row[1]}, model, dim, "pgvector database")


def set_index_meta(model: str, dim: int, cur=None) -> None:
    sql = """
        insert into index_meta (id, embedding_model, embedding_dim) values (1, %s, %s)
        on conflict (id) do update
          set embedding_model = excluded.embedding_model, embedding_dim = excluded.embedding_dim, updated_at = now()
    """
    if cur is not None:
        cur.execute(sql, (model, dim))
        return
    with connection() as conn, conn.cursor() as c:
        c.execute(sql, (model, dim))
