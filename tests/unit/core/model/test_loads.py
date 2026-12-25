"""Load declarations as values: what they hold and what they refuse when written (#14)."""

import pytest

from platina import Load, Profile, UsageError
from platina.core.model.loads import is_load_declaration
from tests.support.loads import places
from tests.support.relations import Item, Order, Post, User
from tests.support.usecases import untyped


def order_ref(order: Order) -> Order:
    return order


async def coroutine(order: Order) -> Order:
    return order


def generator(order: Order):
    yield order


def test_a_declaration_says_how_it_was_written_without_values():
    # when
    load = Load(Order.items.where(Item.position > 3), Order.items.count(), Order.user)
    # then
    assert repr(load) == "Load(Order.items.where(...), Order.items.count(), Order.user)"
    assert repr(Profile(Post.comments)) == "Profile(Post.comments)"


def test_a_declaration_remembers_where_it_was_written():
    # when
    declarations = [
        Load(Order.items),
        Profile(Order.items),
        Load.after(order_ref),
        Load.after(order_ref).load(Order.items),
    ]
    # then
    assert places(declarations) == [
        ("tests/unit/core/model/test_loads.py", 0),
        ("tests/unit/core/model/test_loads.py", 1),
        ("tests/unit/core/model/test_loads.py", 2),
        ("tests/unit/core/model/test_loads.py", 3),
    ]


def test_only_load_declarations_are_recognised():
    # given
    values = (Load(Order.user), Load.after(order_ref), Load, 1)
    # when
    found = tuple(map(is_load_declaration, values))
    # then
    assert found == (True, True, False, False)


def test_a_path_shows_its_nested_paths():
    # when
    path = Order.items.where(Item.position > 3).load(Item.order.load(Order.user))
    # then
    assert repr(path) == "<Order.items.where(...).load(Item.order.load(Order.user))>"


@pytest.mark.parametrize(
    ("write", "message"),
    [
        (lambda: untyped(Profile)(), "missing 1 required positional argument"),
        (lambda: untyped(Load)(Order.number), r"Load\(\.\.\.\) takes relations, not Column"),
        (lambda: untyped(Order.items).load(), "missing 1 required positional argument"),
        (lambda: untyped(Order.items).load(Item.position), "takes relations, not"),
        (lambda: untyped(Item.order).load(Order.items.count()), "loaded for the row itself"),
        (lambda: Order.items.where(*untyped([])), "missing 1 required positional argument"),
        (lambda: untyped(Order.items).where(True), "takes predicates, not bool"),
        (lambda: untyped(Load).when(1, match=2), "takes a predicate as condition, not int"),
        (lambda: untyped(Load).when(Item.position > 1, match=2), "as match=, not int"),
        (lambda: untyped(Load).after(1), "takes a function defined with `def`, not int"),
        (lambda: Load.after(lambda order: order), "defined with `def`, not .*<lambda>"),
        (lambda: untyped(Load).after(coroutine), r"Load\.after\(coroutine\) is not a plain"),
        (lambda: untyped(Load).after(generator), r"Load\.after\(generator\) is not a plain"),
        (lambda: untyped(Load).after(order_ref, missing=None), "got missing=None"),
        (lambda: untyped(Load.after(order_ref)).load(Order.items.count()), "is no path"),
        (
            lambda: Load.recursive(start=untyped(User.id), via=Order.user, max_depth=1),
            "takes relations",
        ),
        (
            lambda: Load.recursive(
                start=Order.items.where(Item.position > 1), via=Item.order, max_depth=1
            ),
            "name a relation alone",
        ),
        (
            lambda: Load.recursive(start=Order.items, via=Item.order, max_depth=0),
            r"max_depth=0\) is not an int of at least 1",
        ),
        (
            lambda: Load.recursive(start=Order.items, via=Item.order, max_depth=True),
            r"max_depth=True\) is not an int",
        ),
    ],
)
def test_a_declaration_that_makes_no_sense_is_refused_where_it_is_written(write, message):
    # when / then
    with pytest.raises((UsageError, TypeError), match=message):
        write()
