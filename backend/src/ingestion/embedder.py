"""
Embedding Generator - text to vectors, with a selectable provider.

- fastembed (default): local ONNX inference on CPU, no API key, document text stays on the machine.
- openai (optional): OpenAI Embeddings API, truncated to EMBEDDING_DIM so it fits the same schema.

embed_texts() is for PASSAGES (stored documents); embed_text() is for a search QUERY.
Both are blocking, CPU- or network-bound calls: never call them directly on the event loop.

`identity` ("provider:model") is stored with every index so vectors from different models are never mixed.
"""

from __future__ import annotations

import threading
from typing import List

import numpy as np
from loguru import logger

# BGE v1.5 English: instruction goes on queries only; FastEmbed does not add it for this model.
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
OPENAI_MAX_INPUT_TOKENS = 8191

# One loaded model per process, shared by every EmbeddingGenerator.
_models: dict = {}
_models_lock = threading.Lock()


class EmbeddingInputTooLong(ValueError):
    """The text exceeds the model's input limit and would be silently truncated."""


def _load_fastembed(model_name: str, cache_dir: str):
    """Return (model, untruncated tokenizer, max input tokens), loading at most once per process."""
    key = (model_name, cache_dir)
    with _models_lock:
        if key not in _models:
            from fastembed import TextEmbedding
            from tokenizers import Tokenizer

            try:  # cache hit: no network at all
                model = TextEmbedding(model_name=model_name, cache_dir=cache_dir, local_files_only=True)
            except Exception:
                logger.info(f"Embedding model not cached; downloading {model_name} into {cache_dir}")
                model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)
            tokenizer = model.model.tokenizer
            max_tokens = tokenizer.truncation["max_length"]
            counter = Tokenizer.from_str(tokenizer.to_str())
            counter.no_truncation()
            counter.no_padding()
            _models[key] = (model, counter, max_tokens)
            logger.success(f"Loaded {model_name} (max {max_tokens} tokens) from {cache_dir}")
        return _models[key]


class EmbeddingGenerator:
    def __init__(
        self,
        model_name: str | None = None,
        lazy_load: bool = False,
        embedding_dim: int | None = None,
        provider: str | None = None,
    ):
        """
        Args:
            model_name:    defaults to settings (per-provider default when EMBEDDING_MODEL is unset).
            lazy_load:     kept for API compatibility; the model always loads on first use.
            embedding_dim: expected vector size; real output is checked against it.
            provider:      "fastembed" or "openai"; defaults to settings.
        """
        from ..utils.config import get_settings

        settings = get_settings()
        self.provider = provider or settings.embedding_provider
        self.model_name = model_name or settings.resolved_embedding_model(self.provider)
        self.embedding_dim = embedding_dim or settings.embedding_dim
        self.batch_size = settings.embedding_batch_size
        self.cache_dir = settings.resolved_embedding_cache_dir()
        self._client = None  # OpenAI client

    @property
    def identity(self) -> str:
        return f"{self.provider}:{self.model_name}"

    def _ensure_model_loaded(self):
        if self.provider == "fastembed":
            return _load_fastembed(self.model_name, self.cache_dir)
        if self._client is None:
            from openai import OpenAI

            from ..utils.config import get_settings

            # Settings doesn't export .env into os.environ, so the key must be passed explicitly.
            self._client = OpenAI(api_key=get_settings().openai_api_key)
        return self._client

    # ---------- input limits ----------

    def fits(self, text: str, prefix: str = "") -> bool:
        """True if the text can be embedded without truncation."""
        if self.provider == "fastembed":
            _, counter, max_tokens = self._ensure_model_loaded()
            return len(counter.encode(prefix + text).ids) <= max_tokens
        # shortcut: byte length over-counts OpenAI tokens; add tiktoken if long OpenAI chunks are ever needed
        return len((prefix + text).encode()) <= OPENAI_MAX_INPUT_TOKENS

    def _query_prefix(self) -> str:
        is_bge_en = self.provider == "fastembed" and self.model_name.startswith("BAAI/bge-") and "-en" in self.model_name
        return BGE_QUERY_PREFIX if is_bge_en else ""

    def _require_fits(self, texts: List[str], prefix: str = "") -> None:
        for i, text in enumerate(texts):
            if not self.fits(text, prefix):
                raise EmbeddingInputTooLong(
                    f"Input {i} ({len(text)} characters) exceeds the input limit of {self.identity}"
                )

    # ---------- embedding ----------

    def _encode(self, texts: List[str], batch_size: int) -> np.ndarray:
        if self.provider == "fastembed":
            model, _, _ = self._ensure_model_loaded()
            vectors = list(model.embed(texts, batch_size=batch_size))
        else:
            client = self._ensure_model_loaded()
            vectors = []
            for i in range(0, len(texts), batch_size):
                batch = [t.replace("\n", " ") for t in texts[i : i + batch_size]]
                response = client.embeddings.create(input=batch, model=self.model_name, dimensions=self.embedding_dim)
                vectors.extend(item.embedding for item in response.data)

        result = np.asarray(vectors, dtype=np.float32)
        self._check_dim(result.shape[1])
        norms = np.linalg.norm(result, axis=1, keepdims=True)
        return result / np.maximum(norms, 1e-10)  # unit length, for cosine similarity

    def embed_texts(self, texts: List[str], batch_size: int | None = None) -> np.ndarray:
        """Embed passages in batches. Returns L2-normalised (len(texts), dim)."""
        if not texts:
            return np.array([])
        self._require_fits(texts)
        logger.info(f"Embedding {len(texts)} passages with {self.identity}")
        return self._encode(texts, batch_size or self.batch_size)

    def embed_text(self, text: str) -> np.ndarray:
        """Embed a search query. Returns an L2-normalised (dim,) vector."""
        prefix = self._query_prefix()
        self._require_fits([text], prefix)
        return self._encode([prefix + text], 1)[0]

    def _check_dim(self, actual: int) -> None:
        """Fail loudly if the model's real output size differs from EMBEDDING_DIM."""
        if actual != self.embedding_dim:
            raise ValueError(
                f"Embedding model '{self.model_name}' returned {actual}-dim vectors but "
                f"EMBEDDING_DIM={self.embedding_dim}. Fix EMBEDDING_DIM (and re-ingest) to match the model."
            )

    def get_embedding_dimension(self) -> int:
        """Return the configured dimension without loading the model."""
        return self.embedding_dim
