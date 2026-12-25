"""A shop whose declarations change, and its migrations (#25)."""

import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from sqlalchemy import CheckConstraint

from platina.core.model.registry import collect
from platina.core.model.seal import seal_entities
from platina.core.schema.entities import EntityMap
from platina.migrate import apply_internal_schema
from platina.migrate.commands import Migrations
from platina.migrate.drift import Drift, compare_schema
from platina.migrate.metadata import metadata
from platina.migrate.tables import create_tables
from platina.sql.dialects.postgresql import ddl
from tests.support.seal import build_module

SHOP: Final = """
import enum
from datetime import UTC, date, datetime
from decimal import Decimal

from platina import (
    Check, Col, Entity, Id, Index, Owned, column, embedded, fk, owns_many, parent_fk, pk,
    server_now, value, version_column,
)


class Status(enum.StrEnum):
    OPEN = "open"
    PAID = r"it's :paid \\ 100%"


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(length=3)


class User(Entity, table="users", aggregate_root=True):
    id: Col[Id[User]] = pk()
    email: Col[str] = column(unique=True)
    default_address_id: Col[Id[Address] | None] = fk(lambda: Address)
    addresses: Owned[list[Address]] = owns_many(lambda: Address.user_id)


class Address(Entity, table="addresses"):
    id: Col[Id[Address]] = pk()
    user_id: Col[Id[User]] = parent_fk(lambda: User)
    city: Col[str]


class Order(Entity, table="Orders 1.0", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    status: Col[Status]
    total: Col[Money] = embedded(prefix="total_")
    ratio: Col[float]
    ok: Col[bool]
    day: Col[date]
    created_at: Col[datetime] = column(server_default=server_now())
    n: Col[int]
    note: Col[str | None]
    version: Col[int] = version_column(trigger=True)

    class Meta:
        checks = (
            Check(lambda: Order.total.path(Money.amount) >= Decimal("-0.50")),
            Check(lambda: Order.status.in_(*Status)),
            Check(lambda: Order.ratio <= 1.5),
            Check(lambda: Order.ok == True),
            Check(lambda: Order.day >= date(2020, 1, 1)),
            Check(lambda: Order.created_at >= datetime(2020, 1, 1, tzinfo=UTC)),
            Check(lambda: Order.n >= Order.version),
            Check(lambda: Order.note.is_not_null()),
            Check(lambda: Order.n.in_(*[])),
        )
        indexes = (Index(lambda: (Order.user_id, Order.created_at.desc())),)


class Tick(Entity, table="ticks"):
    id: Col[int] = pk(generated="identity")
    n: Col[int | None]
"""
"""Every column type, every kind of constraint, two tables that refer to each other, a table name
that has to be quoted, and a text with what SQLAlchemy and the driver read as a parameter."""


def changed(source: str, old: str, new: str) -> str:
    """``source`` with its one ``old`` replaced."""
    if source.count(old) != 1:
        raise ValueError(f"{old!r} is there {source.count(old)} times")
    return source.replace(old, new)


def pointing_at_a_user(name: str, table: str, column: str) -> str:
    """The source of an entity whose ``column`` is a foreign key to ``User``."""
    return f"""

class {name}(Entity, table="{table}"):
    id: Col[Id[{name}]] = pk()
    {column}: Col[Id[User]] = fk(lambda: User)
"""


def declared(source: str) -> EntityMap:
    return seal_entities(collect([build_module(source)]))


def migrations(source: str, folder: Path, dsn: str) -> Migrations:
    return Migrations(declared(source), folder, dsn)


def migrate(source: str, folder: Path, dsn: str) -> str:
    """Write the migration for ``source``, apply it and return its text."""
    before = set(folder.glob("*.py"))
    made = migrations(source, folder, dsn)
    made.new("change")
    made.up()
    (file,) = set(folder.glob("*.py")) - before
    return file.read_text()


def add_line(folder: Path, line: str) -> None:
    """Put ``line`` at the end of ``upgrade()`` in the one migration of ``folder``."""
    (file,) = folder.glob("*.py")
    before, rest = file.read_text().split("\n\n\ndef downgrade()")
    file.write_text(f"{before}\n    {line}\n\n\ndef downgrade(){rest}")


def round_trip(before: str, after: str, folder: Path, dsn: str) -> tuple[Drift, str, Drift]:
    """Migrate ``before`` to ``after`` and back: what differs after the way there, what a second
    look at it says, and what differs after the way back."""
    migrate(before, folder, dsn)
    migrate(after, folder, dsn)
    there = drift(after, dsn)
    again = migrations(after, folder, dsn).new("again")
    migrations(after, folder, dsn).down("-1")
    return there, again, drift(before, dsn)


def starts(report: Drift) -> list[str]:
    """The differences without the SQL that would repair one."""
    return [re.split(": (?:CREATE|DROP) ", one)[0] for one in report.differences]


RING: Final = """
from platina import Col, Entity, Id, fk, pk


class Leaf(Entity, table="leaves", aggregate_root=True):
    id: Col[Id[Leaf]] = pk()
    leaf_id: Col[Id[Leaf] | None] = fk(lambda: Leaf)


class A(Entity, table="ring_a", aggregate_root=True):
    id: Col[Id[A]] = pk()
    b_id: Col[Id[B] | None] = fk(lambda: B)
    leaf_id: Col[Id[Leaf] | None] = fk(lambda: Leaf)


class B(Entity, table="ring_b", aggregate_root=True):
    id: Col[Id[B]] = pk()
    c_id: Col[Id[C] | None] = fk(lambda: C)


class C(Entity, table="ring_c", aggregate_root=True):
    id: Col[Id[C]] = pk()
    a_id: Col[Id[A] | None] = fk(lambda: A)
"""


def restricted(table: str, column: str, target: str) -> str:
    """What the comparison says of a key with ``RESTRICT`` between rows of one statement."""
    return (
        f"{table}: FOREIGN KEY ({column}) REFERENCES {target}(id) ON DELETE RESTRICT: one "
        "statement may delete both rows, and PostgreSQL does not promise that RESTRICT allows it; "
        "use NO ACTION, the default"
    )


def drift(source: str, dsn: str, *, migrated: bool = True) -> Drift:
    return compare_schema(dsn, declared(source), migrated=migrated)


def create_declared(source: str, dsn: str) -> None:
    """The tables of ``source`` and Platina's own, without a migration."""
    apply_internal_schema(dsn)
    create_tables(dsn, declared(source))


def platina(folder: Path, dsn: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the command in ``folder`` on the database ``dsn``."""
    return platina_offline(folder, *arguments, "--dsn", dsn)


def platina_offline(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the command in ``folder`` without telling it a database."""
    return subprocess.run(
        [str(Path(sys.executable).with_name("platina")), *arguments],
        cwd=folder,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        check=False,
    )


def write_project(folder: Path, source: str) -> None:
    """A project whose app is ``shop.app:app``."""
    files: Mapping[str, str] = {
        "shop/__init__.py": "",
        "shop/models.py": source,
        "shop/app.py": 'from platina import App\n\napp = App(dsn="", modules=["shop.models"])\n',
        "pyproject.toml": '[tool.platina]\napp = "shop.app:app"\nmigrations = "migrations"\n',
    }
    for name, text in files.items():
        file = folder / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(text)


def named(source: str) -> dict[str, set[str]]:
    """The names of the constraints and indexes of each table; of the checks only the first."""
    return {
        name: {
            str(one.name)
            for one in (*table.constraints, *table.indexes)
            if not isinstance(one, CheckConstraint)
        }
        | set(
            sorted(str(one.name) for one in table.constraints if isinstance(one, CheckConstraint))[
                -1:
            ]
        )
        for name, table in metadata(declared(source)).tables.items()
    }


def check_texts(source: str) -> list[str]:
    """The text of each check, in the order of the declarations."""
    entities = declared(source)
    return [ddl.check_text(entities, one) for info in entities.entities for one in info.checks]
