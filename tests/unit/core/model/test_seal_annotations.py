"""Seal evaluates every field annotation (#9 part E2: F2; #9 comment 7276136550).

Seal evaluates each field annotation of an entity, a value and an event in ``Format.VALUE``. An
undefined name is a ``SealError`` naming it, with the ``NameError`` as ``__cause__``. Then it
walks the evaluated type to the end - through generic arguments and PEP 695 ``type`` alias
values - and a ``str`` or an ``annotationlib.ForwardRef`` still in it is a ``SealError``
"quotes a type", which class creation could not see: ``Col[Box["Later"]]`` with ``Box``
defined after the class, ``type QB = Annotated["int", 7]`` with ``Col[QB]``. ``Literal[...]``
arguments and ``Annotated`` metadata are not types and are not walked; a ``NewType``'s supertype
is. The error names the declaring class (``entity``) and the field - the first field whose
annotation fails on its own, whatever it raised (``NameError``, ``TypeError``). A ``type`` alias
whose value names an undefined name is a ``SealError`` with the ``NameError`` as ``__cause__``; a
recursive alias has no column type and never recurses without end.
"""

import pytest

from platina import SealError
from tests.support.seal import (
    WRAP,
    aliased_thing_module,
    event_module,
    later_box_module,
    quoted_alias_module,
    seal_modules,
    thing_module,
    value_module,
)


def test_seal_annotation_naming_an_undefined_name_raises_seal_error_naming_it():
    # given
    module = thing_module("x: Col[Later]")
    # when / then
    with pytest.raises(SealError, match="Later") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


def test_seal_annotation_naming_an_undefined_name_hint_says_where_to_define_it():
    # given
    module = thing_module("a: Col[int]", "x: Col[Later]")
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.hint == "define or import Later in shop.models"


@pytest.mark.parametrize(
    ("lines", "after", "error"),
    [
        (("a: Col[int]", "x: Col[Later]"), "", NameError),
        (("a: Col[int]", "x: Col[Wrap[int, str]]"), WRAP, TypeError),
        (("a: Col[int]", "x: Col[Id[Wrap[int, str]]]"), WRAP, TypeError),
    ],
    ids=["name-error", "type-error", "nested-type-error"],
)
def test_seal_annotation_that_fails_to_evaluate_names_the_failing_field(lines, after, error):
    # given: Wrap is generic over one parameter, defined after Thing
    module = thing_module(*lines, after=after)
    # when / then
    with pytest.raises(SealError, match=error.__name__) as raised:
        seal_modules(module)
    assert (raised.value.field, isinstance(raised.value.__cause__, error)) == ("x", True)


def test_seal_annotation_naming_an_undefined_name_chains_the_name_error():
    # given
    module = thing_module("x: Col[Id[Later]]")
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, NameError)


def test_seal_quote_inside_a_generic_defined_after_the_class_raises_seal_error():
    # given: inner: Col[Box["Later"]], Box defined after Thing
    module = later_box_module()
    # when / then
    with pytest.raises(SealError, match="quotes a type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "inner")


def test_seal_quote_inside_a_type_alias_raises_seal_error():
    # given: type QB = Annotated["int", 7]; inner: Col[QB]
    module = quoted_alias_module()
    # when / then
    with pytest.raises(SealError, match="quotes a type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "inner")


@pytest.mark.parametrize(
    ("alias", "value"),
    [
        ("Listed", 'list["int"]'),
        ("Maybe", 'Annotated["int", 7] | None'),
        ("Outer", 'Inner | None\ntype Inner = Annotated["int", 7]'),
    ],
    ids=["generic-argument", "union-member", "alias-in-an-alias"],
)
def test_seal_quote_anywhere_in_an_alias_value_raises_seal_error(alias, value):
    # given
    module = aliased_thing_module(alias, value)
    # when / then
    with pytest.raises(SealError, match="quotes a type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "inner")


def test_seal_quote_inside_a_newtype_raises_seal_error():
    # given
    module = thing_module(
        "x: Col[Listed]",
        after='\n\nfrom typing import NewType\n\nListed = NewType("Listed", list["int"])\n',
    )
    # when / then
    with pytest.raises(SealError, match="quotes a type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


def test_seal_type_alias_naming_an_undefined_name_raises_seal_error_chaining_the_name_error():
    # given
    module = aliased_thing_module("Bad", "Undefined")
    # when / then
    with pytest.raises(SealError, match="Bad") as raised:
        seal_modules(module)
    assert (raised.value.field, isinstance(raised.value.__cause__, NameError)) == ("inner", True)


@pytest.mark.parametrize(
    ("alias", "value"),
    [("Echo", "Echo"), ("Grows", "int | Grows"), ("Loop", "Annotated[Loop, 1]")],
    ids=["itself", "union-with-itself", "annotated-itself"],
)
def test_seal_recursive_type_alias_has_no_column_type(alias, value):
    # given
    module = aliased_thing_module(alias, value)
    # when / then
    with pytest.raises(SealError, match="has no column type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "inner")


@pytest.mark.parametrize(
    "line",
    [
        'x: Col[Annotated[int, "doc"]]',
        'x: Col[Annotated[int, "doc"] | None] = column(default=None)',
    ],
    ids=["annotated", "nullable-annotated"],
)
def test_seal_does_not_walk_annotated_metadata(line):
    # given
    module = thing_module(line)
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).columns[1].name == "x"


def test_seal_does_not_walk_literal_arguments_so_a_literal_is_a_missing_column_type():
    # given
    module = thing_module('x: Col[Literal["a", "b"]]')
    # when / then
    with pytest.raises(SealError, match="has no column type"):
        seal_modules(module)


def test_seal_checks_annotations_before_column_types():
    # given: a has no column type, b names an undefined name
    module = thing_module("a: Col[object]", "b: Col[Later]")
    # when / then
    with pytest.raises(SealError, match="Later") as raised:
        seal_modules(module)
    assert raised.value.field == "b"


def test_seal_value_annotation_naming_an_undefined_name_raises_seal_error():
    # given
    module = value_module("x: Col[Later]")
    # when / then
    with pytest.raises(SealError, match="Later") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Extra, "x")


def test_seal_event_annotation_naming_an_undefined_name_raises_seal_error():
    # given
    module = event_module("Shipped.root_id", "root_id: Col[Id[Root]]", "note: Col[Later]")
    # when / then
    with pytest.raises(SealError, match="Later") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Shipped, "note")


def test_seal_event_annotation_quoting_a_type_raises_seal_error():
    # given: inner: Col[Wrap["Later"]], the generic Wrap defined after Shipped
    module = event_module(
        "Shipped.root_id", "root_id: Col[Id[Root]]", 'inner: Col[Wrap["Later"]]', after=WRAP
    )
    # when / then
    with pytest.raises(SealError, match="quotes a type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Shipped, "inner")
