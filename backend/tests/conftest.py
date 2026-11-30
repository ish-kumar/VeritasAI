import pytest

from src.utils import config


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    """Every test gets Settings built from defaults only, never the developer's backend/.env."""
    settings = config.Settings(_env_file=None)
    monkeypatch.setattr(config, "_settings", settings)
    return settings


# ---------- Postgres (pytest -m db) ----------
import os  # noqa: E402
import uuid  # noqa: E402
from urllib.parse import urlparse, urlunparse  # noqa: E402

import psycopg2  # noqa: E402

ADMIN_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:devpass@127.0.0.1:54329/veritas")


@pytest.fixture
def empty_db_url():
    """A brand-new, empty database per test (dropped afterwards). Needs TEST_DATABASE_URL or the local container."""
    name = f"veritas_test_{uuid.uuid4().hex[:10]}"
    try:
        admin = psycopg2.connect(ADMIN_URL, connect_timeout=3)
    except psycopg2.OperationalError as e:
        pytest.skip(f"no test Postgres reachable: {e}")
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f'create database "{name}"')
    yield urlunparse(urlparse(ADMIN_URL)._replace(path=f"/{name}"))
    from src import db

    db.reset_pool()
    with admin.cursor() as cur:
        cur.execute(f'drop database "{name}" with (force)')
    admin.close()


@pytest.fixture
def migrated_db(empty_db_url, isolated_settings):
    """Empty database with all migrations applied, wired into settings + the src.db pool."""
    from scripts import migrate
    from src import db

    migrate.run(empty_db_url)
    isolated_settings.database_url = empty_db_url
    isolated_settings.vector_store_type = "pgvector"
    db.reset_pool()
    return empty_db_url
