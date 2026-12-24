"""Tables for the entities of a sealed map, and their rows (#16; the test kit's own is #20, DDL is
#25's).

Constraints are the ones the core knows: keys, foreign keys with ``NO ACTION`` and
``unique=True``.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Final, LiteralString, cast

import psycopg
from psycopg import sql

from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap
from platina.core.schema.mapping import ColumnType

type Tables = Mapping[type[object], Mapping[Any, Mapping[str, Any]]]
"""Rows by key, by class; a row is its columns by name."""

_TYPES: Final[Mapping[str, LiteralString]] = {
    "bigint": "bigint",
    "double": "double precision",
    "numeric": "numeric",
    "text": "text",
    "boolean": "boolean",
    "date": "date",
    "timestamptz": "timestamptz",
    "uuid": "uuid",
    "enum_text": "text",
}


def create_tables(dsn: str, entities: EntityMap) -> None:
    """Foreign keys come last: tables may point at each other."""
    with psycopg.connect(dsn) as conn:
        for info in entities.entities:
            conn.execute(
                sql.SQL("CREATE TABLE {} ({})").format(
                    sql.Identifier(info.table), sql.SQL(", ").join(map(_column, info.columns))
                )
            )
        for info in entities.entities:
            for column in info.columns:
                if column.references is not None:
                    target = entities.entity(column.references)
                    conn.execute(
                        sql.SQL("ALTER TABLE {} ADD FOREIGN KEY ({}) REFERENCES {} ({})").format(
                            sql.Identifier(info.table),
                            sql.Identifier(column.name),
                            sql.Identifier(target.table),
                            sql.Identifier(target.key),
                        )
                    )


def _column(column: ColumnInfo) -> sql.Composable:
    words: list[sql.Composable] = [sql.Identifier(column.name), _type(column.type)]
    if column.generated == "identity":
        words.append(sql.SQL("GENERATED ALWAYS AS IDENTITY"))
    if column.role == "pk":
        words.append(sql.SQL("PRIMARY KEY"))
    elif not column.nullable:
        words.append(sql.SQL("NOT NULL"))
    if column.unique:
        words.append(sql.SQL("UNIQUE"))
    return sql.SQL(" ").join(words)


def _type(of: ColumnType) -> sql.Composable:
    if of.kind == "varchar":
        return sql.SQL("varchar({})").format(sql.Literal(of.length))
    return sql.SQL(_TYPES[of.kind])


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
