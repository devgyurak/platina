"""Tables for the entities of a sealed map, and their rows (#16)."""

from collections.abc import Mapping, Sequence
from typing import Any, cast

import psycopg
from psycopg import sql

from platina.core.schema.entities import EntityInfo, EntityMap
from platina.migrate.catalog import verbatim
from platina.migrate.connecting import connected
from platina.migrate.metadata import TRIGGERS, metadata

type Tables = Mapping[type[object], Mapping[Any, Mapping[str, Any]]]
"""Rows by key, by class; a row is its columns by name."""


def create_tables(dsn: str, entities: EntityMap) -> None:
    """The tables, constraints, indexes and triggers that ``platina migrate`` would create."""
    made = metadata(entities)
    with connected(dsn) as connection:
        made.create_all(connection)
        for trigger in made.info[TRIGGERS].values():
            for statement in trigger.create():
                connection.execute(verbatim(statement))
        connection.commit()


def store(dsn: str, entities: EntityMap, tables: Tables) -> None:
    """Make ``tables`` the whole content of the database. The rows may point at each other, so
    they are written with the foreign-key triggers off; they have to be valid."""
    with psycopg.connect(dsn) as conn:
        conn.execute("SET session_replication_role = replica")
        for info in entities.entities:
            conn.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(info.table)))
            for row in tables.get(info.cls, {}).values():
                conn.execute(_insert(info, tuple(row)), tuple(row.values()))


def _insert(info: EntityInfo, names: Sequence[str]) -> sql.Composed:
    return sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(info.table),
        sql.SQL(", ").join(map(sql.Identifier, names)),
        sql.SQL(", ").join([sql.Placeholder()] * len(names)),
    )


def stored(dsn: str, entities: EntityMap) -> dict[type[object], dict[Any, dict[str, Any]]]:
    """Every committed row."""
    found: dict[type[object], dict[Any, dict[str, Any]]] = {}
    with psycopg.connect(dsn) as conn:
        for info in entities.entities:
            names = [column.name for column in info.columns]
            rows = conn.execute(
                sql.SQL("SELECT {} FROM {}").format(
                    sql.SQL(", ").join(map(sql.Identifier, names)), sql.Identifier(info.table)
                )
            ).fetchall()
            found[info.cls] = {
                row[info.key]: row
                for row in (
                    cast(dict[str, Any], dict(zip(names, one, strict=True))) for one in rows
                )
            }
    return found
