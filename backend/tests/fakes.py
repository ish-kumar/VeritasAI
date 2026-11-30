"""Test doubles. Never imported by application code."""

import hashlib
from types import SimpleNamespace

import numpy as np


class FakeEmbedder:
    """Deterministic, offline embedder: same text -> same unit vector."""

    def __init__(self, dim: int = 384, identity: str = "fastembed:BAAI/bge-small-en-v1.5"):
        self.embedding_dim = dim
        self.identity = identity
        self.model_name = identity.split(":", 1)[1]

    def fits(self, text: str) -> bool:
        return len(text) <= 2000

    def _ensure_model_loaded(self):
        pass

    def get_embedding_dimension(self) -> int:
        return self.embedding_dim

    def embed_text(self, text: str) -> np.ndarray:
        seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "little")
        v = np.random.default_rng(seed).standard_normal(self.embedding_dim).astype(np.float32)
        return v / np.linalg.norm(v)

    def embed_texts(self, texts, batch_size: int = 100) -> np.ndarray:
        return np.stack([self.embed_text(t) for t in texts]) if texts else np.array([])


class FakeOpenAIClient:
    """Mimics openai.OpenAI().embeddings.create, returning vectors of a fixed length."""

    def __init__(self, dim: int):
        self.calls = 0
        self.embeddings = SimpleNamespace(create=self._create)
        self._dim = dim

    def _create(self, input, model, dimensions):
        self.calls += 1
        self.dimensions = dimensions
        return SimpleNamespace(data=[SimpleNamespace(embedding=[1.0] * self._dim) for _ in input])
