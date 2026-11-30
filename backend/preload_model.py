"""Download the local embedding model at build time so the first request does not pay for it."""

from src.ingestion.embedder import EmbeddingGenerator

generator = EmbeddingGenerator()
if generator.provider == "fastembed":
    generator._ensure_model_loaded()
print(f"Embedding backend ready: {generator.identity}")
