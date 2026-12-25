"""PostgreSQL 14+ (design 8.6, 10.6)."""

from collections.abc import Mapping
from functools import partial
from types import MappingProxyType
from typing import Final

from platina.core.engine.dialect import DialectCapabilities
from platina.core.planner.commit import DeleteFrom, DeleteRows, InsertRows, UpdateRows
from platina.core.schema.entities import ColumnInfo
from platina.core.schema.mapping import ColumnKind, ColumnType
from platina.sql.compiler.compiler import Compiler
from platina.sql.compiler.text import Slots, quoted
from platina.sql.compiler.values import bound_all

CAPABILITIES: Final = DialectCapabilities(
    update_returning=True,
    data_modifying_cte=True,
    pipeline=True,
    copy=True,
    ssi=True,
)

_TYPES: Final[Mapping[ColumnKind, str]] = MappingProxyType(
    {
        "bigint": "bigint",
        "double": "double precision",
        "numeric": "numeric",
        "text": "text",
        # Not ``varchar(n)``: a cast to it cuts a longer value without an error, while storing the
        # text in the column refuses it.
        "varchar": "text",
        "boolean": "boolean",
        "date": "date",
        "timestamptz": "timestamptz",
        "uuid": "uuid",
        "enum_text": "text",
    }
)


class PostgresCompiler(Compiler):
    @property
    def capabilities(self) -> DialectCapabilities:
        return CAPABILITIES

    def type_name(self, column: ColumnType, /) -> str:
        found = _TYPES.get(column.kind)
        if found is None:
            raise NotImplementedError(f"a parameter of a {column.kind} column (#25 names the type)")
        return found

    def is_one_of(self, column: str, slot: str, of: ColumnType, /) -> str:
        return f"{column} = ANY({slot}::{self.type_name(of)}[])"

    def insert(self, statement: InsertRows, slots: Slots, /) -> str:
        table = quoted(statement.entity.table)
        if not statement.columns:
            # Every column is the database's to fill.
            return (
                f"INSERT INTO {table} SELECT FROM generate_series(1, {slots.take(_same)}::bigint)"
            )
        names = ", ".join(quoted(column.name) for column in statement.columns)
        arrays = ", ".join(self._array(column, slots) for column in statement.columns)
        return f"INSERT INTO {table} ({names}) SELECT * FROM unnest({arrays})"

    def update(self, statement: UpdateRows, slots: Slots, /) -> str:
        info = statement.entity
        key = next(column for column in info.columns if column.name == info.key)
        written = [(column, kind, f"c{at}") for at, (column, kind) in enumerate(statement.columns)]
        arrays = [self._array(key, slots), *(self._array(one, slots) for one, _, _ in written)]
        sets = [
            f"{quoted(column.name)} = "
            + (f"t.{quoted(column.name)} + v.{name}" if kind == "add" else f"v.{name}")
            for column, kind, name in written
        ]
        if statement.version is not None:
            version = quoted(statement.version)
            sets.append(f"{version} = t.{version} + 1")
        names = ", ".join(["k", *(name for _, _, name in written)])
        return (
            f"UPDATE {quoted(info.table)} AS t SET {', '.join(sets)} "
            f"FROM unnest({', '.join(arrays)}) AS v ({names}) WHERE t.{quoted(info.key)} = v.k"
        )

    def delete(self, statement: DeleteRows, slots: Slots, /) -> str:
        *others, last = [self._delete_from(target, slots) for target in statement.targets]
        if not others:
            return last
        parts = ", ".join(f"d{at} AS ({one})" for at, one in enumerate(others))
        return f"WITH {parts} {last}"

    def _delete_from(self, target: DeleteFrom, slots: Slots) -> str:
        return (
            f"DELETE FROM {quoted(target.entity.table)} "
            f"WHERE {quoted(target.column.name)} = ANY({self._array(target.column, slots)})"
        )

    def _array(self, column: ColumnInfo, slots: Slots) -> str:
        slot = slots.take(partial(bound_all, column.type.kind))
        return f"{slot}::{self.type_name(column.type)}[]"


def _same(value: object) -> object:
    return value
