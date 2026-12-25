"""The load declarations of a use case's parameters (design 4.7, ADR-0011).

``Annotated[Order, Load(Order.items)]`` loads relations of the row the caller names. The dependent
loads are filled by the runner: ``Load.when`` (a condition over a loaded row's columns),
``Load.after`` (a pure function of loaded rows and bound values) and ``Load.recursive``. A
declaration is data; seal checks it against its parameter and builds the plan.
"""

import inspect
from collections.abc import Callable, Sequence
from typing import Any, Final, Generic, Literal, TypeIs, TypeVar, overload

from platina.core.changes.types import RowSet
from platina.core.errors import SourceLocation, UsageError
from platina.core.expr.nodes import Node
from platina.core.expr.pred import Pred
from platina.core.model.entity import Entity
from platina.core.plan.paths import LoadPath, PathSpec, RelationSize, path_label, path_specs
from platina.core.snapshot.frames import caller_location

_E = TypeVar("_E")

type Missing = Literal["error", "none"]


class _Declaration:
    """What every load declaration has: where it was written."""

    __slots__ = ("__platina_location__",)

    def __init__(self, location: SourceLocation | None, /) -> None:
        self.__platina_location__: Final = location


class _Paths(_Declaration):
    __slots__ = ("__platina_paths__",)

    def __init__(self, paths: tuple[object, ...], location: SourceLocation | None, /) -> None:
        super().__init__(location)
        self.__platina_paths__: Final = path_specs(paths, f"{type(self).__name__}(...)")

    def __repr__(self) -> str:
        paths = ", ".join(path_label(path) for path in self.__platina_paths__)
        return f"{type(self).__name__}({paths})"


class Profile(_Paths):
    """A load declaration with a name, on a Repository: ``payable = Profile(Order.items)``."""

    __slots__ = ()

    def __init__(
        self,
        path: LoadPath[object] | RelationSize[object],
        /,
        *paths: LoadPath[object] | RelationSize[object],
    ) -> None:
        super().__init__((path, *paths), caller_location())


class LoadWhen(_Declaration):
    """What ``Load.when(...)`` gives."""

    __slots__ = ("condition", "match", "missing_ok")

    def __init__(
        self, condition: Node, match: Node, missing_ok: bool, location: SourceLocation | None, /
    ) -> None:
        super().__init__(location)
        self.condition: Final = condition
        self.match: Final = match
        self.missing_ok: Final = missing_ok

    def __repr__(self) -> str:
        return "Load.when(...)"


class LoadFunction(_Declaration):
    """A function that names the rows to load, with the paths of those rows."""

    __slots__ = ("function", "missing_ok", "paths")

    def __init__(
        self,
        function: Callable[..., object],
        missing_ok: bool,
        paths: tuple[PathSpec, ...],
        location: SourceLocation | None,
        /,
    ) -> None:
        super().__init__(location)
        self.function: Final = function
        self.missing_ok: Final = missing_ok
        self.paths: Final = paths

    def __repr__(self) -> str:
        return f"Load.after({self.function.__qualname__})"


class LoadAfter(LoadFunction, Generic[_E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """What ``Load.after(...)`` gives: rows of ``E``. Invariant in ``E``, declared (ADR-0011)."""

    __slots__ = ()

    def load(self, path: LoadPath[_E], /, *paths: LoadPath[_E]) -> LoadFunction:
        """Load these relations of the rows too, in the same stage."""
        given = path_specs((path, *paths), "Load.after(...).load(...)")
        for spec in given:
            if spec.amount != "rows":
                raise UsageError(
                    f"Load.after(...).load(...) got {path_label(spec)}, which is no path",
                    hint="a count or an existence stands in Load(...) or Profile(...) only",
                )
        return LoadFunction(self.function, self.missing_ok, given, self.__platina_location__)


class LoadRecursive(_Declaration):
    """What ``Load.recursive(...)`` gives."""

    __slots__ = ("max_depth", "start", "via")

    def __init__(
        self,
        start: PathSpec,
        via: PathSpec,
        max_depth: int,
        location: SourceLocation | None,
        /,
    ) -> None:
        super().__init__(location)
        self.start: Final = start
        self.via: Final = via
        self.max_depth: Final = max_depth

    def __repr__(self) -> str:
        return "Load.recursive(...)"


class Load(_Paths):
    """``Annotated[Order, Load(Order.items, Order.user)]``: the relations to load with the row.
    ``Load()`` loads the row alone, as a parameter with only the entity as its type does."""

    __slots__ = ()

    def __init__(self, *paths: LoadPath[object] | RelationSize[object]) -> None:
        super().__init__(paths, caller_location())

    @staticmethod
    def when(
        condition: Pred[object], /, *, match: Pred[object], missing: Missing = "error"
    ) -> LoadWhen:
        """The row ``match`` finds, if ``condition`` holds for a loaded row; else ``None``. It
        adds no round trip: ``Load.when(Order.paid_with == POINT, match=Wallet.user_id ==
        Order.user_id)``. With ``missing="none"`` a row that does not exist is ``None`` too."""
        for name, value in (("condition", condition), ("match=", match)):
            if not _is_pred(value):
                raise UsageError(
                    f"Load.when(...) takes a predicate as {name}, not {type(value).__qualname__}",
                    hint="`Load.when(Order.paid_with == POINT, match=Wallet.user_id == "
                    "Order.user_id)`",
                )
        missing_ok = _missing_ok("Load.when(...)", missing)
        return LoadWhen(condition.node, match.node, missing_ok, caller_location())

    @overload
    @staticmethod
    def after[**P, R: Entity](function: Callable[P, RowSet[R]], /) -> LoadAfter[R]: ...
    @overload
    @staticmethod
    def after[**P, R: Entity](function: Callable[P, Sequence[R]], /) -> LoadAfter[R]: ...
    @overload
    @staticmethod
    def after[**P, R: Entity](
        function: Callable[P, R | None], /, *, missing: Missing = "error"
    ) -> LoadAfter[R]: ...
    @staticmethod
    def after(function: Callable[..., object], /, *, missing: Missing = "error") -> LoadAfter[Any]:
        """The rows a pure, typed function names from loaded rows and bound values, one load
        stage after its arguments: one ref or ``None``, a list of refs, or the row set of
        ``Entity.where(...)``. Its arguments are the
        use case's parameters of the same names."""
        if not inspect.isfunction(function) or function.__name__ == "<lambda>":
            raise UsageError(
                f"Load.after(...) takes a function defined with `def`, not "
                f"{getattr(function, '__qualname__', type(function).__qualname__)}",
                hint="its return annotation says which entity is loaded: "
                "`def wallet_of(order: Order) -> Wallet | None:`",
            )
        suspends = inspect.iscoroutinefunction(function) or inspect.isasyncgenfunction(function)
        if suspends or inspect.isgeneratorfunction(function):
            raise UsageError(
                f"Load.after({function.__qualname__}) is not a plain function",
                hint="it names rows and does no I/O: use `def` without `await` or `yield`",
            )
        missing_ok = _missing_ok("Load.after(...)", missing)
        return LoadAfter[Any](function, missing_ok, (), caller_location())

    @staticmethod
    def recursive[O, R](
        *,
        start: LoadPath[O],
        via: LoadPath[R],
        max_depth: int,
    ) -> LoadRecursive:
        """The rows of ``start`` and every row reached from them through ``via``, each once, at
        most ``max_depth`` steps away: ``Load.recursive(start=User.roles, via=Role.parent,
        max_depth=10)``. The rows of ``start`` are 0 steps away. Rows further away are an error,
        never left out silently."""
        (first, step) = path_specs((start, via), "Load.recursive(...)")
        for spec in (first, step):
            if spec.children or spec.where is not None or spec.amount != "rows":
                raise UsageError(
                    f"Load.recursive(...) got {path_label(spec)}",
                    hint="start= and via= name a relation alone",
                )
        number: object = max_depth
        if type(number) is not int or number < 1:
            raise UsageError(
                f"Load.recursive(max_depth={number!r}) is not an int of at least 1",
                hint="give the greatest number of steps the data can have: `max_depth=10`",
            )
        return LoadRecursive(first, step, number, caller_location())


type LoadDeclaration = Load | Profile | LoadWhen | LoadFunction | LoadRecursive


def is_load_declaration(value: object, /) -> TypeIs[LoadDeclaration]:
    return isinstance(value, _Declaration)


def _missing_ok(label: str, missing: object) -> bool:
    if missing not in ("error", "none"):
        raise UsageError(
            f"{label} got missing={missing!r}",
            hint='`missing="none"` gives None for a row that does not exist; the default is an '
            "error",
        )
    return missing == "none"


def _is_pred(value: object) -> bool:
    return isinstance(value, Pred)
