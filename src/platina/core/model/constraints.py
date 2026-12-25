"""``Check``, ``Index`` and ``@invariant``: an entity's constraints, declared with lambdas (design 4.2).

``class Meta: indexes = (Index(lambda: (Order.user_id, Order.created_at.desc())),)`` and ``checks =
(Check(lambda: Order.total.path(Money.amount) >= Decimal(0)),)`` declare database indexes and
``CHECK`` constraints; ``@invariant(fields=lambda: (Order.status, Order.total))`` marks a method
as a Python-only invariant over those fields (design 8.2 "Marking Python-only invariants"). The
lambdas are stored unevaluated: they name columns of classes that may be defined later, and the
owner of each column is not checked by types (design 8.2 "Where the owner is checked"), so seal
evaluates and checks them (#9 part E3, maintainer 2026-12-01). An invariant runs at the end of a
step that writes one of its fields (ADR-0016, ``changes.invariants``); whether a set change may touch its fields is seal stage ④ (#83 / #33). An index's name
is the database's matter (ADR-0017); ``unique=`` and a partial index are #70's.
"""

import functools
import inspect
import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, TypeIs, final

from platina.core.errors import UsageError
from platina.core.expr.ordering import Ordering
from platina.core.expr.pred import Pred
from platina.core.model.fields import Column, FieldSpec

INVARIANT: Final = "__platina_invariant__"
"""The attribute ``@invariant`` sets on the function it marks: its ``fields`` lambda."""


@final
@dataclass(frozen=True, slots=True, init=False)
class Check:
    """A ``CHECK`` constraint of an entity: ``Check(lambda: Order.total.path(Money.amount) >= 0)``.
    Frozen; two are equal when they hold the same lambda object (lambdas compare by identity)."""

    predicate: Callable[[], Pred[object]]

    def __init__(self, predicate: Callable[[], Pred[object]], /) -> None:
        object.__setattr__(self, "predicate", predicate)


@final
@dataclass(frozen=True, slots=True, init=False)
class Index:
    """An index of an entity: ``Index(lambda: (Order.user_id, Order.created_at.desc()))``.
    Frozen; two are equal when they hold the same lambda object (lambdas compare by identity)."""

    columns: Callable[[], IndexColumns]

    def __init__(self, columns: Callable[[], IndexColumns], /) -> None:
        object.__setattr__(self, "columns", columns)


type IndexColumns = tuple[
    Column[object, Any] | Ordering[object], *tuple[Column[object, Any] | Ordering[object], ...]
]
"""At least one column or ordering: an empty index is a type error (maintainer, 2026-12-01)."""

type InvariantFields = tuple[Column[object, Any], *tuple[Column[object, Any], ...]]
"""At least one field: an empty ``fields=`` is a type error."""


def invariant[F: Callable[[Any], bool]](
    *, fields: Callable[[], InvariantFields]
) -> Callable[[F], F]:
    """Mark a method of an entity as a Python-only invariant over ``fields``; the method keeps its
    type, ``(self) -> bool``. At decoration a ``UsageError``
    (maintainer, 2026-12-01): ``fields`` that is not callable; a ``staticmethod``,
    ``classmethod``, ``property`` or ``cached_property`` object, or anything else that is not a
    plain function; a coroutine or generator function, whose result is always true; a function
    already marked."""
    if not callable(fields):
        raise UsageError(
            f"@invariant(fields=...) takes a lambda, not {_label(fields)}",
            hint="pass the fields as a lambda: `@invariant(fields=lambda: (Order.status,))`",
        )

    def mark(method: F, /) -> F:
        kind = _descriptor_kind(method)
        if kind is not None:
            raise UsageError(
                f"@invariant is applied to a {kind}: an invariant is a method of the instance",
                hint="decorate a plain method `def rule(self) -> bool:`, without @" + kind,
            )
        if not _is_function(method):
            raise UsageError(
                f"@invariant is applied to {_label(method)}, not a function",
                hint="decorate a plain method `def rule(self) -> bool:`",
            )
        if (
            inspect.iscoroutinefunction(method)
            or inspect.isgeneratorfunction(method)
            or inspect.isasyncgenfunction(method)
        ):
            raise UsageError(
                f"@invariant is applied to {method.__qualname__}, a coroutine or generator "
                "function, whose result is always true",
                hint=f"make it a plain method: `def {method.__name__}(self) -> bool:`",
            )
        if invariant_fields(method) is not None:
            raise UsageError(
                f"@invariant is applied to {method.__qualname__} twice",
                hint="decorate the method once, naming all its fields",
            )
        setattr(method, INVARIANT, fields)
        return method

    return mark


SERVER_DEFAULT_RULE: Final = (
    "declare the rule as a `Check(...)`, which the database runs on the finished row, or drop the "
    "server default and pass the value"
)
"""What to do instead of an ``@invariant`` over a server default."""

_NOT_WRITTEN: Final[dict[str, str]] = {
    "parent_fk": "the parent key",
    "pk": "the primary key",
    "version": "the version column",
}


def unprotected(spec: FieldSpec, /) -> tuple[str, str] | None:
    """Why an ``@invariant`` cannot name a field in ``fields=``, and what to do; ``None`` when it
    can: a write has to be able to change it, and a new row has to have it (ADR-0016)."""
    kind = _NOT_WRITTEN.get(spec.kind)
    if kind is not None:
        reason = f"{kind}, which .to() refuses, so there is nothing to protect"
        return reason, "name the fields a write can change"
    if spec.server_default is not None:
        reason = "a server default, which a new row does not have yet when its invariants run"
        return reason, SERVER_DEFAULT_RULE
    return None


def invariant_fields(member: object, /) -> Callable[[], object] | None:
    """The ``fields`` lambda of a function ``@invariant`` marked, else ``None``."""
    fields: object = getattr(member, INVARIANT, None) if callable(member) else None
    return fields if callable(fields) else None


# --------------------------------------------------------------------------- class creation

_META_ATTRIBUTES: Final = ("indexes", "checks")
_DESCRIPTORS: Final = (staticmethod, classmethod, property, functools.cached_property)


def checked_meta(cls: type[object], /) -> tuple[tuple[Index, ...], tuple[Check, ...]]:
    """The indexes and checks of an entity's ``Meta`` (none without one), checked for shape when
    the class is created: a class whose attributes, dunder names aside, are only ``indexes`` and
    ``checks``, each a tuple of ``Index`` / ``Check`` instances."""
    if "Meta" not in cls.__dict__:
        return (), ()
    meta: object = cls.__dict__["Meta"]
    owner = cls.__qualname__
    if not isinstance(meta, type):
        raise UsageError(
            f"{owner}.Meta is {_label(meta)}, not a class",
            entity=cls,
            hint="declare `class Meta:` with `indexes = (Index(...),)` and `checks = (Check(...),)`",
        )
    if meta.__bases__ != (object,):
        bases = ", ".join(base.__qualname__ for base in meta.__bases__)
        raise UsageError(
            f"{owner}.Meta derives from {bases}: a Meta takes no base class, and what it would "
            "inherit is not read",
            entity=cls,
            hint="declare the indexes and checks in the entity's own `class Meta:`",
        )
    unknown = [
        name
        for name in vars(meta)
        if not (name.startswith("__") and name.endswith("__")) and name not in _META_ATTRIBUTES
    ]
    if unknown:
        raise UsageError(
            f"{owner}.Meta has {unknown[0]!r}, which Meta does not take",
            entity=cls,
            hint="Meta takes `indexes` and `checks` only",
        )
    indexes = _meta_items(cls, meta, "indexes", Index, "columns")
    checks = _meta_items(cls, meta, "checks", Check, "predicate")
    return indexes, checks


def checked_invariants(cls: type[object], /) -> tuple[tuple[str, Callable[[], object]], ...]:
    """The ``@invariant`` methods of an entity, in class-body order, with their ``fields``
    lambdas. A ``staticmethod``, ``classmethod`` or ``property`` wrapping one is a
    ``UsageError`` (an invariant reads an instance)."""
    found: list[tuple[str, Callable[[], object]]] = []
    for name, member in vars(cls).items():
        kind = _descriptor_kind(member)
        if kind is not None:
            if invariant_fields(_unwrapped(member)) is not None:
                raise UsageError(
                    f"{cls.__qualname__}.{name} is an @invariant wrapped in a {kind}: an "
                    "invariant is a method of the instance",
                    entity=cls,
                    field=name,
                    hint=f"remove @{kind}: `@invariant(fields=...) def {name}(self) -> bool:`",
                )
            continue
        fields = invariant_fields(member)
        if fields is not None:
            found.append((name, fields))
    return tuple(found)


def reject_constraints(cls: type[object], decorator: str, /) -> None:
    """``@value`` / ``@event``: a ``Meta`` class or an ``@invariant`` method is a ``UsageError``;
    constraints belong to an entity (maintainer, 2026-12-01)."""
    if "Meta" in cls.__dict__:
        raise UsageError(
            f"{cls.__qualname__} has a Meta, but {decorator} declares no indexes or checks",
            entity=cls,
            hint="declare indexes and checks on the entity that stores the value",
        )
    for name, member in vars(cls).items():
        if invariant_fields(_unwrapped(member)) is not None:
            raise UsageError(
                f"{cls.__qualname__}.{name} is an @invariant, but {decorator} declares none",
                entity=cls,
                field=name,
                hint="declare the invariant on the entity, naming its fields",
            )


def _meta_items[T](
    cls: type[object], meta: type, name: str, kind: type[T], attribute: str
) -> tuple[T, ...]:
    items: object = meta.__dict__.get(name, ())
    owner = cls.__qualname__
    if not _is_tuple(items):
        raise UsageError(
            f"{owner}.Meta.{name} is {_label(items)}, not a tuple",
            entity=cls,
            hint=f"write `{name} = ({kind.__name__}(...),)`, with the trailing comma",
        )
    checked: list[T] = []
    for item in items:
        if not isinstance(item, kind):
            raise UsageError(
                f"{owner}.Meta.{name} holds {_label(item)}, not {kind.__name__}(...)",
                entity=cls,
                hint=f"`{name}` takes {kind.__name__}(lambda: ...) items only",
            )
        held: object = getattr(item, attribute)
        if not callable(held):
            raise UsageError(
                f"{owner}.Meta.{name} holds {kind.__name__}({_label(held)}), not a lambda",
                entity=cls,
                hint=f"pass a lambda: `{kind.__name__}(lambda: ...)`",
            )
        checked.append(item)
    return tuple(checked)


def _is_tuple(value: object) -> TypeIs[tuple[object, ...]]:
    return isinstance(value, tuple)


def _is_function(value: object) -> bool:
    """A plain ``def`` function: not a builtin, a ``partial`` or another callable object."""
    return isinstance(value, types.FunctionType)


def _descriptor_kind(member: object) -> str | None:
    """``"staticmethod"`` / ``"classmethod"`` / ``"property"`` for such an object, else
    ``None``."""
    return type(member).__name__ if any(isinstance(member, kind) for kind in _DESCRIPTORS) else None


def _unwrapped(member: object) -> object:
    """The function a ``staticmethod`` / ``classmethod`` / ``property`` wraps, else
    ``member``."""
    if isinstance(member, property):
        getter: object = member.fget
        return getter
    if any(isinstance(member, kind) for kind in (functools.cached_property,)):
        cached: object = getattr(member, "func", None)
        return cached
    if any(isinstance(member, kind) for kind in (staticmethod, classmethod)):
        func: object = getattr(member, "__func__", None)
        return func
    return member


def _label(value: object) -> str:
    """A value by its type, never by its ``repr``."""
    name = type(value).__qualname__
    return f"{'an' if name[:1].lower() in 'aeiou' else 'a'} {name}"
