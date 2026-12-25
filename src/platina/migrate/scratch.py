"""A database of its own with the migrations applied, for ``platina gen`` (design 8.5)."""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa

from platina.core.errors import DatabaseError, UsageError
from platina.core.schema.entities import EntityMap
from platina.drivers.psycopg.describe import with_database
from platina.migrate.commands import Migrations
from platina.migrate.connecting import connected
from platina.migrate.drift import compare_schema
from platina.migrate.internal import apply_internal_schema


@contextmanager
def migrated_database(dsn: str, entities: EntityMap, folder: Path, /) -> Generator[str]:
    """The dsn of a new, migrated database on the server of ``dsn``, dropped after the block. The
    role needs the right to create one. Migrations that do not make the declared tables are a
    ``UsageError``: a module made from them would count as up to date for ever."""
    name = f"platina_gen_{uuid4().hex[:12]}"
    try:
        _command(dsn, f"CREATE DATABASE {name} TEMPLATE template0")
    except DatabaseError as error:
        if error.sqlstate != "42501":
            raise
        raise UsageError(
            f"no database can be created for the migrations: {error.args[0]}",
            hint="use a role with CREATEDB, or `platina gen --existing` on a migrated database",
        ) from error
    try:
        scratch = with_database(dsn, name)
        # A project may make Platina's own tables apart from its migrations.
        apply_internal_schema(scratch)
        Migrations(entities, folder, scratch).up()
        if differences := compare_schema(scratch, entities).differences:
            raise UsageError(
                "the migrations do not make what the entities declare: " + "; ".join(differences),
                hint="write the missing one first: `platina migrate new <what changed>`; `platina "
                "gen --existing` takes the tables from the database of `--dsn` instead",
            )
        yield scratch
    finally:
        _command(dsn, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def _command(dsn: str, command: str) -> None:
    with connected(dsn) as connection:
        connection.execution_options(isolation_level="AUTOCOMMIT").execute(sa.text(command))
