"""Databases that a test may change: each is a copy of one that was filled once (design 11.5)."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from platina.app import App
from platina.core.errors import DatabaseError
from platina.drivers.errors import database_error
from platina.drivers.interface import SessionUnavailable
from platina.drivers.psycopg.command import run_command
from platina.drivers.psycopg.describe import with_database

type Fill = Callable[[str], None]
"""Creates the tables of an empty database, given its dsn. It leaves no connection open:
PostgreSQL copies no database that is in use."""


class Template:
    """A filled database that tests get copies of. A copy has the statistics of the template."""

    def __init__(self, server: str, name: str, /) -> None:
        self._server = server
        self._name = name

    @contextmanager
    def copy(self) -> Generator[str]:
        """The dsn of a copy, dropped after the block."""
        with _database(self._server, self._name) as (dsn, _):
            yield dsn


@contextmanager
def template(server: str, fill: Fill, /) -> Generator[Template]:
    """A template on the server of the dsn ``server``, whose role may create databases. It is
    dropped after the block."""
    with _database(server, "template0") as (dsn, name):
        fill(dsn)
        yield Template(server, name)


def fill_declared(app: App, dsn: str, /) -> None:
    """The tables the app declares, and Platina's own. It needs ``platina[migrate]``."""
    from platina.migrate import apply_internal_schema
    from platina.migrate.tables import create_tables

    create_tables(dsn, app.seal().entities)
    apply_internal_schema(dsn)


def fill_migrated(app: App, folder: Path, dsn: str, /) -> None:
    """What the migrations in ``folder`` make. It needs ``platina[migrate]``."""
    from platina.migrate import apply_internal_schema
    from platina.migrate.commands import Migrations

    Migrations(app.seal().entities, folder, dsn).up()
    apply_internal_schema(dsn)


@contextmanager
def _database(server: str, source: str) -> Generator[tuple[str, str]]:
    name = f"platina_test_{uuid4().hex[:12]}"
    _command(server, f"CREATE DATABASE {name} TEMPLATE {source}")
    try:
        yield with_database(server, name), name
    finally:
        _command(server, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def _command(dsn: str, command: str) -> None:
    try:
        run_command(dsn, command)
    except SessionUnavailable as error:
        found = database_error(error.fault, usecase=None)
        if dsn:
            raise found from error
        raise DatabaseError(
            str(found.args[0]),
            sqlstate=found.sqlstate,
            hint="no server was named, so libpq's variables (PGHOST, ...) or its default were "
            "used; the pytest plugin takes one from PLATINA_TEST_DSN",
        ) from error
