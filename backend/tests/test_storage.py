import json

import httpx
import pytest

from src.storage import LocalStorage, SupabaseStorage, make_object_key


@pytest.mark.parametrize("name,suffix", [
    ("contract.PDF", ".pdf"), ("../../etc/passwd", ""), ("a.tar.gz", ".gz"), ("noext", ""), ("x.p h p", ""),
])
def test_object_key_is_random_hex_plus_safe_suffix(name, suffix):
    key = make_object_key(name)
    assert key.endswith(suffix) and "/" not in key and ".." not in key
    assert len(key) == 32 + len(suffix)


def test_local_storage_roundtrip_and_traversal_guard(tmp_path):
    s = LocalStorage(tmp_path / "uploads")
    key = s.save(b"hello", "../../evil.txt")
    assert (tmp_path / "uploads" / key).read_bytes() == b"hello"
    s.delete(key)
    assert not (tmp_path / "uploads" / key).exists()
    with pytest.raises(ValueError, match="escapes"):
        s.delete("../outside.txt")


def test_supabase_storage_requests():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={})

    s = SupabaseStorage("https://proj.supabase.co/", "svc-key", "bucket", client=httpx.Client(transport=httpx.MockTransport(handler)))
    key = s.save(b"data", "a.txt")
    s.delete(key)
    up, down = seen
    assert up.method == "POST" and str(up.url) == f"https://proj.supabase.co/storage/v1/object/bucket/{key}"
    assert up.headers["authorization"] == "Bearer svc-key" and up.content == b"data"
    assert down.method == "DELETE" and json.loads(down.content) == {"prefixes": [key]}
