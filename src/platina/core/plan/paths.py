"""What a load declaration names: relations, nested, filtered or only counted (design 4.7).

``Load(Order.items.load(Item.allocations), Order.user)``. The class accesses of relations in
``model`` build these; everything here is data with an owner for the type checkers. Each form has
only the members that may follow it, so there is one spelling of each path: ``where`` before
``load``, one ``load`` with every path.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, Literal, TypeIs, TypeVar

from platina.core.errors import UsageError
from platina.core.expr.nodes import Node, conjunction
from platina.core.expr.pred import Pred
from platina.core.expr.refs import RelationRef

_O_co = TypeVar("_O_co", covariant=True)
_E = TypeVar("_E")

type Amount = Literal["rows", "count", "exists"]
"""How much of a relation is loaded: its rows, their number, or whether there is one."""


@dataclass(frozen=True, slots=True)
class PathSpec:
    """A relation to load, as written."""

    relation: RelationRef
    amount: Amount = "rows"
    where: Node | None = None
    children: tuple[PathSpec, ...] = ()


class LoadPath(Generic[_O_co]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """A path of ``O`` a load declaration can follow. Only relations are paths, so a column is
    not. Covariant: a nullable ``many_to_one`` (``User | None``) takes a path of ``User``."""

    __slots__ = ()

    def __platina_path__(self) -> PathSpec:
        raise NotImplementedError


class NestedPath(LoadPath[_O_co]):
    """A relation with the paths of its rows: ``Order.items.load(Item.allocations)``."""

    __slots__ = ("_spec",)

    def __init__(self, spec: PathSpec, /) -> None:
        self._spec = spec

    def __platina_path__(self) -> PathSpec:
        return self._spec

    def __repr__(self) -> str:
        return f"<{path_label(self._spec)}>"


class FilteredPath(LoadPath[_O_co], Generic[_O_co, _E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The rows of a relation that match a constant predicate."""

    __slots__ = ("_spec",)

    def __init__(self, spec: PathSpec, /) -> None:
        self._spec = spec

    def load(self, path: LoadPath[_E], /, *paths: LoadPath[_E]) -> NestedPath[_O_co]:
        """Load these relations of the matching rows too."""
        return NestedPath(nested(self._spec, (path, *paths)))

    def __platina_path__(self) -> PathSpec:
        return self._spec

    def __repr__(self) -> str:
        return f"<{path_label(self._spec)}>"


class RelationSize(Generic[_O_co]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """``Order.items.count()`` / ``.exists()``: a load without the rows. It is not a path, so it
    stands at the top of ``Load`` / ``Profile`` only."""

    __slots__ = ("_spec",)

    def __init__(self, spec: PathSpec, /) -> None:
        self._spec = spec

    def __platina_path__(self) -> PathSpec:
        return self._spec

    def __repr__(self) -> str:
        return f"<{path_label(self._spec)}>"


def nested(spec: PathSpec, paths: tuple[object, ...], /) -> PathSpec:
    """``spec`` with the paths of its rows; what is not a path raises here."""
    label = f"{path_label(spec)}.load(...)"
    children = tuple(_path(item, label, _is_path) for item in paths)
    return PathSpec(spec.relation, spec.amount, spec.where, children)


def filtered(spec: PathSpec, preds: tuple[object, ...], /) -> PathSpec:
    """``spec`` limited to the rows that match every predicate."""
    label = f"{path_label(spec)}.where(...)"
    for pred in preds:
        if not _is_pred(pred):
            raise UsageError(
                f"{label} takes predicates, not {type(pred).__qualname__}",
                entity=spec.relation.owner,
                field=spec.relation.name,
                hint="compare a column of the relation's rows: `Order.items.where(Item.count > 0)`",
            )
    nodes = tuple(pred.node for pred in preds if _is_pred(pred))
    return PathSpec(spec.relation, where=conjunction(nodes))


def path_specs(paths: tuple[object, ...], label: str, /) -> tuple[PathSpec, ...]:
    """What ``Load`` / ``Profile`` got: paths and relation sizes."""
    return tuple(_path(item, label, _is_loadable) for item in paths)


def path_label(spec: PathSpec, /) -> str:
    """How the path was written, without values: ``Order.items.where(...)``."""
    label = f"{spec.relation.owner.__qualname__}.{spec.relation.name}"
    if spec.where is not None:
        label += ".where(...)"
    if spec.amount != "rows":
        label += f".{spec.amount}()"
    if spec.children:
        label += f".load({', '.join(path_label(child) for child in spec.children)})"
    return label


type _Loadable = LoadPath[Any] | RelationSize[Any]


def _path(item: object, label: str, accepts: Callable[[object], TypeIs[_Loadable]]) -> PathSpec:
    if accepts(item):
        return item.__platina_path__()
    if isinstance(item, RelationSize):
        raise UsageError(
            f"{label} got {item!r}: a count or an existence is loaded for the row itself",
            hint="write it at the top of Load(...) or Profile(...)",
        )
    raise UsageError(
        f"{label} takes relations, not {type(item).__qualname__}",
        hint="name a relation by class access: `Load(Order.items)`. A row's columns are always "
        "loaded",
    )


def _is_path(value: object) -> TypeIs[_Loadable]:
    return isinstance(value, LoadPath)


def _is_loadable(value: object) -> TypeIs[_Loadable]:
    return isinstance(value, (LoadPath, RelationSize))


def _is_pred(value: object) -> TypeIs[Pred[Any]]:
    return isinstance(value, Pred)
