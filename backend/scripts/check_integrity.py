"""
Consistency checks for the pgvector database. Exit code 1 if any problem is found.

Checks: index_meta present and matching settings, column/row vector dims agree,
no orphan chunks, no NULL embeddings, documents without chunks (warning only).
Ownership consistency (owner_id / is_public) is added with M1.

Usage (from backend/):  python -m scripts.check_integrity
"""

from __future__ import annotations

import sys
from typing import List, Tuple

from src import db
from src.utils.config import get_settings


def check() -> Tuple[List[str], List[str]]:
    settings = get_settings()
    problems, warnings = [], []
    with db.connection() as conn, conn.cursor() as cur:
        col_dim = db._embedding_column_dim(cur)
        cur.execute("select embedding_model, embedding_dim from index_meta where id = 1")
        meta = cur.fetchone()
        if meta is None:
            problems.append("index_meta row missing (run scripts.reingest)")
        else:
            if meta != (settings.embedding_identity, settings.embedding_dim):
                problems.append(f"index_meta {meta} != settings ({settings.embedding_identity}, {settings.embedding_dim})")
            if meta[1] != col_dim:
                problems.append(f"index_meta dim {meta[1]} != chunks.embedding column dim {col_dim}")
        cur.execute("select vector_dims(embedding), count(*) from chunks where embedding is not null group by 1")
        for dim, n in cur.fetchall():
            if dim != col_dim:
                problems.append(f"{n} chunk(s) have {dim}-dim vectors, column is {col_dim}")
        cur.execute("select count(*) from chunks c left join documents d using (document_id) where d.document_id is null")
        if (n := cur.fetchone()[0]):
            problems.append(f"{n} orphan chunk(s) without a documents row")
        cur.execute("select count(*) from chunks where embedding is null")
        if (n := cur.fetchone()[0]):
            problems.append(f"{n} chunk(s) with NULL embedding")
        cur.execute("select document_id from documents d where not exists (select 1 from chunks c where c.document_id = d.document_id)")
        warnings += [f"document {r[0]} has no chunks" for r in cur.fetchall()]
    return problems, warnings


def main() -> int:
    problems, warnings = check()
    for w in warnings:
        print(f"WARN  {w}")
    for p in problems:
        print(f"FAIL  {p}")
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
