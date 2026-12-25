"""Looking at rows and at SQL in a test."""

from typing import Any, cast

from platina.app import App
from platina.core.changes.types import RowSet
from platina.core.engine.dialect import CompiledSQL
from platina.core.errors import UsageError
from platina.core.expr.selects import SelectRows
from platina.core.model.layout import layout_of
from platina.core.model.queries import Query
from platina.core.schema.types import is_entity_class
from platina.core.snapshot.storage import UNSET, NewRow, RefRow, ViewRow, state_of
from platina.sql.dialects.postgresql.compiler import PostgresCompiler


def contents(entity: object, /) -> dict[str, object]:
    """A row as a ``dict``, with the relations that were loaded, and their rows the same way:
    ``contents(before) == contents(after)`` compares whole aggregates, which ``==`` of entities
    does not. A column without a value and a relation that was not loaded are left out."""
    cls = type(entity)
    layout = layout_of(cls)
    state = state_of(entity)
    row = state.cell.row if isinstance(state, ViewRow) else state
    if isinstance(row, RefRow):
        raise UsageError(
            f"contents(...) takes a row, and this {cls.__qualname__} is a ref",
            entity=cls,
            hint="a ref only asks for a row; a run gives it to the use case",
        )
    columns = zip(layout.names, row.values, strict=True)
    found = {name: value for name, value in columns if value is not UNSET}
    if isinstance(row, NewRow):
        return found
    return found | {name: _related(value) for name, value in row.relations.items()}


def _related(value: object) -> object:
    if isinstance(value, tuple):
        return [contents(one) for one in cast("tuple[object, ...]", value)]
    # A count or an existence stands for itself; None is no row.
    return contents(value) if is_entity_class(type(value)) else value


def compiled(app: App, what: Query[Any] | RowSet[Any], /) -> CompiledSQL:
    """The SQL of a query, or of the row set that a ``Load.after`` function returned, and its
    parameters: to compare with a stored text. It needs no database."""
    entities = app.seal().entities
    compiler = PostgresCompiler(entities)
    if isinstance(what, Query):
        return compiler.read(what.__platina_query__()[1])
    key = entities.entity(what.entity).key
    return compiler.read(SelectRows(what.entity, what.where, ((key,),)))
