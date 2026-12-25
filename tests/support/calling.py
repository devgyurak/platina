"""Calling the use cases of a document with rows drawn for what each one declares (#29).

A use case gets the rows its load declaration names, with the relations of that declaration and no
others, and the functions of its ``Load.after`` are called on the way: what an example reads without
declaring it, and a name it misspells, is an error as it is for a reader who copies it.
"""

import ast
import sys
from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from types import FrameType
from typing import Any, Final, get_origin
from uuid import UUID, uuid7

from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

from platina.core.expr.refs import ColumnRef
from platina.core.model.checks import column_value_class
from platina.core.model.layout import layout_of
from platina.core.plan.load_plan import (
    AfterLoad,
    ParameterLoad,
    RecursiveLoad,
    RelationLoad,
    RootLoad,
    WhenLoad,
)
from platina.core.plan.snapshots import checked_return
from platina.core.plan.usecases import ParameterInfo, UsecaseRecord
from platina.core.schema.types import is_value_class
from platina.core.snapshot.ids import installed
from platina.core.snapshot.partial import CountedRows, ExistingRows
from platina.core.snapshot.storage import LoadedRow, instance_of, state_of
from platina.testing.strategies import snapshots

_NUMBERS: Final = st.decimals(Decimal("0.01"), Decimal("0.99"), places=2)
"""For a rate as for an amount: the checks of the shop hold with them."""
_PLAIN: Final[Mapping[object, st.SearchStrategy[Any]]] = {
    str: st.text(st.characters(codec="ascii", categories=["L"]), min_size=1, max_size=8),
    int: st.integers(0, 200),
    Decimal: _NUMBERS,
    UUID: st.uuids(),
    datetime: st.datetimes(datetime(2026, 1, 1), datetime(2027, 1, 1)),
}


def call(record: UsecaseRecord, refusals: tuple[type[Exception], ...]) -> None:
    """Call the use case with many drawn arguments. It may raise one of ``refusals``."""
    loads = {load.parameter: load for stage in record.loads.stages for load in stage}

    @settings(
        max_examples=60,
        deadline=None,
        database=None,
        derandomize=True,
        phases=(Phase.generate,),
        suppress_health_check=[HealthCheck.too_slow],
    )
    @given(st.data())
    def called(data: st.DataObject) -> None:
        values: dict[str, object] = {}
        # In the order of the stages: a function takes what the stages before it loaded.
        for one in sorted(record.parameters, key=lambda one: one.name in loads):
            if one.name not in loads:
                values[one.name] = data.draw(_plain(one), one.name)
        for load in loads.values():
            if isinstance(load, AfterLoad):
                found = load.function(**{name: values[name] for name in load.arguments})
                checked_return(record, load, found)
            values[load.parameter] = data.draw(_loaded(load), load.parameter)
        with suppress(*refusals), installed(uuid7):
            record.invoke(values)

    called()


def _plain(parameter: ParameterInfo) -> st.SearchStrategy[Any]:
    if parameter.injected == "now":
        return st.datetimes(datetime(2026, 1, 1), datetime(2027, 1, 1), timezones=st.timezones())
    return _of(parameter.annotation)


def _of(annotation: Any) -> st.SearchStrategy[Any]:
    if get_origin(annotation) is not None:  # Id[User]
        return st.uuids()
    if is_value_class(annotation):
        return st.builds(annotation, amount=_NUMBERS)
    return _PLAIN[annotation]


def _loaded(load: ParameterLoad) -> st.SearchStrategy[Any]:
    match load:
        case RootLoad(entity=entity, optional=optional, paths=paths):
            rows = _rows(entity, paths)
            return st.none() | rows if optional else rows
        case AfterLoad(entity=entity, paths=paths) if load.many or load.row_set:
            return st.lists(_rows(entity, paths), max_size=2)
        case AfterLoad(entity=entity, paths=paths):
            rows = _rows(entity, paths)
            return st.none() | rows if load.optional else rows
        case RecursiveLoad():
            return st.lists(_rows(load.entity, ()), max_size=2)
        case WhenLoad():
            return st.none() | _rows(load.entity, ())


def _rows(entity: type[Any], paths: Iterable[RelationLoad]) -> st.SearchStrategy[Any]:
    layout = layout_of(entity)
    fields: dict[str, st.SearchStrategy[Any]] = {}
    for name, spec in zip(layout.names, layout.specs, strict=True):
        cls = column_value_class(ColumnRef(entity, name), "an example")
        if spec.kind in ("column", "embedded") and (cls is Decimal or is_value_class(cls)):
            fields[name] = _of(cls)
    sized: list[RelationLoad] = []
    for one in paths:
        if one.amount != "rows":
            sized.append(one)
            continue
        related = _rows(one.info.target, one.children)
        if one.info.kind != "many_to_one":
            related = st.lists(related, max_size=2)
        fields[one.info.name] = st.none() | related if one.info.nullable else related
    return st.builds(_with_sizes, snapshots(entity, **fields), st.just(sized), st.integers(0, 120))


def _with_sizes(row: object, sized: Iterable[RelationLoad], number: int) -> object:
    state = state_of(row)
    assert isinstance(state, LoadedRow)
    counts = {
        one.info.name: CountedRows(one.relation, number)
        if one.amount == "count"
        else ExistingRows(one.relation, number > 0)
        for one in sized
    }
    return instance_of(type(row), replace(state, relations={**state.relations, **counts}))


class Trace:
    """Which functions and ``type`` aliases of some documents were evaluated."""

    def __init__(self) -> None:
        self._ran: set[tuple[str, str, int]] = set()

    @contextmanager
    def watching(self, document: str) -> Generator[None]:
        def called(frame: FrameType, event: str, argument: object) -> None:
            code = frame.f_code
            if code.co_filename == document:
                self._ran.add((document, code.co_name, code.co_firstlineno))

        before = sys.gettrace()
        sys.settrace(called)
        try:
            yield
        finally:
            sys.settrace(before)

    def missed(self, document: str, tree: ast.Module) -> list[str]:
        """What ``tree`` defines and nothing evaluated; ``...`` alone as a body is no body."""
        return [
            f"{document}:{line}: {name}"
            for node in ast.walk(tree)
            for name, line in _defined(node)
            if (document, name, line) not in self._ran
        ]


def _defined(node: ast.AST) -> list[tuple[str, int]]:
    match node:
        case ast.TypeAlias(name=ast.Name(id=name), lineno=line):
            return [(name, line)]
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            if [ast.unparse(one) for one in node.body] == ["..."]:
                return []
            return [(node.name, min([node.lineno, *(one.lineno for one in node.decorator_list)]))]
        case _:
            return []
