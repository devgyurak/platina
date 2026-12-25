"""The names and texts of what an entity's table is made of (ADR-0017): constraints, indexes and
the version trigger. ``platina.migrate`` puts them into migrations and into the drift check."""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, cast

from platina.core.expr.cache_key import split
from platina.core.expr.nodes import And, Compare, InValues, IsNull, Node, Not, Or
from platina.core.expr.refs import ColumnRef
from platina.core.schema.entities import CheckInfo, EntityInfo, EntityMap, IndexInfo
from platina.sql.compiler.text import Slots, identifier
from platina.sql.dialects.postgresql.compiler import PostgresCompiler

_READ_BY_TOOLS: Final = re.compile(r"[%\\]|(?<![:\w]):(?=\w)")
"""A text in a migration passes through SQLAlchemy and the driver, for which these can start a
parameter; escaped, they mean the same to all."""
VERSION_TRIGGER: Final = "platina_version"
_LONGEST: Final = 63
"""PostgreSQL cuts a longer name, and two cut names can be the same."""


# --------------------------------------------------------------------------- names


def primary_key_name(info: EntityInfo, /) -> str:
    return _name("pk", info.table)


def unique_name(info: EntityInfo, column: str, /) -> str:
    return _name("uq", info.table, column)


def foreign_key_name(info: EntityInfo, column: str, /) -> str:
    return _name("fk", info.table, column)


def index_name(info: EntityInfo, index: IndexInfo, /) -> str:
    terms = (
        info.column(*term.path).name + ("_desc" if term.descending else "") for term in index.terms
    )
    return _name("ix", info.table, *terms)


def check_name(info: EntityInfo, check: CheckInfo, text: str, /) -> str:
    """Its columns, and a hash of ``text``: a changed condition is a new name, which is the one
    thing about a ``CHECK`` that Alembic compares."""
    columns = dict.fromkeys(info.column(*_path(ref)).name for ref in _refs(check.node))
    return _name("ck", info.table, *columns, _hash(text))


def _name(*parts: str) -> str:
    """Two underscores between the parts, so that ``a`` with ``b_c`` is not ``a_b`` with ``c``:
    the names of indexes are unique in a schema, not in a table."""
    name = "__".join(parts)
    if len(name.encode()) <= _LONGEST:
        return name
    end = f"__{_hash(name)}"
    return name.encode()[: _LONGEST - len(end)].decode(errors="ignore") + end


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def constraints(entities: EntityMap, /) -> dict[str, tuple[type[object], str | None]]:
    """The entity and the field of each constraint, by its name. A check has no one field."""
    found: dict[str, tuple[type[object], str | None]] = {}
    for info in entities.entities:
        found[primary_key_name(info)] = info.cls, info.key
        for column in info.columns:
            field = ".".join(column.path)
            if column.unique:
                found[unique_name(info, column.name)] = info.cls, field
            if column.references is not None:
                found[foreign_key_name(info, column.name)] = info.cls, field
        for check in info.checks:
            found[check_name(info, check, check_text(entities, check))] = info.cls, None
    return found


# --------------------------------------------------------------------------- the text of a CHECK


def check_text(entities: EntityMap, check: CheckInfo, /) -> str:
    """The condition as a run would compile it, with its values written as literals: the cast
    beside each value is the one a parameter has, so both mean the same."""
    slots = Slots()
    text = PostgresCompiler(entities).condition(check.node, "", slots)
    return slots.written_out(text, split(check.node).values, _literal)


def _literal(value: object) -> str:
    if isinstance(value, list):
        return f"ARRAY[{', '.join(map(_literal, cast('list[object]', value)))}]"
    text = value.astimezone(UTC).isoformat() if isinstance(value, datetime) else str(value)
    if value is True or value is False:
        text = text.lower()
    text = text.replace("'", "''")
    escaped = _READ_BY_TOOLS.sub(lambda found: f"\\x{ord(found[0]):02X}", text)
    return f"'{text}'" if escaped == text else f"E'{escaped}'"


def _refs(node: Node) -> Sequence[ColumnRef]:
    match node:
        case Compare(left=left, right=ColumnRef() as right):
            return (left, right)
        case Compare(left=ref) | InValues(ref=ref) | IsNull(ref=ref):
            return (ref,)
        case And(parts) | Or(parts):
            return [ref for part in parts for ref in _refs(part)]
        case Not(part):
            return _refs(part)
        case _:
            raise TypeError(f"{type(node).__qualname__} is not a condition of a check")


def _path(ref: ColumnRef) -> tuple[str, ...]:
    return (ref.name,) if ref.part is None else (ref.name, ref.part.name)


# --------------------------------------------------------------------------- the version trigger


@dataclass(frozen=True, slots=True)
class VersionTrigger:
    """The trigger ``platina_version`` of a table and its function, one for each table: neither
    outlives the other, and no table waits for another one's migration."""

    table: str
    function: str
    body: str

    def create(self) -> tuple[str, str]:
        table, function = identifier(self.table), identifier(self.function)
        return (
            f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql "
            f"AS $platina${self.body}$platina$",
            f"CREATE TRIGGER {VERSION_TRIGGER} BEFORE UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}()",
        )

    def drop(self) -> tuple[str, str]:
        table, function = identifier(self.table), identifier(self.function)
        return f"DROP TRIGGER {VERSION_TRIGGER} ON {table}", f"DROP FUNCTION {function}()"


def version_trigger(info: EntityInfo, /) -> VersionTrigger | None:
    """Bumps the version for a writer that left it alone. Platina's own ``UPDATE`` sets it."""
    for column in info.columns:
        if column.trigger:
            name = identifier(column.name)
            body = (
                f"BEGIN\n  IF NEW.{name} = OLD.{name} THEN\n    NEW.{name} := OLD.{name} + 1;\n"
                "  END IF;\n  RETURN NEW;\nEND"
            )
            return VersionTrigger(info.table, _name(VERSION_TRIGGER, info.table), body)
    return None
