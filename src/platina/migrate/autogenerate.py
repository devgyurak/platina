"""What Alembic learns about Platina (design section 8.5, ADR-0017): the operations for the
version trigger and the internal schema, and the comparisons that find what a database lacks.

A project with an Alembic environment of its own adds it in ``env.py``::

    entities = app.seal().entities
    context.configure(connection=connection, **autogenerate_options(entities))
"""

import logging
from collections.abc import Callable, Sequence
from typing import Any, Final

import sqlalchemy as sa
from alembic.autogenerate import renderers
from alembic.autogenerate.api import AutogenContext
from alembic.operations import MigrateOperation, Operations, ops
from alembic.runtime.migration import MigrationContext
from alembic.runtime.plugins import Plugin
from alembic.util import DispatchPriority, PriorityDispatchResult

from platina.core.schema.entities import EntityMap
from platina.migrate.catalog import (
    internal_version,
    refuse_internal_default,
    verbatim,
    version_triggers,
)
from platina.migrate.metadata import TRIGGERS, metadata
from platina.sql.dialects.postgresql.ddl import VersionTrigger
from platina.sql.dialects.postgresql.internal import INTERNAL, VERSION, internal_schema

_PLUGIN: Final = "platina.autogenerate"
_LOG: Final = logging.getLogger("platina.migrate")


def autogenerate_options(
    entities: EntityMap, /, *, undeclared: Callable[[str], None] | None = None
) -> dict[str, Any]:
    """The arguments of ``context.configure``. A table that no entity declares is never dropped:
    ``undeclared`` is called with its name (without it, a warning is logged)."""
    report = undeclared if undeclared is not None else _warn

    def include_object(
        item: object, name: str | None, kind: str, reflected: bool, compare_to: object
    ) -> bool:
        if kind == "table" and reflected and compare_to is None:
            report(str(name))
            return False
        return True

    def include_name(name: str | None, kind: str, parents: object) -> bool:
        return not (kind == "schema" and name == INTERNAL)

    return {
        "target_metadata": metadata(entities),
        "include_object": include_object,
        "include_name": include_name,
        "compare_type": _type_differs,
        "compare_server_default": True,
        "autogenerate_plugins": [
            "alembic.autogenerate.*",
            "alembic.ext.checkconstraint_byname",
            _PLUGIN,
        ],
        "process_revision_directives": _foreign_keys_last,
    }


def _warn(table: str) -> None:
    _LOG.warning("no entity declares the table %s: it is left as it is", table)


def _type_differs(
    context: MigrationContext, _: object, __: object, found: Any, declared: Any
) -> bool:
    """Alembic's own comparison takes ``numeric(6, 2)`` for ``numeric``."""
    dialect = context.dialect
    return str(found.compile(dialect=dialect)) != str(declared.compile(dialect=dialect))


def _foreign_keys_last(
    context: MigrationContext, revision: object, directives: list[ops.MigrationScript]
) -> None:
    """Take the foreign keys out of ``create_table`` and add them when every table is there: two
    tables may refer to each other, and Alembic would leave out a key with ``use_alter``."""
    for script in directives:
        upgrade, downgrade = script.upgrade_ops, script.downgrade_ops
        if upgrade is None or downgrade is None:
            continue
        tables = [one for one in upgrade.ops if isinstance(one, ops.CreateTableOp)]
        keys = [
            item
            for table in tables
            for item in table.columns
            if isinstance(item, sa.ForeignKeyConstraint)
        ]
        for table in tables:
            table.columns = [
                item for item in table.columns if not isinstance(item, sa.ForeignKeyConstraint)
            ]
        last = len(upgrade.ops) - next(
            (at for at, one in enumerate(reversed(upgrade.ops)) if one in tables), 0
        )
        upgrade.ops[last:last] = [ops.CreateForeignKeyOp.from_constraint(key) for key in keys]
        changes = [
            one
            for table in upgrade.ops
            if isinstance(table, ops.ModifyTableOps)
            for one in table.ops
        ]
        for one in (*upgrade.ops, *changes):
            if isinstance(one, ops.CreateForeignKeyOp):
                one.kw.pop("use_alter", None)  # for ``create_all`` only
        upgrade.reverse_into(downgrade)


# --------------------------------------------------------------------------- the version trigger


@Operations.register_operation("create_version_trigger")
class CreateVersionTrigger(MigrateOperation):
    """The trigger that bumps the version of ``table``, and its function."""

    def __init__(self, trigger: VersionTrigger) -> None:
        self.trigger = trigger

    @classmethod
    def create_version_trigger(
        cls, operations: Operations, table: str, *, function: str, body: str
    ) -> None:
        operations.invoke(cls(VersionTrigger(table, function, body)))

    def reverse(self) -> MigrateOperation:
        return DropVersionTrigger(self.trigger)


@Operations.register_operation("drop_version_trigger")
class DropVersionTrigger(MigrateOperation):
    """It takes what creating the trigger again needs."""

    def __init__(self, trigger: VersionTrigger) -> None:
        self.trigger = trigger

    @classmethod
    def drop_version_trigger(
        cls, operations: Operations, table: str, *, function: str, body: str
    ) -> None:
        operations.invoke(cls(VersionTrigger(table, function, body)))

    def reverse(self) -> MigrateOperation:
        return CreateVersionTrigger(self.trigger)


@Operations.implementation_for(CreateVersionTrigger)
def _create_trigger(operations: Operations, op: CreateVersionTrigger) -> None:
    for sql in op.trigger.create():
        operations.execute(verbatim(sql))


@Operations.implementation_for(DropVersionTrigger)
def _drop_trigger(operations: Operations, op: DropVersionTrigger) -> None:
    for sql in op.trigger.drop():
        operations.execute(verbatim(sql))


@renderers.dispatch_for(CreateVersionTrigger)
def _render_create(_: AutogenContext, op: CreateVersionTrigger) -> str:
    return f"op.create_version_trigger({_arguments(op.trigger)})"


@renderers.dispatch_for(DropVersionTrigger)
def _render_drop(_: AutogenContext, op: DropVersionTrigger) -> str:
    return f"op.drop_version_trigger({_arguments(op.trigger)})"


def _arguments(trigger: VersionTrigger) -> str:
    return f"{trigger.table!r}, function={trigger.function!r}, body={trigger.body!r}"


# --------------------------------------------------------------------------- the internal schema


@Operations.register_operation("apply_internal_schema")
class ApplyInternalSchema(MigrateOperation):
    """Platina's own tables, at least at ``version`` (ADR-0009)."""

    def __init__(self, version: int) -> None:
        self.version = version

    @classmethod
    def apply_internal_schema(cls, operations: Operations, version: int) -> None:
        operations.invoke(cls(version))

    def reverse(self) -> MigrateOperation:
        return KeepInternalSchema()


@Operations.register_operation("keep_internal_schema")
class KeepInternalSchema(MigrateOperation):
    """The way back: nothing. The tables hold the IDs of runs that committed."""

    @classmethod
    def keep_internal_schema(cls, operations: Operations) -> None:
        operations.invoke(cls())

    def reverse(self) -> MigrateOperation:
        raise NotImplementedError("an upgrade never keeps the internal schema")


@Operations.implementation_for(ApplyInternalSchema)
def _apply_internal(operations: Operations, op: ApplyInternalSchema) -> None:
    for sql in internal_schema(op.version):
        operations.execute(verbatim(sql))


@Operations.implementation_for(KeepInternalSchema)
def _keep_internal(operations: Operations, op: KeepInternalSchema) -> None:
    pass


@renderers.dispatch_for(ApplyInternalSchema)
def _render_apply(_: AutogenContext, op: ApplyInternalSchema) -> str:
    return f"op.apply_internal_schema({op.version})"


@renderers.dispatch_for(KeepInternalSchema)
def _render_keep(_: AutogenContext, op: KeepInternalSchema) -> str:
    return "op.keep_internal_schema()  # it only goes forward (ADR-0009)"


# --------------------------------------------------------------------------- the comparisons


def _before_tables(
    context: AutogenContext, upgrade: ops.UpgradeOps, schemas: object
) -> PriorityDispatchResult:
    connection = _connection(context)
    refuse_internal_default(connection)
    version = internal_version(connection)
    if version is None or version < VERSION:
        upgrade.ops.append(ApplyInternalSchema(VERSION))
    wanted = _wanted_triggers(context)
    for found in version_triggers(connection):
        if found.trigger.table in wanted and not found.is_exactly(wanted[found.trigger.table]):
            upgrade.ops.append(DropVersionTrigger(found.trigger))
    upgrade.ops += [
        ops.DropConstraintOp(old.constraint_name, table, type_="primary", _reverse=old)
        for table, (old, _) in _moved_keys(context).items()
        if old.columns
    ]
    return PriorityDispatchResult.CONTINUE


def _after_tables(
    context: AutogenContext, upgrade: ops.UpgradeOps, schemas: object
) -> PriorityDispatchResult:
    kept = {found.trigger.table: found for found in version_triggers(_connection(context))}
    for table, wanted in _wanted_triggers(context).items():
        if wanted is not None and not (table in kept and kept[table].is_exactly(wanted)):
            upgrade.ops.append(CreateVersionTrigger(wanted))
    upgrade.ops += [new for _, new in _moved_keys(context).values()]
    return PriorityDispatchResult.CONTINUE


type _Key = ops.CreatePrimaryKeyOp


def _moved_keys(context: AutogenContext) -> dict[str, tuple[_Key, _Key]]:
    """The primary key a table has and the one it is declared with, where they are over other
    columns: Alembic compares no primary keys. The old one goes before the columns change and the
    new one comes after; a foreign key to the old one makes PostgreSQL refuse the migration."""
    found = {
        str(table): key for (_, table), key in context.inspector.get_multi_pk_constraint().items()
    }
    moved: dict[str, tuple[_Key, _Key]] = {}
    for table in _declared_tables(context):
        declared = ops.CreatePrimaryKeyOp.from_constraint(table.primary_key)
        key = found.get(table.name)
        if key is not None and key["constrained_columns"] != list(declared.columns):
            old = ops.CreatePrimaryKeyOp(key["name"], table.name, key["constrained_columns"])
            moved[table.name] = old, declared
    return moved


@renderers.dispatch_for(ops.CreatePrimaryKeyOp, replace=True)  # Alembic's only raises
def _render_primary_key(_: AutogenContext, op: ops.CreatePrimaryKeyOp) -> str:
    return f"op.create_primary_key({op.constraint_name!r}, {op.table_name!r}, {list(op.columns)!r})"


def _connection(context: AutogenContext) -> sa.Connection:
    if context.connection is None:
        raise TypeError("autogenerate compares with a connection")
    return context.connection


def _wanted_triggers(context: AutogenContext) -> dict[str, VersionTrigger | None]:
    """For each declared table; ``None`` for one without a trigger."""
    return {
        table.name: table.metadata.info.get(TRIGGERS, {}).get(table.name)
        for table in _declared_tables(context)
    }


def _declared_tables(context: AutogenContext) -> list[sa.Table]:
    given = context.metadata
    every = given if isinstance(given, Sequence) else [given] if given is not None else []
    return [table for one in every for table in one.tables.values()]


_plugin = Plugin(_PLUGIN)
_plugin.add_autogenerate_comparator(_before_tables, "schema", priority=DispatchPriority.FIRST)
_plugin.add_autogenerate_comparator(_after_tables, "schema", priority=DispatchPriority.LAST)
