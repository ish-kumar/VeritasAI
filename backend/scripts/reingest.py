"""
Rebuild all vectors with the configured EMBEDDING_MODEL / EMBEDDING_DIM.

- Re-embeds every chunk already stored (from its stored text), so user uploads survive a model change.
- (Re)ingests the bundled sample corpus in backend/test_data/ (document_id = file stem).
- Records the model/dimension as index metadata.

pgvector: all embeddings are computed first, then written in ONE transaction.
          The chunks.embedding column must already have the right size (see db/migrations).
FAISS:    the existing ./vector_store directory is renamed to vector_store.bak-<timestamp>, never deleted.

Usage (from backend/):
    python -m scripts.reingest
    python -m scripts.reingest --confirm-host db.example.supabase.co   # non-local database
"""

from __future__ import annotations

import argparse
import pickle
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from loguru import logger

from scripts.migrate import MigrationError, check_host
from src import db
from src.ingestion.chunker import DocumentChunk
from src.ingestion.pipeline import IngestionPipeline
from src.retrieval.vector_store import FAISSVectorStore
from src.utils.config import get_settings

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "test_data"
SUPPORTED = {".txt", ".pdf", ".docx"}


def chunk_sample_corpus(pipeline: IngestionPipeline, sample_dir: Path) -> dict[str, tuple[str, List[DocumentChunk]]]:
    """{document_id: (filename, chunks)} for every supported file in sample_dir."""
    out = {}
    for path in sorted(p for p in sample_dir.iterdir() if p.suffix.lower() in SUPPORTED):
        parsed = pipeline.parser.parse_file(path)
        metadata = {**parsed.metadata, **IngestionPipeline._extract_metadata_from_filename(path.name)}
        out[path.stem] = (path.name, pipeline.chunker.chunk_document(text=parsed.text, document_id=path.stem, metadata=metadata))
    return out


def reingest_pgvector(pipeline: IngestionPipeline, sample_dir: Path) -> dict:
    embedder = pipeline.embedder
    samples = chunk_sample_corpus(pipeline, sample_dir)

    with db.connection() as conn, conn.cursor() as cur:
        col_dim = db._embedding_column_dim(cur)
        if col_dim != embedder.embedding_dim:
            raise SystemExit(
                f"chunks.embedding is vector({col_dim}) but EMBEDDING_DIM={embedder.embedding_dim}. "
                "Apply a dimension-change migration first."
            )
        cur.execute("select id, text from chunks where document_id <> all(%s)", (list(samples),))
        existing = cur.fetchall()

    # embed everything before touching the database
    existing_vecs = embedder.embed_texts([t for _, t in existing]) if existing else []
    sample_vecs = {doc: embedder.embed_texts([c.text for c in chunks]) for doc, (_, chunks) in samples.items() if chunks}

    with db.connection() as conn, conn.cursor() as cur:
        # block writers while swapping vectors, and abort if rows arrived while we were embedding
        cur.execute("lock table chunks in exclusive mode")
        cur.execute(
            "select count(*) from chunks where document_id <> all(%s) and not (id::text = any(%s))",
            (list(samples), [str(i) for i, _ in existing]),
        )
        if cur.fetchone()[0]:
            raise SystemExit("Documents were uploaded during re-ingestion; nothing changed. Run it again.")
        for (chunk_id, _), vec in zip(existing, existing_vecs):
            cur.execute("update chunks set embedding = %s::vector where id = %s", (db.vector_literal(vec), chunk_id))
        for doc_id, (filename, chunks) in samples.items():
            rows = [
                {"clause_id": c.chunk_id, "section": c.section, "text": c.text, "metadata": c.metadata,
                 "embedding": v.tolist()}
                for c, v in zip(chunks, sample_vecs.get(doc_id, []))
            ]
            jurisdiction = chunks[0].metadata.get("jurisdiction") if chunks else None
            db.replace_document_chunks_cur(cur, doc_id, filename, jurisdiction, None, rows)
        db.set_index_meta(embedder.identity, embedder.embedding_dim, cur=cur)
    return {"reembedded_existing": len(existing), "sample_documents": len(samples)}


def reingest_faiss(pipeline: IngestionPipeline, sample_dir: Path, index_dir: Path) -> dict:
    embedder = pipeline.embedder
    samples = chunk_sample_corpus(pipeline, sample_dir)
    kept: List[DocumentChunk] = []
    if (index_dir / "chunks.pkl").exists():
        with open(index_dir / "chunks.pkl", "rb") as f:  # local file written by this app
            kept = [c for c in pickle.load(f) if c.document_id not in samples]
    all_chunks = kept + [c for _, chunks in samples.values() for c in chunks]

    store = FAISSVectorStore(embedding_dim=embedder.embedding_dim, embedding_model=embedder.identity)
    if all_chunks:
        store.add_chunks(all_chunks, embedder.embed_texts([c.text for c in all_chunks]))
    if index_dir.exists():
        backup = index_dir.with_name(f"{index_dir.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
        index_dir.rename(backup)
        logger.info(f"Previous index moved to {backup}")
    store.save(index_dir)
    return {"reembedded_existing": len(kept), "sample_documents": len(samples)}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--confirm-host", default=None)
    parser.add_argument("--sample-dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--faiss-dir", type=Path, default=Path("./vector_store"))
    args = parser.parse_args(argv)

    settings = get_settings()
    pipeline = IngestionPipeline(lazy_embedder=True, create_vector_store=False)
    if settings.vector_store_type == "pgvector":
        try:
            check_host(db.get_database_url(), args.confirm_host)
        except MigrationError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        result = reingest_pgvector(pipeline, args.sample_dir)
    else:
        result = reingest_faiss(pipeline, args.sample_dir, args.faiss_dir)
    print(f"Re-ingest complete ({settings.vector_store_type}, {pipeline.embedder.identity}): {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
