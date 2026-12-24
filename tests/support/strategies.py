"""Hypothesis strategies for the core laws (design section 11.3).

Small and bounded on purpose: few keys and few values, so equal entities are drawn often. Every
entity is built inside ``installed(...)`` by a builder of ``tests/support/entities.py``; which
columns have no value follows from the entity drawn (``Order``: ``version`` and ``created_at``;
``Item``: its parent key; ``Counter``: its ``identity`` key); ``Slug`` declares its key after
another column. ``column_refs()`` draws nested ``ColumnRef`` values for the reference laws;
``predicate_nodes()`` draws predicate trees; ``rebound()`` and ``numbered()`` give a tree other
values.
"""

import copy
import itertools
from collections.abc import Iterator
from decimal import Decimal

from hypothesis import strategies as st

from platina import Entity
from platina.core.expr.nodes import (
    Aggregate,
    And,
    Compare,
    CountAll,
    InValues,
    IsNull,
    Node,
    Not,
    Or,
    Param,
)
from platina.core.expr.refs import ColumnRef
from tests.support.entities import (
    ORDER_KEY,
    OTHER_ORDER_KEY,
    OTHER_USER_KEY,
    USER_KEY,
    Item,
    Order,
    new_counter,
    new_item,
    new_label,
    new_order,
    new_slug,
    new_tag,
)
from tests.support.fields import Money

_keys = st.sampled_from([ORDER_KEY, OTHER_ORDER_KEY])
_words = st.sampled_from(["a", "b"])


def uuid7_entities() -> st.SearchStrategy[Entity]:
    """New entities with a client-generated key: each one has a hash."""
    return st.one_of(
        st.builds(
            new_order,
            key=_keys,
            number=_words,
            note=st.sampled_from([None, "x"]),
            amount=st.sampled_from([Decimal(1), Decimal(2)]),
            user_id=st.sampled_from([USER_KEY, OTHER_USER_KEY]),
        ),
        st.builds(new_item, key=_keys),
        st.builds(new_tag, key=_keys, label=_words),
        st.builds(new_label, key=_keys, label=_words),
        st.builds(new_slug, key=_keys, label=_words),
    )


def entities() -> st.SearchStrategy[Entity]:
    """``uuid7_entities()`` and new entities with an ``identity`` key (no key, no hash)."""
    return st.one_of(uuid7_entities(), st.builds(new_counter, name=_words))


def entities_and_others() -> st.SearchStrategy[object]:
    """Entities, values that are not entities, and ``None``: the operands ``==`` meets."""
    return st.one_of(entities(), st.integers(), st.none(), st.text(max_size=2))


_ref_owners = st.sampled_from([Order, Item, Money])
_ref_names = st.sampled_from(["total", "amount"])


def column_refs() -> st.SearchStrategy[ColumnRef]:
    """Column references nested up to a few levels, over few owners and names, so structurally
    equal references built from different objects are drawn often."""
    leaves = st.builds(ColumnRef, _ref_owners, _ref_names)
    return st.recursive(
        leaves,
        lambda parts: st.builds(ColumnRef, _ref_owners, _ref_names, parts),
        max_leaves=3,
    )


_numbers = st.integers(min_value=0, max_value=2)
_params = st.builds(Param, _numbers)


def predicate_nodes() -> st.SearchStrategy[Node]:
    """Predicate trees over few references and values, so equal trees are drawn often."""
    refs = column_refs()
    leaves = st.one_of(
        st.builds(Compare, st.sampled_from(["eq", "lt"]), refs, st.one_of(_params, refs)),
        st.builds(IsNull, refs, st.booleans()),
        st.builds(InValues, refs, st.lists(_params, max_size=2).map(tuple)),
        st.builds(Aggregate, st.sampled_from(["count", "sum", "avg", "min", "max"]), refs),
        st.builds(CountAll),
    )

    def branches(parts: st.SearchStrategy[Node]) -> st.SearchStrategy[Node]:
        several = st.lists(parts, max_size=2).map(tuple)
        return st.one_of(st.builds(And, several), st.builds(Or, several), st.builds(Not, parts))

    return st.recursive(leaves, branches, max_leaves=4)


def predicate_nodes_with_values() -> st.SearchStrategy[Node]:
    """The trees that bind at least one value."""
    return predicate_nodes().filter(lambda node: rebound(node, 99) != node)


def rebound(node: Node, value: object) -> Node:
    """``node`` with every bound value replaced by ``value`` (an ``IN`` gets one value more)."""
    return _with_values(node, itertools.repeat(value), grow=1)


def numbered(node: Node) -> tuple[Node, tuple[object, ...]]:
    """``node`` with its values replaced by 0, 1, 2, ... from left to right, and the values
    ``split`` must give for it (an ``IN`` binds one list)."""
    counter = itertools.count()
    renumbered = _with_values(node, counter, grow=0)
    return renumbered, tuple(_entries(renumbered))


def _with_values(node: Node, source: Iterator[object], *, grow: int) -> Node:
    match node:
        case Compare(op, left, Param()):
            return Compare(op, left, Param(next(source)))
        case InValues(ref, values):
            return InValues(ref, tuple(Param(next(source)) for _ in range(len(values) + grow)))
        case And(parts):
            return And(tuple(_with_values(part, source, grow=grow) for part in parts))
        case Or(parts):
            return Or(tuple(_with_values(part, source, grow=grow) for part in parts))
        case Not(part):
            return Not(_with_values(part, source, grow=grow))
        case Compare() | IsNull() | Aggregate() | CountAll():
            return node
        case _:
            raise TypeError(f"say how {type(node).__qualname__} binds values")


def _entries(node: Node) -> Iterator[object]:
    match node:
        case Compare(_, _, Param(value)):
            yield value
        case InValues(_, values):
            yield [param.value for param in values]
        case And(parts) | Or(parts):
            for part in parts:
                yield from _entries(part)
        case Not(part):
            yield from _entries(part)
        case _:
            return


def deep_copied(node: Node) -> Node:
    """An equal tree built from new objects."""
    return copy.deepcopy(node)
