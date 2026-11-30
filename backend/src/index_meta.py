"""
Index metadata: records which embedding model/dimension built a vector index,
so a mismatched index fails fast at startup instead of returning garbage.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

META_FILENAME = "index_meta.json"
REINGEST_HINT = "Re-ingest the corpus: `python -m scripts.reingest` (from backend/)."


class IndexCompatibilityError(RuntimeError):
    """The stored index was built with a different embedding model or dimension."""


def check_index_compatible(stored: Optional[Dict[str, Any]], model: str, dim: int, where: str) -> None:
    if not stored:
        raise IndexCompatibilityError(
            f"{where} has no embedding metadata (built before index metadata existed), "
            f"so compatibility with {model} ({dim}-dim) cannot be confirmed. {REINGEST_HINT}"
        )
    s_model, s_dim = stored.get("embedding_model"), stored.get("embedding_dim")
    if s_dim != dim or s_model != model:
        raise IndexCompatibilityError(
            f"{where} was built with {s_model} ({s_dim}-dim) but the app is configured for "
            f"{model} ({dim}-dim) via EMBEDDING_MODEL/EMBEDDING_DIM. {REINGEST_HINT}"
        )


def write_meta_file(directory: Path, model: Optional[str], dim: int, ntotal: int) -> None:
    meta = {
        "embedding_model": model,
        "embedding_dim": dim,
        "ntotal": ntotal,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (Path(directory) / META_FILENAME).write_text(json.dumps(meta, indent=2))


def read_meta_file(directory: Path) -> Optional[Dict[str, Any]]:
    path = Path(directory) / META_FILENAME
    return json.loads(path.read_text()) if path.exists() else None
