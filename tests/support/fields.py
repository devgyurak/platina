"""Declarations for the field-descriptor tests of #9 part B1 (``Col`` / ``Column`` / ``@value``).

The well-formed classes live at module level so every test shares them read-only. The
``declare_*`` functions each build one malformed class: a class statement inside
``pytest.raises`` is a compound statement (ruff PT012), and test modules hold no logic.

This module must not use ``from __future__ import annotations``: ``@value`` rejects string
annotations (``tests/support/string_annotations.py`` is the module that has that import).
"""

import inspect
import types
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from platina import Col, Column, column, server_now, value

ParameterShape = tuple[str, inspect._ParameterKind, object]


@value
class Money:
    """Design section 4.2's value object: a bare annotation and a field with a default."""

    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@value
class Price:
    """The same fields as ``Money`` in another class: equality and order are per class."""

    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@value
class Version:
    """Fields declared out of name order, a defaulted one first: order, repr and the signature
    follow the declaration (``patch`` before ``major``), and a required field may follow a
    defaulted one in a keyword-only constructor.
    """

    patch: Col[int] = column(default=0)
    major: Col[int]


@value
class Note:
    """``None`` is a default like any other, not "no default"."""

    text: Col[str | None] = column(default=None)


class Plain:
    """Neither ``@value`` nor ``Entity``: nothing claims its ``Col`` field."""

    x: Col[int] = column()


class Order:
    """Target of the ``fk`` / ``parent_fk`` specifiers in the malformed declarations."""


def parameter_shapes(cls: type[object]) -> list[ParameterShape]:
    """``(name, kind, default)`` of each constructor parameter, in order."""
    return [(p.name, p.kind, p.default) for p in inspect.signature(cls).parameters.values()]


def new_class(name: str) -> type[object]:
    """A fresh empty class, for a name that a ``FreshModule`` defines after its classes."""
    return type(name, (), {})


def read_stored(instance: object, name: str) -> object:
    """A ``Reader`` as a claiming decorator installs it: the value stored on the instance."""
    return instance.__dict__[name]


def unevaluated_target() -> type[object]:
    """An ``fk`` / ``parent_fk`` target that fails if the specifier evaluates it."""
    raise AssertionError("a field specifier evaluated its target")


def fresh_amount_column() -> Column[Any, Decimal]:
    """The ``amount`` column of a value class of its own, for a test that may mutate it."""

    @value
    class Fresh:
        amount: Col[Decimal]

    return Fresh.amount


def claimed_field() -> Col[Any]:
    """A fresh ``column()`` bound on a class of its own and claimed once."""

    class Holder:
        x: Col[int] = column()

    field: Col[Any] = Holder.__dict__["x"]
    field.claim(read_stored)
    return field


# --------------------------------------------------------------------------- malformed values


def declare_value_with_annotation_not_col() -> type[object]:
    @value
    class NotCol:
        amount: Decimal

    return NotCol


def declare_value_with_specifier(make: Callable[[], Any]) -> type[object]:
    """A value whose one field comes from ``make()`` - a specifier other than ``column``."""

    @value
    class WithSpecifier:
        amount: Col[Any] = make()

    return WithSpecifier


def declare_value_with_server_default() -> type[object]:
    @value
    class ServerStamped:
        stamped: Col[object] = column(server_default=server_now())

    return ServerStamped


def declare_value_with_a_unique_field() -> type[object]:
    @value
    class Code:
        text: Col[str] = column(unique=True)

    return Code


def declare_value_decorated_twice() -> type[object]:
    @value
    @value
    class Twice:
        amount: Col[Decimal]

    return Twice


def declare_value_subclass() -> type[object]:
    @value
    class Subclass(Money):
        pass

    return Subclass


def declare_plain_subclass_of_value() -> type[object]:
    """A subclass that is not decorated: the value's ``__init_subclass__`` rejects it."""

    class Sub(Money):
        pass

    return Sub


def declare_value_inheriting_fields() -> type[object]:
    """A value whose only field is declared on a plain base class."""

    class Base:
        x: Col[int] = column()

    @value
    class V(Base):
        pass

    return V


def declare_value_with_default(default: object) -> type[object]:
    """A value whose one field has ``column(default=default)``."""

    @value
    class WithDefault:
        items: Col[object] = column(default=default)

    return WithDefault


def declare_value_binding_one_col_to_two_names() -> type[object]:
    """``a = b = column()``: Python calls ``__set_name__`` on the one descriptor twice."""

    @value
    class Pair:
        a: Col[int]
        b: Col[int]
        a = b = column()

    return Pair


# --------------------------------------------------------------------------- fresh modules

_VALUE_SOURCE = """
import typing
from decimal import Decimal
from typing import Annotated, Optional

from platina import Col, Id, column, value


@value
class {name}:
{body}
"""

# One member per method or attribute @value generates, as a user would write it in the body.
_GENERATED_MEMBERS = {
    "__init__": "def __init__(self) -> None: ...",
    "__eq__": "def __eq__(self, other: object) -> bool: return True",
    "__lt__": "def __lt__(self, other: object) -> bool: return True",
    "__setattr__": "def __setattr__(self, name: str, value: object) -> None: ...",
    "__match_args__": "__match_args__ = ('amount',)",
    "__signature__": "__signature__ = None",
    "__slots__": "__slots__ = ()",
}


class FreshModule:
    """Source text executed in a module namespace of its own, so a test can define a name the
    classes refer to after they were created (``define``) without control flow in the test.

    The module is not put in ``sys.modules``: that is process-wide state, and every unit test
    runs on several threads at once. ``annotationlib`` reads the names through the annotate
    function's globals, which are this module's namespace. Source text also declares what a
    type checker or ruff would flag in this module (a plain default, a quoted annotation).
    """

    def __init__(self, source: str) -> None:
        self._module = types.ModuleType("platina_tests_fresh")
        exec(source, self._module.__dict__)

    def get(self, name: str) -> Any:
        return self._module.__dict__[name]

    def define(self, name: str, obj: object) -> None:
        self._module.__dict__[name] = obj


def declare_in_fresh_module(name: str, *body: str) -> FreshModule:
    """A fresh module with ``@value class <name>:`` and one body line per ``body`` item."""
    lines = "\n".join(f"    {line}" for line in body)
    return FreshModule(_VALUE_SOURCE.format(name=name, body=lines))


def declare_box(annotation: str) -> FreshModule:
    """A fresh module with ``@value class Box: inner: Col[<annotation>]``."""
    return declare_in_fresh_module("Box", f"inner: Col[{annotation}]")


def declare_box_with_other(annotation: str) -> FreshModule:
    """``@value class Box: inner: Col[int]; other: Col[<annotation>]``."""
    return declare_in_fresh_module("Box", "inner: Col[int]", f"other: Col[{annotation}]")


_ENTITY_BOX_SOURCE = """
from decimal import Decimal

from platina import Col, Entity, Id, pk


class Box(Entity, table="boxes"):
    id: Col[Id[Box]] = pk()
    inner: Col[{annotation}]
"""


def declare_entity_box(annotation: str) -> FreshModule:
    """A fresh module with ``class Box(Entity, table="boxes")`` whose ``inner`` is
    ``Col[<annotation>]`` (#9 part B2: ``declared_type`` on an entity owner)."""
    return FreshModule(_ENTITY_BOX_SOURCE.format(annotation=annotation))


def declare_value_defining(member: str) -> type[object]:
    """``@value class Defining`` whose body also defines ``member``, which @value generates."""
    return declare_in_fresh_module(
        "Defining", "amount: Col[Decimal]", _GENERATED_MEMBERS[member]
    ).get("Defining")


def declare_value_with_own_repr() -> Any:
    """``@value class Shown`` that defines its own ``__repr__``, which @value keeps."""
    return declare_in_fresh_module(
        "Shown", "amount: Col[Decimal]", "def __repr__(self) -> str: return 'Shown!'"
    ).get("Shown")


def declare_value_with_post_init() -> type[object]:
    """``@value class Checked`` that defines ``__post_init__``, which @value never calls."""
    return declare_in_fresh_module(
        "Checked", "amount: Col[Decimal]", "def __post_init__(self) -> None: ..."
    ).get("Checked")


_INHERITED_POST_INIT_SOURCE = """
from decimal import Decimal

from platina import Col, value


class Checking:
    def __post_init__(self) -> None: ...


@value
class Checked(Checking):
    amount: Col[Decimal]
"""


def declare_value_inheriting_post_init() -> type[object]:
    """``@value class Checked(Checking)``, where the plain base defines ``__post_init__``."""
    return FreshModule(_INHERITED_POST_INIT_SOURCE).get("Checked")


def declare_value_with_plain_default() -> type[object]:
    """``amount: Col[Decimal] = Decimal(1)``: a default not given through ``column``."""
    return declare_in_fresh_module("PlainDefault", "amount: Col[Decimal] = Decimal(1)").get(
        "PlainDefault"
    )


def declare_value_with_quoted_annotation() -> type[object]:
    """``a: "Col[int]"`` in a module without ``from __future__ import annotations``."""
    return declare_in_fresh_module("Quoted", 'a: "Col[int]"').get("Quoted")


def declare_value_with_unannotated_col() -> type[object]:
    """``x = column()`` without ``x: Col[...]``."""
    return declare_in_fresh_module("Unannotated", "x = column()").get("Unannotated")


def rejects_new_attribute(obj: object, name: str) -> bool:
    """Whether setting an attribute ``obj`` does not declare is rejected.

    Any exception counts: for a slotted frozen dataclass the type differs between CPython 3.14
    patch releases (``TypeError`` up to 3.14.4, ``FrozenInstanceError`` from 3.14.5), and the type
    is not part of the contract (ADR-0015).
    """
    try:
        setattr(obj, name, 0)
    except Exception:
        return True
    return False
