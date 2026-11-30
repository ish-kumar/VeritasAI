"""
Storage for uploaded original files: local disk or Supabase Storage (REST via httpx).

Object keys are generated server-side (random hex + a sanitised extension); client
filenames and document IDs never become part of a path.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Protocol
from uuid import uuid4

import httpx
from loguru import logger

from .utils.config import get_settings


def make_object_key(original_filename: str) -> str:
    suffix = Path(original_filename or "").suffix.lower()
    suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,10}", suffix) else ""
    return f"{uuid4().hex}{suffix}"


class Storage(Protocol):
    def save(self, data: bytes, original_filename: str) -> str: ...
    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, base_dir: str | Path):
        self.base = Path(base_dir).resolve()

    def _path(self, key: str) -> Path:
        path = (self.base / key).resolve()
        if not path.is_relative_to(self.base):
            raise ValueError("Storage key escapes the storage directory")
        return path

    def save(self, data: bytes, original_filename: str) -> str:
        key = make_object_key(original_filename)
        self.base.mkdir(parents=True, exist_ok=True)
        self._path(key).write_bytes(data)
        return key

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class SupabaseStorage:
    def __init__(self, url: str, service_key: str, bucket: str, client: Optional[httpx.Client] = None):
        self.base = f"{url.rstrip('/')}/storage/v1/object"
        self.bucket = bucket
        self.client = client or httpx.Client(timeout=30)
        self.headers = {"Authorization": f"Bearer {service_key}", "apikey": service_key}

    def save(self, data: bytes, original_filename: str) -> str:
        key = make_object_key(original_filename)
        r = self.client.post(
            f"{self.base}/{self.bucket}/{key}",
            content=data,
            headers={**self.headers, "Content-Type": "application/octet-stream", "x-upsert": "false"},
        )
        r.raise_for_status()
        logger.info(f"Uploaded file to Supabase storage: {key}")
        return key

    def delete(self, key: str) -> None:
        r = self.client.request("DELETE", f"{self.base}/{self.bucket}", json={"prefixes": [key]}, headers=self.headers)
        r.raise_for_status()


def get_storage() -> Storage:
    s = get_settings()
    backend = s.storage_backend or ("supabase" if s.supabase_url and s.supabase_service_role_key else "local")
    if backend == "supabase":
        if not (s.supabase_url and s.supabase_service_role_key):
            raise ValueError("STORAGE_BACKEND=supabase needs SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY")
        return SupabaseStorage(s.supabase_url, s.supabase_service_role_key, s.supabase_bucket)
    return LocalStorage(s.local_storage_dir)
