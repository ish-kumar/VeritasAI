"""
Apply SQL migrations from backend/db/migrations in filename order.

Safety rules:
- Each migration runs in its own transaction together with its schema_migrations row.
- Applied migrations are checksummed; editing one after it ran is an error.
- Non-local databases require --confirm-host <exact hostname>.
- Destructive statements (DROP/TRUNCATE/DELETE/column type change) require --allow-destructive,
  except on a LOCAL database whose tables are all empty (fresh clone, tests, docker compose).
- --dry-run only reads (read-only session) and lists what would run.

Usage (from backend/):
    python -m scripts.migrate --dry-run
    python -m scripts.migrate
    python -m scripts.migrate --confirm-host db.example.supabase.co
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlparse

import psycopg2
from psycopg2 import sql

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "db" / "migrations"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db"}  # "db" = docker compose service name
ADVISORY_LOCK_KEY = 74_201_337  # arbitrary constant: serialises concurrent migrators
DESTRUCTIVE_RE = re.compile(
    r"\b(drop\s+(table|column|index|schema|extension|policy)|truncate|delete\s+from"
    r"|alter\s+column\s+\w+\s+(set\s+data\s+)?type)\b",
    re.IGNORECASE,
)

CREATE_TRACKING_SQL = """
create table if not exists schema_migrations (
    version    text primary key,
    checksum   text not null,
    applied_at timestamptz not null default now()
)
"""


class MigrationError(RuntimeError):
    pass


def _strip_sql_comments(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


def is_destructive(sql: str) -> bool:
    return bool(DESTRUCTIVE_RE.search(_strip_sql_comments(sql)))


def discover(directory: Path = MIGRATIONS_DIR) -> List[Tuple[str, str, str]]:
    """Return [(version, sql, sha256)] sorted by filename."""
    out = []
    for path in sorted(directory.glob("*.sql")):
        sql = path.read_text()
        out.append((path.stem, sql, hashlib.sha256(sql.encode()).hexdigest()))
    return out


def check_host(database_url: str, confirm_host: Optional[str]) -> str:
    host = urlparse(database_url).hostname or "localhost"
    if host not in LOCAL_HOSTS and confirm_host != host:
        raise MigrationError(
            f"Refusing to migrate non-local host '{host}'. "
            f"Re-run with --confirm-host {host} after taking and restore-testing a backup."
        )
    return host


def _has_data(cur) -> bool:
    cur.execute("select tablename from pg_tables where schemaname = 'public' and tablename <> 'schema_migrations'")
    for (table,) in cur.fetchall():
        cur.execute(sql.SQL("select exists (select 1 from {})").format(sql.Identifier(table)))
        if cur.fetchone()[0]:
            return True
    return False


def _applied(cur) -> dict:
    cur.execute("select to_regclass('schema_migrations')")
    if cur.fetchone()[0] is None:
        return {}
    cur.execute("select version, checksum from schema_migrations")
    return dict(cur.fetchall())


def plan(cur, migrations) -> List[Tuple[str, str, str]]:
    applied = _applied(cur)
    for version, _, checksum in migrations:
        if version in applied and applied[version] != checksum:
            raise MigrationError(f"Migration {version} was edited after being applied; add a new migration instead.")
    return [m for m in migrations if m[0] not in applied]


def run(
    database_url: str,
    dry_run: bool = False,
    confirm_host: Optional[str] = None,
    allow_destructive: bool = False,
    migrations_dir: Path = MIGRATIONS_DIR,
) -> List[str]:
    """Apply pending migrations; return the versions applied (or that would be, on dry run)."""
    migrations = discover(migrations_dir)
    conn = psycopg2.connect(database_url, connect_timeout=15)
    try:
        if dry_run:
            conn.set_session(readonly=True)
            with conn.cursor() as cur:
                pending = plan(cur, migrations)
            return [v for v, _, _ in pending]

        host = check_host(database_url, confirm_host)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
            cur.execute(CREATE_TRACKING_SQL)
            pending = plan(cur, migrations)
            empty_local = host in LOCAL_HOSTS and not _has_data(cur)

        blocked = [v for v, body, _ in pending if is_destructive(body)]
        if blocked and not (allow_destructive or empty_local):
            raise MigrationError(f"Destructive migration(s) {blocked} need --allow-destructive (and a verified backup).")

        conn.autocommit = False
        done = []
        for version, body, checksum in pending:
            with conn:  # one transaction per migration: commit on success, rollback on error
                with conn.cursor() as cur:
                    cur.execute(body)
                    cur.execute(
                        "insert into schema_migrations (version, checksum) values (%s, %s)", (version, checksum)
                    )
            done.append(version)
        return done
    finally:
        conn.close()  # also releases the session advisory lock


def main(argv: Optional[List[str]] = None) -> int:
    from src.db import get_database_url

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database-url", default=None, help="defaults to DATABASE_URL / SUPABASE_DB_URL")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--confirm-host", default=None)
    parser.add_argument("--allow-destructive", action="store_true")
    args = parser.parse_args(argv)

    url = args.database_url or get_database_url()
    try:
        versions = run(url, args.dry_run, args.confirm_host, args.allow_destructive)
    except MigrationError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    verb = "Would apply" if args.dry_run else "Applied"
    print(f"{verb}: {', '.join(versions) if versions else 'nothing (up to date)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
