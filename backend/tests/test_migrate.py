import psycopg2
import pytest

from scripts import migrate
from scripts.migrate import MigrationError

ALL = ["001_init", "002_enable_rls", "003_embedding_dim_384"]


def _tables(url):
    with psycopg2.connect(url) as c, c.cursor() as cur:
        cur.execute("select tablename from pg_tables where schemaname = 'public' order by 1")
        return [r[0] for r in cur.fetchall()]


def test_host_guard_blocks_remote_without_confirmation():
    with pytest.raises(MigrationError, match="--confirm-host db.prod.example"):
        migrate.check_host("postgresql://u:p@db.prod.example:5432/postgres", None)
    assert migrate.check_host("postgresql://u:p@db.prod.example:5432/postgres", "db.prod.example") == "db.prod.example"
    assert migrate.check_host("postgresql://u:p@localhost/x", None) == "localhost"


@pytest.mark.parametrize("sql,destructive", [
    ("create table if not exists t (id int);", False),
    ("-- drop table t\ncreate index if not exists i on t (id);", False),
    ("drop table t;", True),
    ("TRUNCATE chunks;", True),
    ("delete from chunks;", True),
    ("alter table chunks alter column embedding type vector(3072);", True),
])
def test_destructive_detection(sql, destructive):
    assert migrate.is_destructive(sql) is destructive


@pytest.mark.db
def test_migrations_apply_once_and_are_repeatable(empty_db_url):
    assert migrate.run(empty_db_url, dry_run=True) == ALL
    assert _tables(empty_db_url) == []  # dry run wrote nothing
    assert migrate.run(empty_db_url) == ALL
    assert {"documents", "chunks", "index_meta", "schema_migrations"} <= set(_tables(empty_db_url))
    assert migrate.run(empty_db_url) == []
    assert migrate.run(empty_db_url, dry_run=True) == []


@pytest.mark.db
def test_failed_migration_rolls_back_only_itself(empty_db_url, tmp_path):
    (tmp_path / "001_a.sql").write_text("create table a (id int);")
    (tmp_path / "002_b.sql").write_text("create table b (id int); select * from does_not_exist;")
    with pytest.raises(psycopg2.Error):
        migrate.run(empty_db_url, migrations_dir=tmp_path)
    assert "a" in _tables(empty_db_url) and "b" not in _tables(empty_db_url)
    assert migrate.run(empty_db_url, dry_run=True, migrations_dir=tmp_path) == ["002_b"]


@pytest.mark.db
def test_edited_migration_is_rejected(empty_db_url, tmp_path):
    f = tmp_path / "001_a.sql"
    f.write_text("create table a (id int);")
    migrate.run(empty_db_url, migrations_dir=tmp_path)
    f.write_text("create table a (id bigint);")
    with pytest.raises(MigrationError, match="edited after being applied"):
        migrate.run(empty_db_url, migrations_dir=tmp_path)


@pytest.mark.db
def test_destructive_migration_needs_flag_when_data_exists(empty_db_url, tmp_path):
    (tmp_path / "001_a.sql").write_text("create table a (id int); insert into a values (1);")
    migrate.run(empty_db_url, migrations_dir=tmp_path)
    (tmp_path / "002_drop.sql").write_text("drop table a;")
    with pytest.raises(MigrationError, match="--allow-destructive"):
        migrate.run(empty_db_url, migrations_dir=tmp_path)
    assert "a" in _tables(empty_db_url)
    assert migrate.run(empty_db_url, migrations_dir=tmp_path, allow_destructive=True) == ["002_drop"]


@pytest.mark.db
def test_destructive_migration_on_empty_local_database_needs_no_flag(empty_db_url, tmp_path):
    (tmp_path / "001_a.sql").write_text("create table a (id int);")
    (tmp_path / "002_drop.sql").write_text("drop table a;")
    assert migrate.run(empty_db_url, migrations_dir=tmp_path) == ["001_a", "002_drop"]
