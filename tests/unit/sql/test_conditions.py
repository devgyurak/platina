"""Conditions, names and bound values in PostgreSQL's SQL (#16, design 8.2, 10.6)."""

from dataclasses import dataclass
from enum import Enum, IntEnum, StrEnum

import pytest

from platina.core.engine.dialect import CompiledSQL
from platina.core.expr.nodes import (
    And,
    Compare,
    CompareOp,
    CountAll,
    InValues,
    IsNull,
    Node,
    Not,
    Or,
    Param,
)
from platina.core.expr.refs import ColumnRef
from platina.core.schema.mapping import ColumnKind, ColumnType
from platina.sql.compiler.values import bound, bound_all
from tests.support.sql import Odd, Size, condition, odd_compiler

WORD = ColumnRef(Odd, "select")
NUMBER = ColumnRef(Odd, "Select")
RATIO = ColumnRef(Odd, "ratio")
WIDTH = ColumnRef(Odd, "size", ColumnRef(Size, "width"))
IS_NULL = IsNull(WORD, negated=False)


@pytest.mark.parametrize(
    ("op", "sql"), [("eq", "="), ("ne", "<>"), ("lt", "<"), ("le", "<="), ("gt", ">"), ("ge", ">=")]
)
def test_a_comparison_casts_its_value_to_the_type_of_the_column(op: CompareOp, sql: str):
    # when / then
    assert condition(Compare(op, NUMBER, Param(5))) == CompiledSQL(
        f't."Select" {sql} %s::bigint', (5,)
    )


@pytest.mark.parametrize(
    ("node", "sql", "params"),
    [
        (Compare("lt", RATIO, WIDTH), 't."ratio" < t."%%_width"', ()),
        (Compare("eq", WIDTH, Param(2)), 't."%%_width" = %s::double precision', (2.0,)),
        (Compare("eq", WORD, Param("a%")), 't."select" = %s::text', ("a%",)),
        (IS_NULL, 't."select" IS NULL', ()),
        (IsNull(WORD, negated=True), 't."select" IS NOT NULL', ()),
        (InValues(NUMBER, (Param(1), Param(2))), 't."Select" = ANY(%s::bigint[])', ([1, 2],)),
        (InValues(NUMBER, ()), 't."Select" = ANY(%s::bigint[])', ([],)),
        (And(()), "TRUE", ()),
        (Or(()), "FALSE", ()),
        (Not(IS_NULL), 'NOT (t."select" IS NULL)', ()),
        (
            And((Or((IS_NULL, Compare("gt", NUMBER, Param(1)))), Compare("lt", NUMBER, Param(9)))),
            '(t."select" IS NULL OR t."Select" > %s::bigint) AND t."Select" < %s::bigint',
            (1, 9),
        ),
        (Not(And((IS_NULL, IS_NULL))), 'NOT (t."select" IS NULL AND t."select" IS NULL)', ()),
    ],
)
def test_a_condition(node: Node, sql: str, params: tuple[object, ...]):
    # when / then
    assert condition(node) == CompiledSQL(sql, params)


@dataclass(frozen=True, slots=True)
class Shifted(Node):
    """A node the compiler does not know."""

    part: Node


@pytest.mark.parametrize("node", [Shifted(IS_NULL), CountAll(), Param(1)])
def test_what_is_no_condition_is_refused(node: Node):
    # when / then
    with pytest.raises(TypeError, match=f"{type(node).__name__} is not a condition"):
        condition(node)


def test_a_condition_alone_is_no_statement():
    # when / then
    with pytest.raises(TypeError, match="IsNull is not a statement"):
        odd_compiler().read(IS_NULL)


def test_every_name_is_quoted():
    # when
    compiled = odd_compiler().table(WORD)
    # then
    assert compiled == '"say ""50%%"""'


# --------------------------------------------------------------------------- values


class Plain(Enum):
    RED = "r"


class Mixed(str, Enum):  # noqa: UP042 - its str() is the member's name, which must not be stored
    RED = "r"


class Text(StrEnum):
    RED = "r"


class Level(IntEnum):
    LOW = 1


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("enum_text", Plain.RED, "r"),
        ("enum_text", Mixed.RED, "r"),
        ("enum_text", Text.RED, "r"),
        ("text", Mixed.RED, "r"),
        ("varchar", Text.RED, "r"),
        ("bigint", Level.LOW, 1),
        ("double", 1, 1.0),
        ("uuid", "any", "any"),
        ("double", None, None),
    ],
)
def test_a_value_is_bound_as_the_plain_class_of_its_column(
    kind: ColumnKind, value: object, expected: object
):
    # when
    found = bound(kind, value)
    # then
    assert found == expected
    assert type(found) is type(expected)


def test_an_array_holds_one_class():
    # when / then
    assert repr(bound_all("double", (1, 2.5, None))) == "[1.0, 2.5, None]"


def test_a_native_enum_waits_for_its_type_name():
    # when / then
    with pytest.raises(NotImplementedError, match="enum_native"):
        odd_compiler().type_name(ColumnType("enum_native", enum=Plain))
