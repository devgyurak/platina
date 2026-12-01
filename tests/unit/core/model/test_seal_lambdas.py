"""Seal calls the specifier lambdas (#9 part E2, decision 8: maintainer 2026-12-01).

Seal calls ``fk(target)``, ``parent_fk(target)``, ``many_to_one(via=)``, the ``one_to_many`` /
``owns_many`` target and ``order_by`` and ``@event(aggregate=)``. Any ``Exception`` a lambda
raises becomes a ``SealError`` whose message names the declaration and the original exception
type (``"... raised NameError: ..."``), with the original as ``__cause__`` and ``location=`` the
lambda's ``SourceLocation``: ``file`` is the path from the top-level package derived from the
lambda's ``__module__`` and ``co_filename`` (``shop/billing/models.py``), the bare file name when
the path does not end with the module's path; ``line`` is ``co_firstlineno``; ``function`` the
lambda's ``__qualname__``. A ``BaseException`` that is not an ``Exception``
(``KeyboardInterrupt``) propagates unchanged. The ``aggregate=`` lambda of an event belongs to no
field (``field=None``).

What a lambda returns is user code too: reading a column reference from it may raise (any
``Exception`` becomes a ``SealError`` chaining it), and a message names a returned object by its
type (``an Unprintable``), never by its ``repr``.
"""

import pytest

from platina import SealError, SourceLocation
from tests.support.seal import (
    NOTE,
    OBJECTS,
    OWNS_THINGS,
    event_module,
    event_source,
    line_of,
    seal_modules,
    thing_module,
    thing_source,
)

FAILING = pytest.mark.parametrize(
    ("lines", "root", "after", "entity", "field"),
    [
        (("user_id: Col[Id[User]] = fk(lambda: Missing)",), (), "", "Thing", "user_id"),
        (
            ("root_id: Col[Id[Root]] = parent_fk(lambda: Missing)",),
            (OWNS_THINGS,),
            "",
            "Thing",
            "root_id",
        ),
        (("user: Rel[User] = many_to_one(via=lambda: Missing.user_id)",), (), "", "Thing", "user"),
        (
            ("notes: Rel[list[Note]] = one_to_many(lambda: Missing.thing_id)",),
            (),
            NOTE,
            "Thing",
            "notes",
        ),
        (
            (
                "notes: Rel[list[Note]] = one_to_many(lambda: Note.thing_id, "
                "order_by=lambda: Missing.position)",
            ),
            (),
            NOTE,
            "Thing",
            "notes",
        ),
        (
            ("root_id: Col[Id[Root]] = parent_fk(lambda: Root)",),
            ("things: Owned[list[Thing]] = owns_many(lambda: Missing.root_id)",),
            "",
            "Root",
            "things",
        ),
        (
            ("root_id: Col[Id[Root]] = parent_fk(lambda: Root)", "position: Col[int]"),
            (
                "things: Owned[list[Thing]] = owns_many(lambda: Thing.root_id, "
                "order_by=lambda: Missing.position)",
            ),
            "",
            "Root",
            "things",
        ),
    ],
    ids=[
        "fk",
        "parent-fk",
        "many-to-one-via",
        "one-to-many-target",
        "one-to-many-order-by",
        "owns-many-target",
        "owns-many-order-by",
    ],
)


@FAILING
def test_seal_specifier_lambda_raising_becomes_seal_error_naming_the_declaration(
    lines, root, after, entity, field
):
    # given
    module = thing_module(*lines, root=root, after=after)
    # when / then
    with pytest.raises(SealError, match="raised NameError") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.__dict__[entity], field)


@FAILING
def test_seal_specifier_lambda_raising_chains_the_original_exception(
    lines, root, after, entity, field
):
    # given
    module = thing_module(*lines, root=root, after=after)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, NameError)


@FAILING
def test_seal_specifier_lambda_raising_points_at_the_lambda(lines, root, after, entity, field):
    # given
    source = thing_source(*lines, root=root, after=after)
    module = thing_module(
        *lines,
        root=root,
        after=after,
        name="shop.billing.models",
        file="/work/src/shop/billing/models.py",
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="shop/billing/models.py",
        line=line_of(source, "Missing"),
        function=f"{entity}.<lambda>",
    )


def test_seal_specifier_lambda_raising_names_the_declaring_field_in_the_message():
    # given
    module = thing_module("user_id: Col[Id[User]] = fk(lambda: Missing)")
    # when / then
    with pytest.raises(SealError, match=r"Thing\.user_id") as raised:
        seal_modules(module)
    assert "Missing" in str(raised.value.args[0])


@pytest.mark.parametrize(
    ("line", "error", "name"),
    [
        ("user_id: Col[Id[User]] = fk(lambda: Missing)", NameError, "NameError"),
        ("user_id: Col[Id[User]] = fk(lambda: User.missing)", AttributeError, "AttributeError"),
        ("user_id: Col[Id[User]] = fk(lambda: 1 // 0)", ZeroDivisionError, "ZeroDivisionError"),
        (
            "user: Rel[User] = many_to_one(via=lambda: User.missing)",
            AttributeError,
            "AttributeError",
        ),
    ],
    ids=["name-error", "attribute-error", "zero-division", "many-to-one-attribute-error"],
)
def test_seal_specifier_lambda_raising_any_exception_names_its_type(line, error, name):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match=f"raised {name}") as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, error)


@pytest.mark.parametrize(
    "line",
    [
        "user_id: Col[Id[User]] = fk(lambda: interrupt())",
        "user: Rel[User] = many_to_one(via=lambda: interrupt())",
    ],
    ids=["fk", "many-to-one"],
)
def test_seal_specifier_lambda_raising_keyboard_interrupt_propagates(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(KeyboardInterrupt):
        seal_modules(module)


def test_seal_event_aggregate_lambda_raising_becomes_seal_error():
    # given
    module = event_module("Missing.root_id", "root_id: Col[Id[Root]]")
    # when / then
    with pytest.raises(SealError, match="raised NameError") as raised:
        seal_modules(module)
    assert (raised.value.entity, isinstance(raised.value.__cause__, NameError)) == (
        module.Shipped,
        True,
    )


def test_seal_event_aggregate_lambda_raising_names_no_field():
    # given
    module = event_module("Missing.root_id", "root_id: Col[Id[Root]]")
    # when / then
    with pytest.raises(SealError, match=r"^Shipped: @event\(aggregate=\.\.\.\) raised") as raised:
        seal_modules(module)
    assert raised.value.field is None


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("user: Rel[User] = many_to_one(via=lambda: Boom())", "user"),
        ("notes: Rel[list[Note]] = one_to_many(lambda: Boom())", "notes"),
        (
            "notes: Rel[list[Note]] = one_to_many(lambda: Note.thing_id, order_by=lambda: Boom())",
            "notes",
        ),
    ],
    ids=["many-to-one-via", "one-to-many-target", "order-by"],
)
def test_seal_lambda_result_raising_on_attribute_access_becomes_seal_error(line, field):
    # given: Boom.__getattr__ raises RuntimeError
    module = thing_module(line, after=NOTE + OBJECTS)
    # when / then
    with pytest.raises(SealError, match="raised RuntimeError") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, field)


def test_seal_lambda_result_raising_on_attribute_access_points_at_the_users_lambda():
    # given
    line = "user: Rel[User] = many_to_one(via=lambda: Boom())"
    module = thing_module(line, after=OBJECTS)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="<string>",
        line=line_of(thing_source(line, after=OBJECTS), "Boom()"),
        function="Thing.<lambda>",
    )


def test_seal_lambda_result_raising_on_attribute_access_chains_the_original_exception():
    # given
    module = thing_module("user: Rel[User] = many_to_one(via=lambda: Boom())", after=OBJECTS)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, RuntimeError)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (
            "user_id: Col[Id[User]] = fk(lambda: Unprintable())",
            "Thing.user_id: fk(...) returns an Unprintable, not an entity class",
        ),
        (
            "user: Rel[User] = many_to_one(via=lambda: Unprintable())",
            "Thing.user: many_to_one(...) target returns an Unprintable, not a column",
        ),
    ],
    ids=["fk", "many-to-one-via"],
)
def test_seal_lambda_result_is_named_by_its_type_never_by_its_repr(line, message):
    # given: Unprintable.__repr__ raises ValueError
    module = thing_module(line, after=OBJECTS)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert str(raised.value.args[0]) == message


def test_seal_event_aggregate_lambda_raising_points_at_the_module_level_lambda():
    # given
    source = event_source("Missing.root_id", "root_id: Col[Id[Root]]")
    module = event_module("Missing.root_id", "root_id: Col[Id[Root]]")
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="<string>", line=line_of(source, "Missing"), function="<lambda>"
    )


@pytest.mark.parametrize(
    ("name", "file", "shown"),
    [
        ("shop.billing.models", "/work/src/shop/billing/models.py", "shop/billing/models.py"),
        ("models", "/work/src/models.py", "models.py"),
        ("shop.billing.models", "/work/build/generated_7.py", "generated_7.py"),
        ("shop.billing.models", "/work/src/other/billing/models.py", "models.py"),
        ("shop.billing.models", "<string>", "<string>"),
        ("shop.billing", "/work/src/shop/billing/__init__.py", "shop/billing/__init__.py"),
        ("shop.models", "/x/myshop/models.py", "models.py"),
        (
            "shop.billing.models",
            "C:\\work\\src\\shop\\billing\\models.py",
            "shop/billing/models.py",
        ),
        ("shop.models", "shop/models.py", "shop/models.py"),
    ],
    ids=[
        "package-path",
        "top-level-module",
        "other-file",
        "other-package",
        "pseudo-file",
        "package-init",
        "longer-directory-name",
        "windows-path",
        "relative-path",
    ],
)
def test_seal_lambda_location_file_is_the_path_from_the_top_level_package(name, file, shown):
    # given
    line = "user_id: Col[Id[User]] = fk(lambda: Missing)"
    module = thing_module(line, name=name, file=file)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file=shown, line=line_of(thing_source(line), "Missing"), function="Thing.<lambda>"
    )
