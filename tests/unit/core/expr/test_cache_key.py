"""``cache_key.split``: the structure of an AST as a key, its bind values apart (#10)."""

import copy
import dataclasses
import pickle
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, StrEnum
from typing import NamedTuple

import pytest
from hypothesis import given
from hypothesis import strategies as st

from platina.core.expr.cache_key import SLOT, split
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
    server_now,
)
from platina.core.expr.refs import ColumnRef, RelationRef
from tests.support.comparisons import Ledger, Sheet
from tests.support.fields import Money
from tests.support.strategies import (
    deep_copied,
    numbered,
    predicate_nodes,
    predicate_nodes_with_values,
    rebound,
)

REF = ColumnRef(Sheet, "count")
OTHER = ColumnRef(Ledger, "count")
AMOUNT = ColumnRef(Sheet, "total", ColumnRef(Money, "amount"))
CURRENCY = ColumnRef(Sheet, "total", ColumnRef(Money, "currency"))
FIVE = Compare("eq", REF, Param(5))
NULL = IsNull(REF, False)
PRED = Sheet.count == 5


class Side(Enum):
    LEFT = 1


class Tone(StrEnum):
    SOFT = "soft"


@dataclass(frozen=True, slots=True)
class Clamp(Node):
    """A user-defined node that follows the node rules and registers nothing."""

    part: Node
    unit: str


@dataclass(frozen=True, slots=True)
class Between(Node):
    """Binds a value, then every value of a tuple, then another."""

    low: Param
    middle: tuple[Param, ...]
    high: Param


@dataclass(frozen=True, slots=True)
class Holder(Node):
    """Holds whatever a test gives it."""

    held: object


@dataclass(frozen=True, slots=True)
class NotIn(InValues):
    """A subclass of a node that ``split`` treats specially, with a field of its own."""

    strict: bool


@dataclass(frozen=True, slots=True)
class TypedParam(Param):
    cast: str


class Pair(NamedTuple):
    left: int
    right: int


@given(predicate_nodes())
def test_equal_trees_have_equal_hashes_and_keys(node):
    # given
    twin = deep_copied(node)
    # when
    keys = split(node).key, split(twin).key
    # then
    assert (node == twin, hash(node) == hash(twin)) == (True, True)
    assert (keys[0] == keys[1], hash(keys[0]) == hash(keys[1])) == (True, True)


@given(predicate_nodes_with_values(), st.sampled_from([7, "x", 1.5, [1]]))
def test_bind_values_are_not_part_of_the_key(node, value):
    # when
    other = rebound(node, value)
    # then
    assert split(node).key == split(other).key


@given(predicate_nodes(), predicate_nodes())
def test_trees_with_equal_keys_and_values_are_equal(left, right):
    # when
    same_split = split(left) == split(right)
    # then
    assert same_split == (left == right)


@given(predicate_nodes_with_values())
def test_values_come_in_field_order_depth_first(node):
    # given
    tree, expected = numbered(node)
    # when
    values = split(tree).values
    # then
    assert values == expected


VALUES = (Param(1),)
DIFFERENT = {
    "op": (FIVE, Compare("ne", REF, Param(5))),
    "owner": (FIVE, Compare("eq", OTHER, Param(5))),
    "column-operand": (FIVE, Compare("eq", REF, REF)),
    "null-negated": (IsNull(REF, True), IsNull(REF, False)),
    "null-column": (IsNull(REF, True), IsNull(OTHER, True)),
    "in-column": (InValues(REF, VALUES), InValues(OTHER, VALUES)),
    "in-and-compare": (InValues(REF, VALUES), FIVE),
    "path-part": (IsNull(AMOUNT, False), IsNull(CURRENCY, False)),
    "path-and-whole": (IsNull(AMOUNT, False), IsNull(ColumnRef(Sheet, "total"), False)),
    "not": (FIVE, Not(FIVE)),
    "and-of-one": (FIVE, And((FIVE,))),
    "and-count": (And((FIVE,)), And((FIVE, FIVE))),
    "and-or": (And((FIVE,)), Or((FIVE,))),
    "and-order": (And((FIVE, NULL)), And((NULL, FIVE))),
    "and-nesting": (And((And((FIVE, NULL)), NULL)), And((FIVE, And((NULL, NULL))))),
    "aggregate-function": (Aggregate("sum", REF), Aggregate("max", REF)),
    "aggregate-column": (Aggregate("sum", REF), Aggregate("sum", OTHER)),
    "count-all": (CountAll(), Aggregate("count", REF)),
    "now": (server_now(), CountAll()),
    "user-constant": (Clamp(FIVE, "day"), Clamp(FIVE, "hour")),
    "user-part": (Clamp(FIVE, "day"), Clamp(NULL, "day")),
    "subclass": (InValues(REF, VALUES), NotIn(REF, VALUES, False)),
    "subclass-field": (NotIn(REF, VALUES, True), NotIn(REF, VALUES, False)),
    "param-subclass": (Clamp(Param(1), "day"), Clamp(TypedParam(1, "int4"), "day")),
    "param-subclass-field": (TypedParam(1, "int4"), TypedParam(1, "text")),
    "bool-and-int": (Holder(1), Holder(True)),
    "enum-and-str": (Holder(Tone.SOFT), Holder("soft")),
}


@pytest.mark.parametrize(("left", "right"), DIFFERENT.values(), ids=DIFFERENT)
@pytest.mark.parametrize(
    "within",
    [lambda node: node, Not, lambda node: And((NULL, node)), lambda node: Clamp(node, "day")],
    ids=["alone", "not", "and", "user-node"],
)
def test_a_different_structure_has_a_different_key(left, right, within):
    # when
    keys = split(within(left)).key, split(within(right)).key
    # then
    assert keys[0] != keys[1]


@pytest.mark.parametrize(
    ("node", "values"),
    [
        (FIVE, (5,)),
        (Param(5), (5,)),
        (TypedParam(5, "int4"), (5,)),
        (And((FIVE, Not(Compare("lt", REF, Param(6))))), (5, 6)),
        (And((FIVE, FIVE)), (5, 5)),
        (InValues(REF, (Param(1), Param(2))), ([1, 2],)),
        (InValues(REF, ()), ([],)),
        (NotIn(REF, (Param(1),), True), ([1],)),
        (Compare("eq", REF, OTHER), ()),
        (Clamp(FIVE, "day"), (5,)),
        (Between(Param(1), (Param(2), Param(3)), Param(4)), (1, 2, 3, 4)),
    ],
    ids=[
        "compare",
        "param",
        "param-subclass",
        "tree",
        "same-value-twice",
        "in",
        "empty-in",
        "in-subclass",
        "columns",
        "user-node",
        "user-tuple",
    ],
)
def test_split_gives_the_values_in_field_order(node, values):
    # when
    result = split(node)
    # then
    assert result.values == values


@pytest.mark.parametrize(("left", "right"), [(1, 1.0), (Tone.SOFT, "soft")], ids=["int", "enum"])
def test_equal_values_of_two_types_come_from_the_node_in_hand(left, right):
    # given
    nodes = Compare("eq", REF, Param(left)), Compare("eq", REF, Param(right))
    # when
    first, second = split(nodes[0]), split(nodes[1])
    # then
    assert first.key == second.key
    assert (type(first.values[0]), type(second.values[0])) == (type(left), type(right))


def test_an_unhashable_value_does_not_make_the_key_unhashable():
    # when
    result = split(Compare("eq", REF, Param([1])))
    # then
    assert isinstance(hash(result.key), int)


@pytest.mark.parametrize(
    "held",
    [["a"], {"a": 1}, frozenset({Param(1)}), 1.5, Decimal(1), PRED, Pair(1, 2), (1, [2])],
    ids=[
        "list",
        "dict",
        "frozenset",
        "float",
        "decimal",
        "predicate",
        "named-tuple",
        "nested-list",
    ],
)
def test_a_field_that_breaks_the_node_rules_is_rejected(held):
    # when / then
    with pytest.raises(TypeError, match=r"Holder\.held holds \w+; a node's field holds"):
        split(Not(Holder(held)))


@pytest.mark.parametrize(
    "held",
    [
        "a",
        b"a",
        1,
        True,
        None,
        Tone.SOFT,
        Side.LEFT,
        Sheet,
        REF,
        RelationRef(Sheet, "rows"),
        (REF, "a"),
    ],
    ids=repr,
)
def test_a_constant_of_the_text_is_part_of_the_key(held):
    # when
    keys = split(Holder(held)).key, split(Holder(held)).key, split(Holder("other")).key
    # then
    assert (keys[0] == keys[1], keys[0] == keys[2]) == (True, False)


@pytest.mark.parametrize(
    "items",
    [(TypedParam(1, "int4"),), (REF,), [Param(1)], (Param(1), 2), Param(1)],
    ids=["param-subclass", "column", "list", "bare-value", "no-tuple"],
)
def test_in_takes_a_tuple_of_plain_params_only(items):
    # when / then
    with pytest.raises(TypeError, match=r"InValues\.values holds \w+; it is a tuple of Param"):
        split(InValues(REF, items))


@pytest.mark.parametrize(
    "node", [Node(), PRED, 5, (Param(1),)], ids=["bare-node", "predicate", "int", "tuple"]
)
def test_what_is_not_an_ast_node_is_rejected(node):
    # when / then
    with pytest.raises(TypeError, match="is not a dataclass deriving from Node"):
        split(node)


@pytest.mark.parametrize("copied", [copy.deepcopy, lambda key: pickle.loads(pickle.dumps(key))])
def test_a_copied_key_is_equal(copied):
    # given
    key = split(FIVE).key
    # when
    twin = copied(key)
    # then
    assert (twin == key, hash(twin) == hash(key)) == (True, True)


@pytest.mark.parametrize("field", ["key", "values"])
def test_a_split_is_frozen(field):
    # given
    result = split(FIVE)
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(result, field, ())


def test_the_slot_is_shown_by_name():
    # when
    text = repr(SLOT)
    # then
    assert text == "SLOT"
