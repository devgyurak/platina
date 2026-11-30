"""Relations: ``Rel[T]`` / ``Owned[T]`` declare them; ``Relation``, ``OwnedRelation`` and
``RelColumn`` are their class access (design 4.2, 8.2; ADR-0004, ADR-0010).

``user: Rel[User] = many_to_one(via=lambda: Order.user_id)`` gives ``Order.user``, a
``RelColumn[Order, User]``; ``comments: Rel[list[Comment]] = one_to_many(...)`` a read-only
``Relation[Post, Comment]``; ``items: Owned[list[Item]] = owns_many(...)`` an
``OwnedRelation[Order, Item]``, whose ``add`` / ``remove`` / ``update`` build the relation
operations (``AddOp`` / ``RelOp``) that ``order.set(...)`` takes. On an instance a collection is a
read-only ``Sequence[E]`` and a single relation its ``T``; reading one is #11's (loaded
snapshots), so until then it raises ``NotImplementedError`` naming #11.

Variance is declared, not inferred (ADR-0004 Decision 3, ADR-0011): ``Relation`` and
``RelColumn`` are covariant in the owner and invariant in the second parameter; ``OwnedRelation``
is invariant in both, through ``AddOp`` / ``RelOp`` (spike 0007 F11); ``Rel`` and ``Owned`` are
invariant in ``T`` (pyright would infer ``Owned``'s contravariant). Whether ``Relation`` /
``RelColumn`` are operands (``Expr[O]``) or load paths is #14's / #52's; they have no members of
their own yet.

The call checks what the types cannot see for a caller they did not stop (maintainer,
2026-11-30): a child that is not an entity of the relation's child class, and an ``update``
operation that is not a column operation of that class. The new / loaded / ref rules of these
operations are #13's.
"""

import annotationlib
import types
import typing
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Generic, Literal, Never, Self, TypeIs, TypeVar, overload

from platina.core.changes.types import AddOp, Op, RelOp, build_rel_op
from platina.core.errors import UsageError
from platina.core.expr.refs import RelationRef
from platina.core.model.fields import immutable_field
from platina.core.schema.types import ENTITY_MARKER, is_entity_class

_O_co = TypeVar("_O_co", covariant=True)
_O = TypeVar("_O")
_E = TypeVar("_E")
_T = TypeVar("_T")

type RelationKind = Literal["many_to_one", "one_to_many", "owns_many"]
"""The specifier a relation was declared with."""


@dataclass(frozen=True, slots=True)
class RelationSpec:
    """The relation specifier call, its lambdas unevaluated: ``target`` returns the key column
    (``via=`` of ``many_to_one``, the child's key of ``one_to_many`` / ``owns_many``); seal
    resolves and checks them (#9's registry part)."""

    kind: RelationKind
    target: Callable[[], object]
    order_by: Callable[[], object] | None = None


# --------------------------------------------------------------------------- class access


class _ClassAccess:
    """What the three class-access types share: the reference, a ``repr`` and immutability."""

    # Private by convention and read at run time, like ``Column``'s.
    __slots__ = ("__platina_ref__",)
    __platina_ref__: RelationRef  # set once in __init__; __setattr__ rejects every other write

    def __init__(self, ref: RelationRef, /) -> None:
        object.__setattr__(self, "__platina_ref__", ref)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {_label(self.__platina_ref__)}>"

    def __copy__(self) -> Self:
        """The same object: a class access is immutable, so a copy is itself."""
        return self

    def __deepcopy__(self, memo: dict[int, object], /) -> Self:
        return self

    def __reduce__(self) -> Never:
        """Not pickled, as ``Column`` (maintainer, 2026-12-01); ``copy`` / ``deepcopy`` do not get
        here."""
        ref = self.__platina_ref__
        raise UsageError(
            f"the relation {_label(ref)} is a class access and is not pickled",
            entity=ref.owner,
            field=ref.name,
            hint=f"read it again from its class (`{_label(ref)}`); what is serialised is the "
            "operation it builds",
        )

    def __setattr__(self, name: str, value: object, /) -> Never:
        raise _immutable_access(self.__platina_ref__)

    def __delattr__(self, name: str, /) -> Never:
        raise _immutable_access(self.__platina_ref__)


class Relation(_ClassAccess, Generic[_O_co, _E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """Class access of a collection relation of ``O`` with children ``E`` (``Post.comments``).

    Read-only: a relation that is not owned has no write operations (ADR-0010). Owner covariant,
    ``E`` invariant, declared (ADR-0011).
    """

    __slots__ = ()


class RelColumn(_ClassAccess, Generic[_O_co, _T]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """Class access of a single-valued relation of ``O`` (``Order.user``): owner covariant, ``T``
    invariant, declared (ADR-0011)."""

    __slots__ = ()


class OwnedRelation(Relation[_O, _E]):
    """Class access of an owned relation (``Order.items``): its operations write the children
    through the root (ADR-0010). Invariant in the owner, through ``AddOp`` / ``RelOp`` (spike 0007
    F11), and in ``E``."""

    __slots__ = ()

    def add(self, item: _E, /) -> AddOp[_O]:
        """Add the new child ``item`` (``order.set(Order.items.add(Item(...)))``)."""
        ref = self.__platina_ref__
        _check_child(ref, item, "add")
        return build_rel_op(ref, "add", item, ())

    def remove(self, item: _E, /) -> RelOp[_O]:
        """Delete the loaded child ``item``."""
        ref = self.__platina_ref__
        _check_child(ref, item, "remove")
        return build_rel_op(ref, "remove", item, ())

    def update(self, item: _E, /, *ops: Op[_E]) -> RelOp[_O]:
        """Update the loaded child ``item`` with column operations of its class; ownership is one
        level deep, so no relation operation (ADR-0010). Without operations it changes nothing."""
        ref = self.__platina_ref__
        child = _check_child(ref, item, "update")
        for op in ops:
            _check_op(ref, child, op)
        return build_rel_op(ref, "update", item, ops)


def relation_ref(relation: Relation[Any, Any] | RelColumn[Any, Any], /) -> RelationRef:
    """The reference that names ``relation`` below ``model`` (relation operations, metadata)."""
    return relation.__platina_ref__


# --------------------------------------------------------------------------- descriptors


class _Field:
    """What ``Rel`` and ``Owned`` share at run time: the specifier record, the reference and
    class access built by ``__set_name__``, and the claim of an ``Entity``."""

    __slots__ = ("_access", "_claimed", "_ref", "_spec")

    def __init__(self, spec: RelationSpec, /) -> None:
        self._spec = spec
        self._ref: RelationRef | None = None
        self._access: _ClassAccess | None = None
        self._claimed = False

    def __set_name__(self, owner: type[object], name: str, /) -> None:
        if self._ref is not None:
            raise UsageError(
                f"{owner.__qualname__}.{name} reuses the relation object of {_label(self._ref)}",
                entity=owner,
                field=name,
                hint="call the relation specifier once per relation",
            )
        ref = RelationRef(owner, name)
        self._ref = ref
        self._access = _ACCESS[self._spec.kind](ref)

    def spec(self) -> RelationSpec:
        """The specifier call this relation was declared with."""
        return self._spec

    def claim(self) -> None:
        """Mark the owner as an entity that declares this relation; called at class creation."""
        self._claimed = True

    def _read(self, instance: object | None) -> object:
        ref, access = self._ref, self._access
        if ref is None or access is None:
            raise UsageError("a relation field was read before its class was created")
        if not self._claimed:
            raise UsageError(
                f"{_label(ref)} is a relation, but {ref.owner.__qualname__} is not an entity",
                entity=ref.owner,
                field=ref.name,
                hint=f"derive {ref.owner.__qualname__} from Entity: relations are declared on "
                "entities",
            )
        if instance is None:
            return access
        raise NotImplementedError(
            f"{_label(ref)} is not implemented yet; reading a relation arrives with #11"
        )

    def _name(self) -> str:
        return "?" if self._ref is None else self._ref.name


class Rel(_Field, Generic[_T]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The annotation of a relation that is not owned: ``user: Rel[User]``,
    ``comments: Rel[list[Comment]]``. ``T`` is invariant, declared."""

    __slots__ = ()

    @overload
    def __get__(self: Rel[list[_E]], instance: None, owner: type[_O], /) -> Relation[_O, _E]: ...
    @overload
    def __get__(
        self: Rel[list[_E]], instance: object, owner: type[object] | None = None, /
    ) -> Sequence[_E]: ...
    @overload
    def __get__(self, instance: None, owner: type[_O], /) -> RelColumn[_O, _T]: ...
    @overload
    def __get__(self, instance: object, owner: type[object] | None = None, /) -> _T: ...
    def __get__(self, instance: object | None, owner: type[object] | None = None, /) -> object:
        return self._read(instance)

    def __set__(self, instance: Never, value: _T, /) -> None:
        raise immutable_field(type(instance), self._name())

    def __delete__(self, instance: object, /) -> None:
        raise immutable_field(type(instance), self._name(), verb="deleted")


class Owned(_Field, Generic[_T]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The annotation of an owned collection: ``items: Owned[list[Item]]`` (``owns_many``).
    ``T`` is invariant, declared: pyright would infer it contravariant."""

    __slots__ = ()

    @overload
    def __get__(
        self: Owned[list[_E]], instance: None, owner: type[_O], /
    ) -> OwnedRelation[_O, _E]: ...
    @overload
    def __get__(
        self: Owned[list[_E]], instance: object, owner: type[object] | None = None, /
    ) -> Sequence[_E]: ...
    def __get__(self, instance: object | None, owner: type[object] | None = None, /) -> object:
        return self._read(instance)

    def __set__(self, instance: Never, value: _T, /) -> None:
        raise immutable_field(type(instance), self._name())

    def __delete__(self, instance: object, /) -> None:
        raise immutable_field(type(instance), self._name(), verb="deleted")


def is_relation_field(attr: object, /) -> TypeIs[Rel[Any] | Owned[Any]]:
    """Whether a class attribute is a declared relation."""
    return isinstance(attr, (Rel, Owned))


_ACCESS: typing.Mapping[RelationKind, Callable[[RelationRef], _ClassAccess]] = (
    types.MappingProxyType(
        {"many_to_one": RelColumn, "one_to_many": Relation, "owns_many": OwnedRelation}
    )
)


# --------------------------------------------------------------------------- checks at the call


def _check_child(ref: RelationRef, item: object, operation: str) -> type[object]:
    """The child class, after checking that ``item`` is an entity of it."""
    child = _child_class(ref, operation)
    if type(item) is not child:
        found = type(item).__qualname__
        what = "an entity of another class" if is_entity_class(type(item)) else "not an entity"
        raise UsageError(
            f"{_label(ref)}.{operation}() takes a child of class {child.__qualname__}, not "
            f"{found} ({what})",
            entity=ref.owner,
            field=ref.name,
            hint=f"pass the {child.__qualname__} to {operation}: `{_label(ref)}.{operation}("
            f"{child.__name__.lower()})`",
        )
    return child


def _check_op(ref: RelationRef, child: type[object], op: object) -> None:
    if not _is_op(op):
        raise UsageError(
            f"{_label(ref)}.update() takes column operations of {child.__qualname__}, not "
            f"{type(op).__qualname__}",
            entity=ref.owner,
            field=ref.name,
            hint=f"pass operations like `{child.__qualname__}.<field>.to(...)`; ownership is one "
            "level deep, so a child has no relation operations (ADR-0010)",
        )
    owner = op.ref.owner
    if owner is not child:
        raise UsageError(
            f"{_label(ref)}.update() takes operations of {child.__qualname__}, not of "
            f"{owner.__qualname__}",
            entity=ref.owner,
            field=ref.name,
            hint=f"write {owner.__qualname__}'s fields through its own `.set(...)`",
        )


# Takes ``object`` on purpose: it guards callers the types did not stop (untyped code), and
# pyright strict calls the same check on the typed parameter unnecessary.
def _is_op(value: object) -> TypeIs[Op[Any]]:
    return isinstance(value, Op)


def _child_class(ref: RelationRef, operation: str) -> type[object]:
    """``E`` of ``Owned[list[E]]``, resolved now: a child defined after the root resolves on a
    later call (nothing is cached), and one still undefined is a ``UsageError``."""
    annotation = annotationlib.get_annotations(ref.owner, format=annotationlib.Format.FORWARDREF)
    # A name that stopped evaluating since the class was created turns the whole annotation into
    # one forward reference: then the child is not defined yet either.
    collection = (typing.get_args(annotation[ref.name]) or (None,))[0]
    child = (typing.get_args(collection) or (annotationlib.ForwardRef("?"),))[0]
    if isinstance(child, type) and is_entity_class(child) and ENTITY_MARKER not in vars(child):
        return child
    written = annotationlib.get_annotations(ref.owner, format=annotationlib.Format.STRING)
    if isinstance(child, annotationlib.ForwardRef):
        raise UsageError(
            f"{_label(ref)}.{operation}() needs the child class of {_label(ref)}, which is not "
            "defined yet",
            entity=ref.owner,
            field=ref.name,
            details=(("Annotation", written[ref.name]),),
            hint="define the child entity before this runs",
        )
    raise UsageError(
        f"{_label(ref)}.{operation}() needs the child class of {_label(ref)}, but "
        f"{written[ref.name]} does not name an entity",
        entity=ref.owner,
        field=ref.name,
        hint="annotate an owned relation `Owned[list[Child]]`, where Child is an entity",
    )


def _label(ref: RelationRef) -> str:
    return f"{ref.owner.__qualname__}.{ref.name}"


def _immutable_access(ref: RelationRef) -> UsageError:
    return UsageError(
        f"the relation {_label(ref)} cannot be changed",
        entity=ref.owner,
        field=ref.name,
        hint="a class access is read-only; declare relations in the class body",
    )
