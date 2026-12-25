"""What a query of the query path is made of below its declaration: the class of its rows, SQL a
user wrote, and the rows as instances of the class (design 4.3, 4.9).

:class:`RowShape` is what a ``@dto`` class asks for, and :func:`rows_of` checks the columns the
database answered against it: the names, their types and, in every row, a ``NULL`` where the field
takes none. So a query that does not fit its class fails at the first call, with or without rows.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final

from platina.core.errors import DatabaseError, UsageError
from platina.core.expr.nodes import Node, Param
from platina.core.schema.mapping import ColumnKind, ColumnType

type KindOf = Callable[[int], ColumnKind | None]
"""The kind of a result column, from the ID of its type; ``None`` for a type Platina has no class
for."""

_READ_AS: Final[Mapping[ColumnKind, ColumnKind]] = MappingProxyType(
    {"varchar": "text", "enum_text": "text"}
)


@dataclass(frozen=True, slots=True)
class RowField:
    """A field of a ``@dto`` class."""

    name: str
    type: ColumnType
    nullable: bool


@dataclass(frozen=True, slots=True)
class RowShape:
    """A ``@dto`` class and its fields."""

    cls: type[object]
    fields: tuple[RowField, ...]


@dataclass(frozen=True, slots=True)
class ResultColumn:
    """A column of a result: its name and the database's ID of its type."""

    name: str
    type_id: int


@dataclass(frozen=True, slots=True)
class RawValue(Node):
    """A value of a :class:`RawSelect`. ``kind`` is what its parameter is
    cast to, or ``None`` for a ``None`` or an empty list, whose type the statement
    has to say; ``many`` is a list of such values."""

    kind: ColumnKind | None
    many: bool
    value: Param


@dataclass(frozen=True, slots=True)
class RawSelect(Node):
    """SQL a user wrote: ``texts[0]``, then each value and the text after it."""

    texts: tuple[str, ...]
    values: tuple[RawValue, ...]


def rows_of(
    shape: RowShape,
    columns: Sequence[ResultColumn],
    rows: Sequence[Sequence[object]],
    kind_of: KindOf,
    /,
    *,
    query: str,
) -> list[object]:
    """A ``shape.cls`` per row, in their order."""
    names = [column.name for column in columns]
    wanted = [field.name for field in shape.fields]
    if sorted(names) != sorted(wanted):
        raise _mismatch(shape, names, wanted, query)
    order = [names.index(name) for name in wanted]
    for field, at in zip(shape.fields, order, strict=True):
        _check_type(shape, field, columns[at], kind_of, query)
    readers = [
        (field.name, at, _reader(shape, field, query))
        for field, at in zip(shape.fields, order, strict=True)
    ]
    return [shape.cls(**{name: read(row[at]) for name, at, read in readers}) for row in rows]


def _mismatch(
    shape: RowShape, names: Sequence[str], wanted: Sequence[str], query: str
) -> UsageError:
    cls = shape.cls.__qualname__
    missing = [name for name in wanted if name not in names]
    unknown = [name for name in names if name not in wanted]
    twice = sorted({name for name in names if names.count(name) > 1})
    problems = [
        f"{what} {', '.join(found)}"
        for what, found in (
            ("no column for", missing),
            ("no field for", unknown),
            ("two columns named", twice),
        )
        if found
    ]
    return UsageError(
        f"the columns of the query are not the fields of {cls}: {'; '.join(problems)}",
        usecase=query,
        hint="name each column after its field (`total_amount AS total`)",
    )


def _check_type(
    shape: RowShape, field: RowField, column: ResultColumn, kind_of: KindOf, query: str
) -> None:
    kind = kind_of(column.type_id)
    wanted = _READ_AS.get(field.type.kind, field.type.kind)
    if kind != wanted:
        found = "a type Platina has no class for" if kind is None else kind
        raise UsageError(
            f"{shape.cls.__qualname__}.{field.name} takes {wanted}, and the column is {found}",
            usecase=query,
            field=field.name,
            hint="change the field, or cast the column in the query (`count(*)::bigint`)",
        )


def _reader(shape: RowShape, field: RowField, query: str) -> Callable[[object], object]:
    members = field.type.enum

    def read(stored: object) -> object:
        if stored is None:
            if field.nullable:
                return None
            raise UsageError(
                f"{shape.cls.__qualname__}.{field.name} takes no None, and the query gave NULL",
                usecase=query,
                field=field.name,
                hint="declare the field `T | None`, or give NULL a value (`coalesce(x, 0)`)",
            )
        if isinstance(stored, datetime):
            return stored.astimezone(UTC)
        if members is None:
            return stored
        try:
            return members(stored)
        except ValueError as error:
            raise DatabaseError(
                f"{shape.cls.__qualname__}.{field.name} got a value that is no member of "
                f"{members.__qualname__}",
                sqlstate=None,
                usecase=query,
                field=field.name,
                hint="add the member, or correct the stored rows",
            ) from error

    return read
