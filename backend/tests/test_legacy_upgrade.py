from pathlib import Path

import psycopg2
import pytest

from scripts import check_integrity, migrate, reingest
from src import db
from src.ingestion.pipeline import IngestionPipeline
from tests.fakes import FakeEmbedder

pytestmark = pytest.mark.db

ROOT = Path(__file__).resolve().parent.parent
LEGACY = (ROOT / "tests/fixtures/legacy_schema.sql").read_text()


def _execute(url, sql):
    conn = psycopg2.connect(url)
    conn.autocommit = True  # the upgrade script manages its own transaction
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


@pytest.fixture
def legacy_db(empty_db_url, isolated_settings):
    _execute(empty_db_url, LEGACY)
    migrate.run(empty_db_url)
    isolated_settings.database_url = empty_db_url
    isolated_settings.vector_store_type = "pgvector"
    db.reset_pool()
    return empty_db_url


def test_migrating_the_legacy_schema_gives_a_working_database(legacy_db):
    pipeline = IngestionPipeline(lazy_embedder=True, create_vector_store=False)
    pipeline.embedder = FakeEmbedder()
    assert reingest.reingest_pgvector(pipeline, reingest.SAMPLE_DIR)["sample_documents"] == 5
    assert check_integrity.check()[0] == []
    db.ensure_index_meta(pipeline.embedder.identity, 384)
    assert _execute(legacy_db, "select count(*) from pg_indexes where indexname = 'idx_chunks_embedding_ivfflat'") == [(0,)]


def test_dimension_migration_refuses_while_chunks_hold_data(empty_db_url):
    _execute(empty_db_url, LEGACY)
    _execute(empty_db_url, "insert into documents (document_id, filename, storage_path) values ('d', 'd.txt', 'k')")
    _execute(empty_db_url, "insert into chunks (document_id, clause_id, text, embedding) "
                           "values ('d', 'c', 't', array_fill(1::real, array[384])::vector)")
    with pytest.raises(migrate.MigrationError, match="--allow-destructive"):
        migrate.run(empty_db_url)
    with pytest.raises(psycopg2.errors.RaiseException, match="not empty"):
        migrate.run(empty_db_url, allow_destructive=True)
    assert _execute(empty_db_url, "select count(*) from chunks") == [(1,)]


def test_rls_blocks_a_non_owner_role(legacy_db):
    role = "veritas_test_anon"
    _execute(legacy_db, "insert into documents (document_id, filename, storage_path) values ('d', 'd.txt', 'k')")
    _execute(legacy_db, f"drop role if exists {role}; create role {role}; grant select on documents to {role}")
    try:
        assert _execute(legacy_db, f"set role {role}; select count(*) from documents") == [(0,)]
        assert _execute(legacy_db, "select count(*) from documents") == [(1,)]
    finally:
        _execute(legacy_db, f"revoke all on documents from {role}; drop role {role}")


def test_document_queries_work_on_the_legacy_schema(legacy_db):
    """The live database's primary key is `id`, not `document_id`, unlike a fresh install."""
    row = {"clause_id": "c", "section": "s", "text": "t", "metadata": {}, "embedding": [1.0] * 384}
    identity = FakeEmbedder().identity
    for _ in range(2):  # second pass exercises the upsert path
        db.replace_document_chunks("d", "d.txt", "CA", None, [row], embedding_model=identity)
    assert [(d["document_id"], d["filename"], d["chunk_count"]) for d in db.list_documents_with_chunk_counts()] == [("d", "d.txt", 1)]
    assert db.get_document_record("d")["jurisdiction"] == "CA"
    assert db.delete_document_records("d") == 1
