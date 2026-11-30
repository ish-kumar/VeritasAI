import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.graph import END, StateGraph

from src.agents.retriever import initialize_vector_store, retrieve_clauses_node
from src.api.main import create_app
from src.api.routes import documents, stats
from src.ingestion.embedder import EmbeddingGenerator
from src.ingestion.pipeline import IngestionPipeline
from src.schemas.query import Query, QueryType
from src.schemas.state import GraphState
from src.storage import LocalStorage, get_storage
from src.utils.config import validate_runtime_env
from tests.fakes import FakeEmbedder


@pytest.fixture
def no_env(monkeypatch, isolated_settings):
    for name in ("openai_api_key", "groq_api_key", "anthropic_api_key", "database_url", "supabase_db_url",
                 "supabase_url", "supabase_service_role_key", "storage_backend"):
        setattr(isolated_settings, name, None)
    return isolated_settings


def test_validation_lists_every_missing_variable(no_env):
    no_env.vector_store_type = "pgvector"
    no_env.embedding_provider = "openai"
    with pytest.raises(ValueError) as e:
        validate_runtime_env(no_env)
    for name in ("GROQ_API_KEY", "OPENAI_API_KEY", "DATABASE_URL"):
        assert name in str(e.value)


def test_default_embeddings_need_no_openai_key(no_env):
    no_env.groq_api_key = "x"
    no_env.vector_store_type = "faiss"
    validate_runtime_env(no_env)


def test_validation_rejects_openai_model_name_with_fastembed(no_env):
    no_env.embedding_model = "text-embedding-3-small"
    with pytest.raises(ValueError, match="EMBEDDING_PROVIDER=openai"):
        validate_runtime_env(no_env)


def test_openai_embedder_passes_key_from_settings(no_env, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    no_env.openai_api_key = "key-from-dotenv"
    assert EmbeddingGenerator(provider="openai")._ensure_model_loaded().api_key == "key-from-dotenv"


class _ThreadSpyEmbedder(FakeEmbedder):
    def __init__(self):
        super().__init__()
        self.threads = set()

    def embed_texts(self, texts, batch_size=100):
        self.threads.add(threading.get_ident())
        return super().embed_texts(texts)

    def embed_text(self, text):
        self.threads.add(threading.get_ident())
        return super().embed_text(text)


async def test_upload_and_retrieval_embed_off_the_event_loop(isolated_settings, tmp_path, monkeypatch):
    isolated_settings.vector_store_type = "faiss"
    monkeypatch.chdir(tmp_path)
    pipeline = IngestionPipeline(lazy_embedder=True)
    pipeline.embedder = spy = _ThreadSpyEmbedder()
    documents.set_pipeline(pipeline)
    loop_thread = threading.get_ident()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://t") as client:
            r = await client.post("/api/documents/upload", files={"file": ("a.txt", b"1. Term. Two years.", "text/plain")})
        assert r.status_code == 200, r.text
        assert spy.threads and loop_thread not in spy.threads

        # the real retriever node, run the way the app runs the graph (ainvoke)
        spy.threads.clear()
        initialize_vector_store(pipeline.vector_store, spy)
        graph = StateGraph(GraphState)
        graph.add_node("retrieve", retrieve_clauses_node)
        graph.set_entry_point("retrieve")
        graph.add_edge("retrieve", END)
        await graph.compile().ainvoke(GraphState(query=Query(text="How long is the term?", query_type=QueryType.FACTUAL)))
        assert spy.threads and loop_thread not in spy.threads
    finally:
        documents.set_pipeline(None)
        initialize_vector_store(None, None)


def test_storage_defaults_to_local_without_supabase_credentials(no_env, tmp_path):
    no_env.local_storage_dir = str(tmp_path)
    assert isinstance(get_storage(), LocalStorage)


@pytest.mark.db
def test_upload_list_stats_delete_through_api(migrated_db, isolated_settings, tmp_path, monkeypatch):
    isolated_settings.storage_backend = "local"
    isolated_settings.local_storage_dir = str(tmp_path / "originals")
    monkeypatch.chdir(tmp_path)  # upload route writes ./temp_uploads
    pipeline = IngestionPipeline(lazy_embedder=True, create_vector_store=False)
    pipeline.embedder = FakeEmbedder()
    documents.set_pipeline(pipeline)
    stats.set_pipeline(pipeline)
    client = TestClient(create_app())
    text = "1. Term. This agreement lasts two years.\n\n2. Notice. Either party may terminate with 30 days notice."

    up = client.post("/api/documents/upload", files={"file": ("lease.txt", text.encode(), "text/plain")})
    assert up.status_code == 200, up.text
    assert up.json()["chunks_created"] >= 1
    assert client.get("/api/documents/").json()["documents"][0]["document_id"] == "lease"
    assert client.get("/api/stats/").json()["total_chunks"] == up.json()["chunks_created"]
    assert len(list((tmp_path / "originals").iterdir())) == 1

    assert client.delete("/api/documents/lease").status_code == 200
    assert client.get("/api/documents/").json()["total_documents"] == 0
    assert list((tmp_path / "originals").iterdir()) == []
    assert client.delete("/api/documents/lease").status_code == 404
    documents.set_pipeline(None)
    stats.set_pipeline(None)


@pytest.mark.parametrize("keep_other", [True, False])
def test_faiss_index_stays_loadable_after_delete(keep_other, isolated_settings, tmp_path):
    isolated_settings.vector_store_type = "faiss"
    pipeline = IngestionPipeline(lazy_embedder=True)
    pipeline.embedder = FakeEmbedder()
    for name in ["gone", "kept"] if keep_other else ["gone"]:
        f = tmp_path / f"{name}.txt"
        f.write_text("1. Term. This agreement lasts two years.\n\n2. Notice. Thirty days notice is required.")
        pipeline.ingest_document(f, document_id=name)
    documents.set_pipeline(pipeline)
    try:
        assert TestClient(create_app()).delete("/api/documents/gone").status_code == 200
        pipeline.save_index(tmp_path / "idx")
        IngestionPipeline.load_index(tmp_path / "idx")  # must not raise IndexCompatibilityError
    finally:
        documents.set_pipeline(None)
