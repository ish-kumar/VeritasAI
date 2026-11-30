import json

import numpy as np
import pytest

from src.index_meta import META_FILENAME, IndexCompatibilityError
from src.ingestion import embedder as embedder_module
from src.ingestion.chunker import DocumentChunk, LegalChunker
from src.ingestion.embedder import BGE_QUERY_PREFIX, EmbeddingGenerator, EmbeddingInputTooLong
from src.ingestion.pipeline import IngestionPipeline
from src.retrieval.vector_store import FAISSVectorStore
from tests.fakes import FakeEmbedder, FakeOpenAIClient


def _chunk(i: int) -> DocumentChunk:
    return DocumentChunk(chunk_id=f"C{i}", text=f"clause {i}", document_id="doc", section="s", start_char=0, end_char=8)


def _saved_index(tmp_path, dim=8, model="fastembed:BAAI/bge-small-en-v1.5", write_meta=True):
    store = FAISSVectorStore(embedding_dim=dim, embedding_model=model)
    store.add_chunks([_chunk(1), _chunk(2)], FakeEmbedder(dim).embed_texts(["a", "b"]))
    store.save(tmp_path)
    if not write_meta:
        (tmp_path / META_FILENAME).unlink()
    return tmp_path


def test_default_provider_is_local_bge_small():
    e = EmbeddingGenerator()
    assert (e.identity, e.embedding_dim) == ("fastembed:BAAI/bge-small-en-v1.5", 384)


def test_openai_provider_gets_its_own_default_model(isolated_settings):
    isolated_settings.embedding_provider = "openai"
    assert EmbeddingGenerator().identity == "openai:text-embedding-3-small"
    isolated_settings.embedding_model = "text-embedding-3-large"
    assert EmbeddingGenerator().identity == "openai:text-embedding-3-large"


def test_pipeline_uses_the_configured_identity():
    pipeline = IngestionPipeline(lazy_embedder=True)
    assert pipeline.vector_store.embedding_model == "fastembed:BAAI/bge-small-en-v1.5"


def _openai_embedder(client_dim, **kwargs):
    e = EmbeddingGenerator(provider="openai", **kwargs)
    e._client = FakeOpenAIClient(dim=client_dim)
    return e


def test_embedder_rejects_wrong_output_dimension():
    e = _openai_embedder(1536)
    with pytest.raises(ValueError, match="1536-dim"):
        e.embed_texts(["hello"])
    with pytest.raises(ValueError, match="1536-dim"):
        e.embed_text("hello")


def test_openai_batches_normalises_and_requests_the_schema_dimension():
    e = _openai_embedder(4, embedding_dim=4)
    out = e.embed_texts([f"t{i}" for i in range(5)], batch_size=2)
    assert out.shape == (5, 4) and e._client.calls == 3 and e._client.dimensions == 4
    assert np.allclose(np.linalg.norm(out, axis=1), 1.0)


class _RecordingModel:
    def __init__(self):
        self.seen = []

    def embed(self, texts, batch_size):
        self.seen.append((list(texts), batch_size))
        return [np.ones(384, dtype=np.float32) for _ in texts]


class _WordCounter:
    def encode(self, text):
        return type("E", (), {"ids": text.split()})()


@pytest.fixture
def stub_fastembed(monkeypatch):
    model = _RecordingModel()
    monkeypatch.setattr(embedder_module, "_load_fastembed", lambda name, cache: (model, _WordCounter(), 20))
    return model


def test_query_gets_the_bge_instruction_and_passages_do_not(stub_fastembed):
    e = EmbeddingGenerator()
    e.embed_texts(["a clause", "another"])
    e.embed_text("notice period?")
    (passages, batch_size), (query, _) = stub_fastembed.seen
    assert passages == ["a clause", "another"] and batch_size == 8
    assert query == [BGE_QUERY_PREFIX + "notice period?"]


def test_over_long_input_raises_instead_of_truncating(stub_fastembed):
    e = EmbeddingGenerator()
    with pytest.raises(EmbeddingInputTooLong):
        e.embed_texts(["word " * 21])
    with pytest.raises(EmbeddingInputTooLong):
        e.embed_text("word " * 15)  # fits alone, not with the query instruction
    assert stub_fastembed.seen == []


def test_chunker_splits_oversized_chunks_without_losing_words():
    fits = lambda t: len(t.split()) <= 10  # noqa: E731
    text = " ".join(f"w{i}" for i in range(95))
    chunks = LegalChunker(fits=fits).chunk_document(text, "doc")
    assert all(fits(c.text) for c in chunks)
    assert " ".join(c.text for c in chunks).split() == text.split()
    assert all(text[c.start_char : c.end_char] == c.text for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)


def test_faiss_save_writes_metadata(tmp_path):
    meta = json.loads((_saved_index(tmp_path) / META_FILENAME).read_text())
    assert meta["embedding_model"] == "fastembed:BAAI/bge-small-en-v1.5"
    assert meta["embedding_dim"] == 8 and meta["ntotal"] == 2


def test_load_index_accepts_matching_index(tmp_path, isolated_settings):
    isolated_settings.embedding_dim = 8
    pipeline = IngestionPipeline.load_index(_saved_index(tmp_path))
    assert pipeline.vector_store.index.ntotal == 2


def test_load_index_rejects_dimension_mismatch(tmp_path, isolated_settings):
    isolated_settings.embedding_dim = 384
    with pytest.raises(IndexCompatibilityError, match=r"8-dim.*384-dim.*scripts\.reingest"):
        IngestionPipeline.load_index(_saved_index(tmp_path, dim=8))


def test_load_index_rejects_model_mismatch(tmp_path, isolated_settings):
    isolated_settings.embedding_dim = 8
    with pytest.raises(IndexCompatibilityError, match="all-MiniLM-L6-v2"):
        IngestionPipeline.load_index(_saved_index(tmp_path, model="all-MiniLM-L6-v2"))


def test_load_index_rejects_legacy_index_without_metadata(tmp_path, isolated_settings):
    isolated_settings.embedding_dim = 8
    with pytest.raises(IndexCompatibilityError, match="no embedding metadata"):
        IngestionPipeline.load_index(_saved_index(tmp_path, write_meta=False))
