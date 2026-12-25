"""What PostgreSQL says about a statement without running it: the types of its parameters and the
names, types and origins of its columns (``Parse`` and ``Describe``). ``platina gen`` uses it."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Final

import psycopg
from psycopg import pq
from psycopg.conninfo import make_conninfo

from platina.drivers.interface import DatabaseFault, SessionUnavailable
from platina.drivers.psycopg._common import fault_of


@dataclass(frozen=True, slots=True)
class DescribedType:
    """A type of the database. A domain is given as the type it is made of, an array as the type
    of its items with ``array`` set."""

    oid: int
    name: str
    """As PostgreSQL writes it in SQL (``timestamp with time zone``), but ``bpchar`` for a
    ``character(n)``: a cast to ``character`` keeps the first character only."""
    enum: bool
    array: bool


@dataclass(frozen=True, slots=True)
class DescribedColumn:
    name: str
    type: DescribedType
    origin: tuple[str, str] | None
    """The table, one of those asked about, and the column whose value it is."""


@dataclass(frozen=True, slots=True)
class Described:
    parameters: tuple[DescribedType, ...]
    columns: tuple[DescribedColumn, ...]


def describe(
    dsn: str, statements: Sequence[str], tables: Collection[str], /
) -> list[Described | DatabaseFault]:
    """Each statement (``$1``, ``$2``: its parameters), or why PostgreSQL refused it."""
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            return _Describer(conn, tables).all(statements)
    except psycopg.Error as error:
        raise SessionUnavailable(fault_of(error)) from error


def column_types(dsn: str, tables: Collection[str], /) -> dict[tuple[str, str], DescribedType]:
    """The type of each column of those ``tables`` that the database has."""
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            return _Describer(conn, tables).columns()
    except psycopg.Error as error:
        raise SessionUnavailable(fault_of(error)) from error


def with_database(dsn: str, name: str, /) -> str:
    """``dsn`` for another database of the same server."""
    return make_conninfo(dsn, dbname=name)


_COLUMNS: Final = (
    "FROM unnest(%s::text[]) AS t (name) "
    "JOIN pg_attribute a ON a.attrelid = to_regclass(quote_ident(t.name)) "
    "WHERE a.attnum > 0 AND NOT a.attisdropped"
)

type _Raw = tuple[tuple[int, ...], tuple[tuple[str, int, int, int], ...]]
"""The type OIDs of the parameters; the name, the type, the table and the number of each column."""


class _Describer:
    def __init__(self, conn: psycopg.Connection[tuple[Any, ...]], tables: Collection[str]) -> None:
        self._conn = conn
        self._tables = tables

    def all(self, statements: Sequence[str]) -> list[Described | DatabaseFault]:
        found = [self._raw(one) for one in statements]
        raws = [one for one in found if not isinstance(one, DatabaseFault)]
        types = self._types(
            {oid for parameters, _ in raws for oid in parameters}
            | {column[1] for _, columns in raws for column in columns}
        )
        origins = self._origins()
        return [
            one
            if isinstance(one, DatabaseFault)
            else Described(
                tuple(types[oid] for oid in one[0]),
                tuple(
                    DescribedColumn(name, types[oid], origins.get((table, number)))
                    for name, oid, table, number in one[1]
                ),
            )
            for one in found
        ]

    def columns(self) -> dict[tuple[str, str], DescribedType]:
        rows = self._conn.execute(
            f"SELECT t.name, a.attname, a.atttypid {_COLUMNS}", (list(self._tables),)
        )
        found = {(table, column): oid for table, column, oid in rows}
        types = self._types(set(found.values()))
        return {column: types[oid] for column, oid in found.items()}

    def _raw(self, statement: str) -> _Raw | DatabaseFault:
        pgconn = self._conn.pgconn
        described = pgconn.prepare(b"", statement.encode())
        if described.status == pq.ExecStatus.COMMAND_OK:
            described = pgconn.describe_prepared(b"")
        if described.status != pq.ExecStatus.COMMAND_OK:
            return fault_of(psycopg.errors.error_from_result(described))
        parameters = tuple(described.param_type(at) for at in range(described.nparams))
        columns = tuple(
            (
                (described.fname(at) or b"").decode(),
                described.ftype(at),
                described.ftable(at),
                described.ftablecol(at),
            )
            for at in range(described.nfields)
        )
        return parameters, columns

    def _types(self, oids: Collection[int]) -> dict[int, DescribedType]:
        rows = self._conn.execute(
            """
            WITH RECURSIVE base (oid, at) AS (
                SELECT oid, oid FROM pg_type WHERE oid = ANY(%s::oid[])
                UNION ALL
                SELECT b.oid, t.typbasetype FROM base b JOIN pg_type t ON t.oid = b.at
                WHERE t.typtype = 'd'
            )
            SELECT b.oid, coalesce(i.oid, t.oid),
                   CASE coalesce(i.oid, t.oid) WHEN 'bpchar'::regtype
                       THEN CASE WHEN i.oid IS NULL THEN 'bpchar' ELSE 'bpchar[]' END
                       ELSE format_type(t.oid, NULL) END,
                   coalesce(i.typtype, t.typtype) = 'e', i.oid IS NOT NULL
            FROM base b
            JOIN pg_type t ON t.oid = b.at AND t.typtype <> 'd'
            LEFT JOIN pg_type i ON i.oid = t.typelem AND t.typcategory = 'A'
            """,
            (list(oids),),
        )
        return {oid: DescribedType(at, name, enum, array) for oid, at, name, enum, array in rows}

    def _origins(self) -> dict[tuple[int, int], tuple[str, str]]:
        rows = self._conn.execute(
            f"SELECT a.attrelid, a.attnum, t.name, a.attname {_COLUMNS}",
            (list(self._tables),),
        )
        return {(table, number): (name, column) for table, number, name, column in rows}
