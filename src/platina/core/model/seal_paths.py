"""Resolving load paths and predicates against the sealed entities (design 4.7, 4.13).

The part of ``seal_loads`` that knows no use case parameter: where a path starts, what a partial
load compares, and how an error about a declaration is written.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import NoReturn

from platina.core.errors import SealError, SourceLocation
from platina.core.expr.nodes import (
    Aggregate,
    And,
    Compare,
    InValues,
    IsNull,
    Node,
    Not,
    Or,
    Param,
)
from platina.core.expr.refs import ColumnRef
from platina.core.model.functions import registry_name
from platina.core.model.loads import Load, LoadDeclaration, Profile
from platina.core.model.locations import location_of
from platina.core.model.messages import field_access
from platina.core.model.usecases import Usecase
from platina.core.plan.load_plan import RelationLoad
from platina.core.plan.paths import PathSpec, path_label
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap


@dataclass(frozen=True, slots=True)
class Report:
    """Fails with the place of the declaration, and the use case that uses it."""

    declaration: LoadDeclaration
    declared: Usecase[...] | None

    def fail(
        self,
        message: str,
        hint: str,
        *,
        details: tuple[tuple[str, str], ...] = (),
        cause: Exception | None = None,
    ) -> NoReturn:
        used: tuple[tuple[str, str], ...] = ()
        usecase = None
        if self.declared is not None:
            function = self.declared.__platina_function__
            usecase = registry_name(function)
            used = (("Used by", _place(function, location_of(function))),)
        raise SealError(
            message,
            usecase=usecase,
            location=self.declaration.__platina_location__,
            hint=hint,
            details=(*used, *details),
        ) from cause


def _place(function: Callable[..., object], where: SourceLocation | None) -> str:
    name = function.__qualname__
    return name if where is None else f"{name} ({where.file}:{where.line})"


class PathSeal:
    """Resolves load paths against the sealed entities."""

    def __init__(self, entities: EntityMap, report: Report) -> None:
        self._entities = entities
        self._report = report

    def top(self, declaration: Load | Profile, entity: type[object]) -> tuple[RelationLoad, ...]:
        """The paths of ``Load(...)`` / ``Profile(...)`` on a row of ``entity``."""
        form = type(declaration).__name__
        return self.under(declaration.__platina_paths__, entity, lambda inner: f"{form}({inner})")

    def under(
        self, specs: tuple[PathSpec, ...], entity: type[object], written: Callable[[str], str]
    ) -> tuple[RelationLoad, ...]:
        """``specs`` starting at ``entity``; ``written`` puts them in the call they stand in."""
        for spec in specs:
            if spec.relation.owner is not entity:
                self._elsewhere(spec, specs, entity, written)
        loads: list[RelationLoad] = []
        for spec in specs:
            load = self.relation(spec, entity)
            if any(other.relation == load.relation for other in loads):
                name = f"{spec.relation.owner.__qualname__}.{spec.relation.name}"
                self._report.fail(
                    f"{written(', '.join(map(path_label, specs)))} loads {name} twice",
                    "name each relation once: a row has one value for it",
                )
            loads.append(load)
        return tuple(loads)

    def relation(self, spec: PathSpec, entity: type[object]) -> RelationLoad:
        info = self._entities.entity(entity).relation(spec.relation.name)
        if spec.where is not None:
            for ref in columns_of(spec.where):
                if ref.owner is not info.target:
                    self._report.fail(
                        f"the partial load {self._partial(spec)} compares {field_access(ref)}, "
                        f"which is not a column of {info.target.__qualname__}",
                        f"compare columns of {info.target.__qualname__} with constants",
                    )
            self.no_dates(spec.where, f"the partial load {self._partial(spec)}")
        children = self.under(
            spec.children, info.target, lambda inner: f"{self._partial(spec)}.load({inner})"
        )
        return RelationLoad(spec.relation, info, spec.amount, spec.where, children)

    def no_dates(self, node: Node, label: str) -> None:
        """No constant date in a predicate: it was evaluated once, at import."""
        for ref, value in _constants(node):
            info = self._entities.entity(ref.owner).column(*_path(ref))
            if isinstance(value, date) or info.type.kind in ("date", "timestamptz"):
                self._report.fail(
                    f"{label} compares {field_access(ref)} with a constant "
                    f"{type(value).__qualname__}",
                    "a time known per run or a fixed date is a dependent load: Load.after(fn); a "
                    "time from the clock takes now: Now as a parameter of fn",
                    details=(("Value", f"{value}, fixed when the declaration was evaluated"),),
                )

    @staticmethod
    def _partial(spec: PathSpec) -> str:
        return path_label(PathSpec(spec.relation, spec.amount, spec.where))

    def _elsewhere(
        self,
        spec: PathSpec,
        specs: tuple[PathSpec, ...],
        entity: type[object],
        written: Callable[[str], str],
    ) -> NoReturn:
        """A path that starts at another entity, most often the flat form of a nested one."""
        path = path_label(spec)
        parent = next(
            (
                other
                for other in specs
                if other.relation.owner is entity
                and other.amount == "rows"
                and self._entities.entity(entity).relation(other.relation.name).target
                is spec.relation.owner
            ),
            None,
        )
        hint = f"name relations of {entity.__qualname__}"
        if parent is not None:
            children = (*parent.children, spec)
            continued = PathSpec(parent.relation, parent.amount, parent.where, children)
            hint = f"write the path on the relation it continues: {written(path_label(continued))}"
        self._report.fail(
            f"{written(', '.join(map(path_label, specs)))} has a path that does not start at "
            f"{entity.__qualname__}: {path}",
            hint,
        )


def columns_of(node: Node) -> Iterator[ColumnRef]:
    """Every column ``node`` reads."""
    match node:
        case Compare():
            yield node.left
            if isinstance(node.right, ColumnRef):
                yield node.right
        case IsNull() | InValues() | Aggregate():
            yield node.ref
        case And() | Or():
            for part in node.parts:
                yield from columns_of(part)
        case Not():
            yield from columns_of(node.part)
        case _:
            raise TypeError(f"not a predicate of a load: {type(node).__qualname__}")


def _constants(node: Node) -> Iterator[tuple[ColumnRef, object]]:
    """Every constant of ``node`` but ``None``, with the column it is compared with."""
    match node:
        case Compare(right=Param(value=value)) if value is not None:
            yield node.left, value
        case InValues():
            for param in node.values:
                yield node.ref, param.value
        case And() | Or():
            for part in node.parts:
                yield from _constants(part)
        case Not():
            yield from _constants(node.part)
        case _:
            return


def _path(ref: ColumnRef) -> tuple[str, ...]:
    return (ref.name,) if ref.part is None else (ref.name, *_path(ref.part))


def is_unique(info: EntityInfo, ref: ColumnRef) -> bool:
    column: ColumnInfo = info.column(*_path(ref))
    return column.role == "pk" or column.unique
