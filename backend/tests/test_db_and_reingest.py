import numpy as np
import pytest

from scripts import check_integrity, reingest
from src import db
from src.index_meta import IndexCompatibilityError
from src.ingestion.pipeline import IngestionPipeline
from src.retrieval.pgvector_store import PGVectorStore
from tests.fakes import FakeEmbedder

pytestmark = pytest.mark.db


def _pipeline():
    p = IngestionPipeline(lazy_embedder=True, create_vector_store=False)
    p.embedder = FakeEmbedder()
    return p


def _row(clause_id, text):
    return {"clause_id": clause_id, "section": "s", "text": text, "metadata": {"jurisdiction": "CA"},
            "embedding": FakeEmbedder().embed_text(text).tolist()}


MODEL = "fastembed:BAAI/bge-small-en-v1.5"


def _store(doc_id, filename, rows, jurisdiction=None, model=MODEL):
    db.replace_document_chunks(doc_id, filename, jurisdiction, None, rows, embedding_model=model)


def test_replace_list_delete_document(migrated_db):
    _store("doc1", "doc1.txt", [_row("a", "alpha"), _row("b", "beta")], "CA")
    _store("doc1", "doc1.txt", [_row("a", "alpha")], "CA")  # replace, not append
    assert [(d["document_id"], d["chunk_count"]) for d in db.list_documents_with_chunk_counts()] == [("doc1", 1)]
    assert db.get_document_record("doc1")["filename"] == "doc1.txt"
    assert db.delete_document_records("doc1") == 1
    assert db.get_document_record("doc1") is None


def test_ensure_index_meta_stamps_empty_db_then_enforces(migrated_db):
    db.ensure_index_meta(MODEL, 384)
    db.ensure_index_meta(MODEL, 384)  # idempotent
    with pytest.raises(IndexCompatibilityError, match="all-MiniLM"):
        db.ensure_index_meta("fastembed:all-MiniLM-L6-v2", 384)  # same size, different model
    with pytest.raises(IndexCompatibilityError, match=r"vector\(384\).*EMBEDDING_DIM=1536"):
        db.ensure_index_meta("openai:text-embedding-3-small", 1536)


def test_write_with_a_different_model_is_rejected_and_changes_nothing(migrated_db):
    _store("doc1", "doc1.txt", [_row("a", "alpha")])
    with pytest.raises(IndexCompatibilityError, match="openai:text-embedding-3-small"):
        _store("doc2", "doc2.txt", [_row("b", "beta")], model="openai:text-embedding-3-small")
    assert db.get_document_record("doc2") is None


def _insert_unlabelled(url):
    import psycopg2

    with psycopg2.connect(url) as c, c.cursor() as cur:
        cur.execute("insert into documents (document_id, filename) values ('old', 'old.txt')")
        cur.execute(
            "insert into chunks (document_id, clause_id, text, embedding) "
            "values ('old', 'c', 't', array_fill(1::real, array[384])::vector)"
        )


def test_unlabelled_existing_vectors_are_rejected(migrated_db):
    _insert_unlabelled(migrated_db)
    with pytest.raises(IndexCompatibilityError, match="no embedding metadata"):
        db.ensure_index_meta(MODEL, 384)
    with pytest.raises(IndexCompatibilityError, match="no embedding metadata"):
        _store("doc2", "doc2.txt", [_row("b", "beta")])


def test_reingest_pgvector_keeps_uploads_and_passes_integrity(migrated_db):
    _store("private_upload", "mine.txt", [_row("p1", "my private clause")])
    result = reingest.reingest_pgvector(_pipeline(), reingest.SAMPLE_DIR)
    assert result == {"reembedded_existing": 1, "sample_documents": 5}
    ids = {d["document_id"] for d in db.list_documents_with_chunk_counts()}
    assert "private_upload" in ids and "sample_nda" in ids
    assert check_integrity.check()[0] == []
    db.ensure_index_meta(MODEL, 384)  # startup check now passes

    # retrieval round-trip: a chunk's own text is its nearest neighbour
    chunk, score = PGVectorStore().search(FakeEmbedder().embed_text("my private clause"), top_k=1)[0]
    assert chunk.document_id == "private_upload" and score == pytest.approx(1.0, abs=1e-4)


def test_integrity_check_reports_missing_meta(migrated_db):
    _insert_unlabelled(migrated_db)
    problems, _ = check_integrity.check()
    assert any("index_meta row missing" in p for p in problems)


def test_reingest_faiss_backs_up_previous_index(tmp_path, isolated_settings):
    index_dir = tmp_path / "vector_store"
    reingest.reingest_faiss(_pipeline(), reingest.SAMPLE_DIR, index_dir)
    result = reingest.reingest_faiss(_pipeline(), reingest.SAMPLE_DIR, index_dir)
    assert result["sample_documents"] == 5
    assert len(list(tmp_path.glob("vector_store.bak-*"))) == 1
    loaded = IngestionPipeline.load_index(index_dir)
    assert loaded.vector_store.index.ntotal > 0
    assert np.isclose(loaded.vector_store.index.ntotal, len(loaded.vector_store.chunks))
