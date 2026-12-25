"""The sealed entity map as SQLAlchemy ``MetaData``, which Alembic compares with a database."""

from collections.abc import Callable, Mapping
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from platina.core.errors import UsageError
from platina.core.expr.nodes import ServerNow
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap
from platina.core.schema.mapping import ColumnKind, ColumnType
from platina.sql.dialects.postgresql import ddl

TRIGGERS: Final = "platina_version_triggers"
"""The key of ``MetaData.info`` for the version triggers, by table."""

_TYPES: Final[Mapping[ColumnKind, Callable[[ColumnType], sa.types.TypeEngine[Any]]]] = {
    "bigint": lambda _: sa.BigInteger(),
    "double": lambda _: pg.DOUBLE_PRECISION(),
    "numeric": lambda _: sa.Numeric(),
    "text": lambda _: sa.Text(),
    "varchar": lambda column: sa.String(column.length),
    "boolean": lambda _: sa.Boolean(),
    "date": lambda _: sa.Date(),
    "timestamptz": lambda _: sa.DateTime(timezone=True),
    "uuid": lambda _: sa.Uuid(),
    "enum_text": lambda _: sa.Text(),
}


def metadata(entities: EntityMap, /) -> sa.MetaData:
    """New ``MetaData`` of the tables ``app.seal().entities`` declares. Build one for each
    comparison: Alembic changes what it is given (spike 0004, F1)."""
    found = sa.MetaData()
    names: dict[str, EntityInfo] = {}
    for info in entities.entities:
        for name in _table(entities, info, found):
            _claim(names, name, info)
    for info in entities.entities:
        for name in _foreign_keys(entities, info, found):
            _claim(names, name, info)
    found.info[TRIGGERS] = {
        info.table: trigger
        for info in entities.entities
        if (trigger := ddl.version_trigger(info)) is not None
    }
    return found


def _table(entities: EntityMap, info: EntityInfo, to: sa.MetaData) -> list[str]:
    """Add the table and return its name and those of its indexes and checks. PostgreSQL wants the
    first two unique in a schema; an error of the database names a constraint without its table."""
    table = sa.Table(info.table, to, *(_column(column) for column in info.columns))
    key = sa.PrimaryKeyConstraint(info.key, name=ddl.primary_key_name(info))
    table.append_constraint(key)
    names = [info.table, ddl.primary_key_name(info)]
    for column in info.columns:
        if column.unique:
            names.append(ddl.unique_name(info, column.name))
            table.append_constraint(sa.UniqueConstraint(column.name, name=names[-1]))
    for check in info.checks:
        text = ddl.check_text(entities, check)
        names.append(ddl.check_name(info, check, text))
        table.append_constraint(sa.CheckConstraint(sa.literal_column(text), name=names[-1]))
    for index in info.indexes:
        names.append(ddl.index_name(info, index))
        terms = [
            table.c[name].desc() if term.descending else table.c[name]
            for term, name in ((term, info.column(*term.path).name) for term in index.terms)
        ]
        sa.Index(names[-1], *terms)
    return names


def _foreign_keys(entities: EntityMap, info: EntityInfo, to: sa.MetaData) -> list[str]:
    """When every table is there: two tables can refer to each other."""
    table = to.tables[info.table]
    names: list[str] = []
    for column in info.columns:
        if column.references is not None:
            target = entities.entity(column.references)
            key = to.tables[target.table].c[target.key]
            names.append(ddl.foreign_key_name(info, column.name))
            table.append_constraint(
                sa.ForeignKeyConstraint([column.name], [key], name=names[-1], use_alter=True)
            )
    return names


def _column(column: ColumnInfo) -> sa.Column[Any]:
    default: sa.ColumnElement[Any] | sa.TextClause | None = None
    if isinstance(column.server_default, ServerNow):
        default = sa.func.now()
    elif column.trigger:
        default = sa.text("1")  # for the row a writer inserts that knows no version
    identity = [sa.Identity(always=True)] if column.generated == "identity" else []
    return sa.Column(
        column.name,
        _TYPES[column.type.kind](column.type),
        *identity,
        nullable=column.nullable,
        server_default=default,
    )


def _claim(names: dict[str, EntityInfo], name: str, info: EntityInfo) -> None:
    if name in names:
        raise UsageError(
            f"two tables, indexes or constraints would have the name {name}: one of {names[name].cls.__qualname__} and "
            f"one of {info.cls.__qualname__}",
            hint="rename a table or a column: a name joins them with two underscores",
        )
    names[name] = info
