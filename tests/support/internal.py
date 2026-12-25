"""The internal tables as a test finds them, and roles that may not use them (#63)."""

import subprocess
import uuid
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Final

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from platina.migrate import apply_internal_schema

COLUMNS: Final = """
SELECT table_name, column_name, data_type, collation_name
FROM information_schema.columns WHERE table_schema = 'platina_internal'
ORDER BY table_name, ordinal_position"""


def apply_at_once(dsn: str, times: int) -> list[int]:
    """Several deploys that apply the steps at the same time."""
    with ThreadPoolExecutor(times) as threads:
        return list(threads.map(apply_internal_schema, [dsn] * times))


def default_isolation(dsn: str, level: str) -> None:
    """What a transaction of the database has that states none."""
    name = sql.Identifier(str(conninfo_to_dict(dsn)["dbname"]))
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("ALTER DATABASE {} SET default_transaction_isolation = {}").format(
                name, sql.Literal(level)
            )
        )


def run_script(dsn: str, statements: Sequence[str]) -> None:
    """The statements as another tool sends them: one text, the simple protocol."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(";\n".join(statements).encode())


@contextmanager
def role(dsn: str, name: str = "") -> Iterator[tuple[str, str]]:
    """A new login role without rights, and the database's conninfo for it."""
    name = f"{name}platina_test_{uuid.uuid4().hex}"
    identifier = sql.Identifier(name)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'test'").format(identifier))
        conn.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO {}").format(
                identifier
            )
        )
    try:
        yield name, make_conninfo(dsn, user=name, password="test")
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP OWNED BY {}").format(identifier))
            conn.execute(sql.SQL("DROP ROLE {}").format(identifier))


def allow_schemas(dsn: str, name: str) -> None:
    """The role may create a schema in the database."""
    database = sql.Identifier(str(conninfo_to_dict(dsn)["dbname"]))
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(database, sql.Identifier(name))
        )


def environment(dsn: str) -> dict[str, str]:
    """The conninfo as libpq's environment variables."""
    parts = conninfo_to_dict(dsn)
    names = {"host": "PGHOST", "port": "PGPORT", "dbname": "PGDATABASE", "user": "PGUSER"}
    return {names[name]: str(parts[name]) for name in names} | {
        "PGPASSWORD": str(parts["password"])
    }


def command(env: dict[str, str], *arguments: str) -> tuple[int, str]:
    """The installed ``platina`` program, and everything it wrote."""
    done = subprocess.run(
        ["platina", *arguments], env=env, capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout + done.stderr
