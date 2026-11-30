"""
Measure the configured embedding model: load time, cache size, memory, latency.

Run in a fresh process (from backend/):  python -m scripts.benchmark_embeddings
Passages are the chunks of backend/test_data/ repeated up to --passages.
"""

from __future__ import annotations

import argparse
import os
import platform
import statistics
import subprocess
import time
from pathlib import Path

from scripts.reingest import SAMPLE_DIR, chunk_sample_corpus
from src.ingestion.pipeline import IngestionPipeline
from src.utils.config import get_settings


def rss_mb() -> float:
    """Current resident memory of this process."""
    if Path("/proc/self/status").exists():
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())])) / 1024


def dir_mb(path: str) -> float:
    # symlinks (Hugging Face snapshots) are skipped so blobs are counted once
    return sum(p.stat().st_size for p in Path(path).rglob("*") if p.is_file() and not p.is_symlink()) / 1e6


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--passages", type=int, default=320)
    parser.add_argument("--queries", type=int, default=50)
    args = parser.parse_args()
    settings = get_settings()

    cached = dir_mb(settings.resolved_embedding_cache_dir()) > 1
    baseline = rss_mb()
    pipeline = IngestionPipeline(lazy_embedder=True, create_vector_store=False)
    embedder = pipeline.embedder
    start = time.perf_counter()
    embedder._ensure_model_loaded()
    init_s = time.perf_counter() - start
    after_init = rss_mb()

    embedder.embed_text("warm up")
    latencies = []
    for i in range(args.queries):
        start = time.perf_counter()
        embedder.embed_text(f"What is the notice period for termination, case {i}?")
        latencies.append((time.perf_counter() - start) * 1000)

    chunks = [c.text for _, cs in chunk_sample_corpus(pipeline, SAMPLE_DIR).values() for c in cs]
    passages = (chunks * (args.passages // len(chunks) + 1))[: args.passages]
    start = time.perf_counter()
    embedder.embed_texts(passages)
    batch_s = time.perf_counter() - start

    print(f"model            {embedder.identity}")
    print(f"machine          {platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, Python {platform.python_version()}")
    print(f"cache            {'warm' if cached else 'cold (includes download)'}")
    print(f"model init       {init_s:.2f} s")
    print(f"cache size       {dir_mb(settings.resolved_embedding_cache_dir()):.1f} MB")
    print(f"RSS before init  {baseline:.0f} MB (app imports only)")
    print(f"RSS after init   {after_init:.0f} MB")
    print(f"RSS after batch  {rss_mb():.0f} MB")
    print(f"query latency    median {statistics.median(latencies):.1f} ms, p95 {sorted(latencies)[int(0.95 * len(latencies)) - 1]:.1f} ms (n={args.queries})")
    chars = sum(map(len, passages)) / len(passages)
    print(f"batch passages   {len(passages)} in {batch_s:.2f} s = {len(passages) / batch_s:.0f}/s (batch {embedder.batch_size}, mean {chars:.0f} chars, {len(chunks)} unique)")


if __name__ == "__main__":
    main()
