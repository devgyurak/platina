"""Seal's checks of load declarations, and the load plan they give (design 4.7, 8.2, ADR-0011).

The types already refuse a path of another entity where a receiver fixes the owner
(``Order.items.load(...)``). What only seal knows is checked here: which entity a parameter is, so
where a path at the top starts; what a ``Load.after`` function returns; which parameter a
dependent load reads. Pure, like all of seal: no function of the user runs.
"""

import annotationlib
import collections.abc
import inspect
import types
import typing
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import NoReturn

from platina.core.changes.types import RowSet
from platina.core.errors import SealError
from platina.core.expr.nodes import (
    Compare,
)
from platina.core.expr.refs import ColumnRef
from platina.core.model import annotations
from platina.core.model.functions import registry_name
from platina.core.model.loads import (
    Load,
    LoadDeclaration,
    LoadFunction,
    LoadRecursive,
    LoadWhen,
    Profile,
    is_load_declaration,
)
from platina.core.model.locations import location_of
from platina.core.model.messages import field_access
from platina.core.model.registry import Registry
from platina.core.model.repository import finder_ref, is_finder, repository_entity
from platina.core.model.seal_paths import PathSeal, Report, columns_of, is_unique
from platina.core.model.usecases import Usecase
from platina.core.plan.injected import InjectedType
from platina.core.plan.load_plan import (
    AfterLoad,
    DependencyCycle,
    LoadPlan,
    ParameterLoad,
    RecursiveLoad,
    RootLoad,
    WhenLoad,
    stage_numbers,
)
from platina.core.plan.paths import LoadPath, RelationSize
from platina.core.schema.entities import EntityMap
from platina.core.schema.mapping import members
from platina.core.schema.types import Id


@dataclass(frozen=True, slots=True)
class Rows:
    """The rows a type stands for: one of ``entity``, or several."""

    entity: type[object]
    many: bool
    optional: bool
    row_set: bool = False
    """A function returns the condition of the rows, not their refs."""


def seal_repositories(registry: Registry, entities: EntityMap, /) -> None:
    """The rules of each repository: its entity is part of the app, a Finder's column is unique
    (a ref is one row), and a Profile's paths start at the entity."""
    for cls in registry.repositories:
        entity = repository_entity(cls)
        if entity not in registry.entities:
            raise SealError(
                f"{cls.__qualname__} is a Repository[{entity.__qualname__}], and "
                f"{entity.__qualname__} is not part of the app",
                entity=entity,
                hint=f"list its module, {entity.__module__!r}, in App(modules=[...])",
            )
        info = entities.entity(entity)
        for name, member in vars(cls).items():
            if is_finder(member):
                ref = finder_ref(member)
                if not is_unique(info, ref):
                    raise SealError(
                        f"{cls.__qualname__}.{name} finds one row by {field_access(ref)}, which "
                        "several rows can share",
                        entity=entity,
                        field=ref.name,
                        hint="declare the column `unique=True`, or load the rows with a query or "
                        "a relation",
                    )
            elif isinstance(member, Profile):
                PathSeal(entities, Report(member, None)).top(member, entity)


# --------------------------------------------------------------------------- one parameter


@dataclass(frozen=True, slots=True)
class LoadedParameter:
    """A parameter of a use case, read for its load."""

    name: str
    annotation: object
    rows: Rows | None
    declaration: LoadDeclaration | None

    @property
    def dependent(self) -> str | None:
        """How the runner fills it, or ``None``: the caller binds it."""
        if self.declaration is None or not _is_dependent(self.declaration):
            return None
        return _form(self.declaration)


def read_parameter(declared: Usecase[...], name: str, annotation: object, /) -> LoadedParameter:
    """The rows ``annotation`` stands for and the one load declaration written on it."""
    label = f"{declared.__qualname__}'s parameter {name}"
    bare = next((item for item in _all_metadata(annotation) if _is_bare(item)), None)
    if bare is not None:
        _fail_usecase(
            declared,
            f"{label} has {bare!r} in its type, which is not a load declaration",
            "write the call: `Annotated[Order, Load(Order.items)]`",
        )
    outer = [item for item in _outer_metadata(annotation) if is_load_declaration(item)]
    every = [item for item in _all_metadata(annotation) if is_load_declaration(item)]
    if len(every) > len(outer):
        inner = next(item for item in every if not any(item is one for one in outer))
        Report(inner, declared).fail(
            f"{label} has a load declaration inside its type",
            "write it on the parameter's own type: `Annotated[Order, Load(Order.items)]`",
        )
    if len(outer) > 1:
        Report(outer[1], declared).fail(
            f"{label} has {len(outer)} load declarations",
            "write one: `Load(Order.items, Order.user)` takes every path",
        )
    declaration = outer[0] if outer else None
    rows = rows_of(annotation)
    if rows is None and declaration is not None:
        Report(declaration, declared).fail(
            f"{label} has a {_form(declaration)} but is not a row of an entity",
            "annotate it with the entity (`Order`, `Order | None`), or `Sequence[Order]` for "
            "several rows",
        )
    if rows is None and _names_rows(annotation):
        _fail_usecase(
            declared,
            f"{label} names rows in a type no load can fill: {inspect.formatannotation(annotation)}",
            "a parameter is one row (`Order`, `Order | None`) or `Sequence[Order]`",
        )
    if rows is not None and rows.many and (declaration is None or not _is_dependent(declaration)):
        ids = f"ids: Sequence[Id[{rows.entity.__qualname__}]]"
        _fail_usecase(
            declared,
            f"{label} is several rows, but no dependent load fills it",
            f"take the keys (`{ids}`) and load the rows with a `Load.after` function, or load the "
            "relation of a row",
        )
    return LoadedParameter(name, annotation, rows, declaration)


def rows_of(annotation: object, /) -> Rows | None:
    """``E``, ``E | None`` or ``Sequence[E]``; ``None`` for anything else."""
    found = members(annotation)
    rest = [member for member in found if member is not types.NoneType]
    if len(rest) != 1:
        return None
    (one,) = rest
    if annotations.is_entity(one):
        return Rows(typing.cast(type[object], one), many=False, optional=len(found) > 1)
    entity = _item(one, exactly=True)
    return None if entity is None or len(found) > 1 else Rows(entity, many=True, optional=False)


def _item(tp: object, /, *, exactly: bool) -> type[object] | None:
    """``E`` of ``Sequence[E]``; of a subtype of it too, unless ``exactly``."""
    origin = typing.get_origin(tp)
    if origin is None and isinstance(tp, type) and not exactly:  # class Items(list[Item])
        bases = (base for cls in tp.__mro__ for base in types.get_original_bases(cls))
        found = (_item(base, exactly=False) for base in bases if typing.get_origin(base))
        return next((entity for entity in found if entity is not None), None)
    if not isinstance(origin, type) or not issubclass(origin, collections.abc.Sequence):
        return None
    if exactly and origin is not collections.abc.Sequence:
        return None
    items = {annotations.resolved(arg) for arg in typing.get_args(tp) if arg is not Ellipsis}
    if len(items) != 1:
        return None
    (item,) = items
    return typing.cast(type[object], item) if annotations.is_entity(item) else None


def _names_rows(annotation: object) -> bool:
    """Whether a value of the type holds rows; ``Id[Order]`` is a key."""
    return any(annotations.is_entity(part) for part in annotations.parts(annotation, but_not_in=Id))


def _outer_metadata(annotation: object) -> tuple[object, ...]:
    """The metadata of the parameter's type, and of ``X`` in ``X | None``."""
    found = list(annotations.metadata(annotation))
    tp = annotations.resolved(annotation)
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        rest = [arg for arg in typing.get_args(tp) if arg is not types.NoneType]
        if len(rest) == 1:
            found.extend(_outer_metadata(rest[0]))
    return tuple(found)


def _all_metadata(annotation: object) -> Iterator[object]:
    for part in annotations.parts(annotation):
        if typing.get_origin(part) is typing.Annotated:
            yield from typing.get_args(part)[1:]


def _is_bare(item: object) -> bool:
    """A path or the class ``Load`` where a declaration belongs: no checker sees the mistake, and
    the relation would only be missed when it is read."""
    return item is Load or item is Profile or isinstance(item, (LoadPath, RelationSize))


def _is_dependent(declaration: LoadDeclaration) -> bool:
    return not isinstance(declaration, (Load, Profile))


def _form(declaration: LoadDeclaration) -> str:
    """How the declaration is written."""
    match declaration:
        case LoadWhen():
            return "Load.when"
        case LoadFunction():
            return "Load.after"
        case LoadRecursive():
            return "Load.recursive"
        case _:
            return type(declaration).__name__


# --------------------------------------------------------------------------- the plan


def seal_plan(
    declared: Usecase[...], entities: EntityMap, parameters: Sequence[LoadedParameter], /
) -> LoadPlan:
    """The stages of a use case, from its parameters."""
    seal = _PlanSeal(declared, entities, parameters)
    loads = [seal.load(one) for one in parameters if one.rows is not None]
    sources = {
        load.parameter: load.source if isinstance(load, (WhenLoad, RecursiveLoad)) else None
        for load in loads
        if not isinstance(load, AfterLoad)
    }
    after = {load.parameter: load.arguments for load in loads if isinstance(load, AfterLoad)}
    try:
        numbers = stage_numbers(sources, after)
    except DependencyCycle as cycle:
        _fail_usecase(
            declared,
            f"the dependent loads of {declared.__qualname__} wait for each other: "
            f"{' <- '.join(cycle.names)}",
            "load one of them from a row the caller names",
        )
    depth = max(numbers.values(), default=1)
    return LoadPlan(
        tuple(
            tuple(load for load in loads if numbers[load.parameter] == stage)
            for stage in range(1, depth + 1)
        )
    )


class _PlanSeal:
    def __init__(
        self,
        declared: Usecase[...],
        entities: EntityMap,
        parameters: Sequence[LoadedParameter],
    ) -> None:
        self._declared = declared
        self._entities = entities
        self._parameters = {one.name: one for one in parameters}

    def load(self, one: LoadedParameter) -> ParameterLoad:
        assert one.rows is not None
        declaration = one.declaration
        match declaration:
            case LoadWhen():
                return self._when(one, one.rows, declaration)
            case LoadFunction():
                return self._after(one, one.rows, declaration)
            case LoadRecursive():
                return self._recursive(one, one.rows, declaration)
            case None:
                return RootLoad(one.name, one.rows.entity, one.rows.optional, ())
            case _:
                paths = PathSeal(self._entities, Report(declaration, self._declared))
                loads = paths.top(declaration, one.rows.entity)
                return RootLoad(one.name, one.rows.entity, one.rows.optional, loads)

    # ----------------------------------------------------------------------- Load.when

    def _when(self, one: LoadedParameter, rows: Rows, load: LoadWhen) -> WhenLoad:
        report = Report(load, self._declared)
        name = self._label(one)
        if rows.many or not rows.optional:
            report.fail(
                f"{name} is filled by Load.when but is not optional",
                f"declare it `{rows.entity.__qualname__} | None`: it is None when the condition "
                "is false",
            )
        column, equals = self._match(rows.entity, load, report)
        for ref in columns_of(load.condition):
            if ref.owner is not equals.owner:
                report.fail(
                    f"the condition of Load.when reads {field_access(ref)}, but match= takes the "
                    f"row from {field_access(equals)}",
                    f"write the condition over columns of {equals.owner.__qualname__}, or use "
                    "Load.after(function)",
                )
        which = "use Load.after(function) to state which parameter is meant"
        source = self._source(one, equals.owner, "Load.when", report, which)
        dates = PathSeal(self._entities, report)
        dates.no_dates(load.condition, "the condition of Load.when")
        return WhenLoad(
            one.name, rows.entity, source, load.condition, column, equals, load.missing_ok
        )

    def _match(
        self, entity: type[object], load: LoadWhen, report: Report
    ) -> tuple[ColumnRef, ColumnRef]:
        """``match=`` as (the column of the loaded entity, the column of the source)."""
        node = load.match
        label = entity.__qualname__
        if not (
            isinstance(node, Compare) and node.op == "eq" and isinstance(node.right, ColumnRef)
        ):
            report.fail(
                "match= of Load.when does not compare two columns with ==",
                f"name the row by a column of another one: `match={label}.id == Order.x_id`; for "
                "anything else use Load.after(function)",
            )
        sides = (node.left, node.right)
        own = [ref for ref in sides if ref.owner is entity]
        if len(own) != 1:
            report.fail(
                f"match= of Load.when compares {field_access(node.left)} with "
                f"{field_access(node.right)}, "
                + (
                    f"two columns of {label}"
                    if own
                    else f"and neither is a column of {label}, the entity it loads"
                ),
                "use Load.after(function): it says which row each column is read from"
                if own
                else f"compare a column of {label} with one of the row it depends on",
            )
        column = own[0]
        equals = sides[1] if sides[0] is column else sides[0]
        if not is_unique(self._entities.entity(entity), column):
            report.fail(
                f"match= of Load.when finds {label} by {field_access(column)}, which several rows "
                "can share",
                "declare the column `unique=True` if one row has the value",
            )
        return column, equals

    # ----------------------------------------------------------------------- Load.after

    def _after(self, one: LoadedParameter, rows: Rows, load: LoadFunction) -> AfterLoad:
        report = Report(load, self._declared)
        function = load.function
        label = f"Load.after({function.__qualname__})"
        evaluated = _function_annotations(function, label, report)
        result = _result(function, label, evaluated, report)
        if result.entity is not rows.entity or result.many is not rows.many:
            report.fail(
                f"{self._label(one)} is {_written(rows)}, but {label} returns {_returns(result)}",
                f"declare the parameter {_expected(result)}",
            )
        if result.many and load.missing_ok:
            report.fail(
                f'{label} returns several rows and takes missing="none"',
                "remove it: a row set may be empty"
                if result.row_set
                else "leave out the keys that may have no row, and remove missing=",
            )
        if not rows.many and not rows.optional and (result.optional or load.missing_ok):
            why = "may return None" if result.optional else 'has missing="none"'
            report.fail(
                f"{self._label(one)} is not optional, but {label} {why}",
                f"declare it `{rows.entity.__qualname__} | None`",
            )
        arguments = tuple(
            self._argument(function, label, parameter, evaluated, report)
            for parameter in inspect.signature(
                function, annotation_format=annotationlib.Format.FORWARDREF
            ).parameters.values()
        )
        paths = PathSeal(self._entities, report).under(
            load.paths, rows.entity, lambda inner: f"{label}.load({inner})"
        )
        return AfterLoad(
            one.name,
            rows.entity,
            rows.many,
            result.row_set,
            function,
            arguments,
            result.optional,
            load.missing_ok,
            paths,
        )

    def _argument(
        self,
        function: Callable[..., object],
        label: str,
        parameter: inspect.Parameter,
        evaluated: Mapping[str, object],
        report: Report,
    ) -> str:
        """The use case parameter an argument of the function binds to."""
        name = parameter.name
        if parameter.kind not in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
            report.fail(
                f"{label} takes {parameter}, which no name binds to",
                "name each argument as the use case parameter it reads",
            )
        wanted = evaluated.get(name)
        clock = _is_clock(wanted)
        found = self._parameters.get(name)
        if found is None:
            report.fail(
                f"{label} takes {name}, but {self._declared.__qualname__} has no parameter {name}",
                f"add `{name}: Now = INJECTED` to {self._declared.__qualname__}, also when its "
                "body does not read it"
                if clock
                else f"name the argument as one of the parameters: {', '.join(self._parameters)}",
            )
        if clock and not _is_clock(found.annotation):
            report.fail(
                f"{label} takes {name}: Now, but {self._label(found)} is not a Now",
                f"declare it `{name}: Now = INJECTED`",
            )
        rows = None if wanted is None else rows_of(wanted)
        if rows is None:
            return name
        given = found.rows
        if given is None or given.entity is not rows.entity or given.many is not rows.many:
            is_a = inspect.formatannotation(found.annotation) if given is None else _written(given)
            report.fail(
                f"{label} takes {name} as {_written(rows)}, but {self._label(found)} is {is_a}",
                "give the argument the type of the parameter it reads",
            )
        if given.optional and not rows.optional:
            report.fail(
                f"{label} takes {name} as {_written(rows)}, but {self._label(found)} may be None",
                f"declare the argument `{_written(given)}`",
            )
        return name

    # ----------------------------------------------------------------------- Load.recursive

    def _recursive(self, one: LoadedParameter, rows: Rows, load: LoadRecursive) -> RecursiveLoad:
        report = Report(load, self._declared)
        entity = rows.entity
        if not rows.many:
            report.fail(
                f"{self._label(one)} is filled by Load.recursive but is one row",
                f"declare it `Sequence[{entity.__qualname__}]`",
            )
        origin = load.start.relation.owner
        source = self._source(
            one,
            origin,
            "Load.recursive",
            report,
            f"keep one row of {origin.__qualname__}: take the key of the other "
            f"(`Id[{origin.__qualname__}]`), or load the tree in a use case of its own",
        )
        if load.via.relation.owner is not entity:
            report.fail(
                f"via= of Load.recursive starts at {load.via.relation.owner.__qualname__}, not at "
                f"{entity.__qualname__}",
                f"name a relation from {entity.__qualname__} to itself",
            )
        paths = PathSeal(self._entities, report)
        start, via = paths.relation(load.start, origin), paths.relation(load.via, entity)
        for name, path in (("start", start), ("via", via)):
            if path.info.target is not entity:
                report.fail(
                    f"{name}= of Load.recursive leads to {path.info.target.__qualname__}, but "
                    f"{self._label(one)} is {_written(rows)}",
                    f"name a relation to {entity.__qualname__}",
                )
        return RecursiveLoad(one.name, entity, source, start, via, load.max_depth)

    # ----------------------------------------------------------------------- shared

    def _source(
        self, one: LoadedParameter, entity: type[object], form: str, report: Report, which: str
    ) -> str:
        """The one other parameter that is a row of ``entity``; ``which``: what to do when there
        are several."""
        found = [
            other.name
            for other in self._parameters.values()
            if other.name != one.name
            and other.rows is not None
            and other.rows.entity is entity
            and not other.rows.many
        ]
        usecase = self._declared.__qualname__
        if not found:
            report.fail(
                f"{form} reads a row of {entity.__qualname__}, but {usecase} has no parameter "
                "that is one",
                f"add a parameter `{entity.__qualname__}`",
            )
        if len(found) > 1:
            report.fail(
                f"the {form} expression is ambiguous. {usecase} has {_count(len(found))} "
                f"parameters of type {entity.__qualname__} ({', '.join(found)})",
                which,
            )
        return found[0]

    def _label(self, one: LoadedParameter) -> str:
        return f"{self._declared.__qualname__}'s parameter {one.name}"


def _function_annotations(
    function: Callable[..., object], label: str, report: Report
) -> dict[str, object]:
    try:
        evaluated: dict[str, object] = annotationlib.get_annotations(
            function, format=annotationlib.Format.VALUE
        )
    except Exception as exc:  # any failure to evaluate is the declaration's
        report.fail(
            f"{label}: an annotation cannot be evaluated: it raised {type(exc).__name__}: {exc}",
            f"define or import the name in {function.__module__}",
            cause=exc,
        )

    def alias_failed(alias: str, exc: Exception) -> NoReturn:
        report.fail(
            f"{label}: the type alias {alias} cannot be evaluated: it raised "
            f"{type(exc).__name__}: {exc}",
            "define the names the alias uses",
            cause=exc,
        )

    for tp in evaluated.values():
        quoted = annotations.quoted_type(tp, alias_failed)
        if quoted is not None:
            report.fail(
                f"{label} quotes a type inside an annotation ({quoted!r})",
                "write the type without quotes; annotations are evaluated lazily",
            )
    return evaluated


def _result(
    function: Callable[..., object], label: str, evaluated: Mapping[str, object], report: Report
) -> Rows:
    """What the function's return annotation says it loads."""
    if "return" not in evaluated:
        report.fail(
            f"{label} has no return annotation",
            f"say what it loads: `def {function.__name__}(...) -> Wallet | None:`",
        )
    annotation = evaluated["return"]
    found = members(annotation)
    rest = [member for member in found if member is not types.NoneType]
    optional = len(rest) < len(found)
    if len(rest) == 1 and annotations.is_entity(rest[0]):
        return Rows(typing.cast(type[object], rest[0]), many=False, optional=optional)
    entity = _item(rest[0], exactly=False) if len(rest) == 1 and not optional else None
    if entity is not None:
        return Rows(entity, many=True, optional=False)
    if len(rest) == 1 and not optional and typing.get_origin(rest[0]) is RowSet:
        (item,) = typing.get_args(rest[0])
        if annotations.is_entity(item):
            return Rows(typing.cast(type[object], item), many=True, optional=False, row_set=True)
    report.fail(
        f"{label} returns {inspect.formatannotation(annotation)}, which does not name one entity",
        "return one ref (`Wallet` or `Wallet | None`), a list of refs (`list[Variant]`) or the "
        "rows that match (`RowSet[SeatHold]`)",
    )


def _is_clock(annotation: object) -> bool:
    return any(isinstance(item, InjectedType) for item in annotations.metadata(annotation))


# --------------------------------------------------------------------------- messages


def _written(rows: Rows) -> str:
    name = rows.entity.__qualname__
    if rows.many:
        return f"Sequence[{name}]"
    return f"{name} | None" if rows.optional else name


def _returns(result: Rows) -> str:
    return f"RowSet[{result.entity.__qualname__}]" if result.row_set else _written(result)


def _expected(result: Rows) -> str:
    return f"`{_written(result)}`"


def _count(number: int) -> str:
    return "two" if number == 2 else str(number)


def _fail_usecase(declared: Usecase[...], message: str, hint: str) -> NoReturn:
    function = declared.__platina_function__
    raise SealError(
        message, usecase=registry_name(function), location=location_of(function), hint=hint
    )
