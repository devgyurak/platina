"""Seal records an entity's indexes, checks and invariants in the sealed map (#9 part E3,
maintainer 2026-12-01).

``EntityInfo.indexes`` holds an ``IndexInfo(terms)`` per ``Meta.indexes`` entry, each term an
``IndexTerm(path, descending)`` with the column's field path (two names for a path into an
embedded value); ``EntityInfo.checks`` a ``CheckInfo(node)`` per ``Meta.checks`` entry, the
predicate's AST node; ``EntityInfo.invariants`` an ``InvariantInfo(name, fields)`` per
``@invariant`` method in class-body order, ``fields`` the field paths (one name for a whole
embedded value). Each is in declaration order and is ``()`` for an entity without them.
"""

from decimal import Decimal

from platina.core.expr.nodes import Compare, Param
from platina.core.expr.refs import ColumnRef
from platina.core.schema.entities import CheckInfo, IndexInfo, IndexTerm, InvariantInfo
from tests.support.constraints import (
    checks,
    design_shop_module,
    indexes,
    invariant_method,
    meta,
    thing_module,
)
from tests.support.seal import seal_modules


def test_seal_maps_the_design_examples_index():
    # given
    shop = design_shop_module()
    # when
    info = seal_modules(shop).entity(shop.Order)
    # then
    assert info.indexes == (
        IndexInfo(terms=(IndexTerm(("user_id",), False), IndexTerm(("created_at",), True))),
    )


def test_seal_maps_the_design_examples_check():
    # given
    shop = design_shop_module()
    # when
    info = seal_modules(shop).entity(shop.Order)
    # then
    assert info.checks == (
        CheckInfo(
            node=Compare(
                "ge",
                ColumnRef(shop.Order, "total", ColumnRef(shop.Money, "amount")),
                Param(Decimal(0)),
            )
        ),
    )


def test_seal_maps_the_design_examples_invariant():
    # given
    shop = design_shop_module()
    # when
    info = seal_modules(shop).entity(shop.Order)
    # then
    assert info.invariants == (
        InvariantInfo(name="paid_requires_total", fields=(("status",), ("total",))),
    )


def test_seal_maps_no_constraints_for_an_entity_without_them():
    # given
    shop = design_shop_module()
    # when
    info = seal_modules(shop).entity(shop.Item)
    # then
    assert (info.indexes, info.checks, info.invariants) == ((), (), ())


def test_seal_maps_indexes_in_meta_order_with_paths_and_directions():
    # given
    module = thing_module(
        meta(indexes("(Thing.b.desc(), Thing.a)", "(Thing.total.path(Money.amount).desc(),)"))
    )
    # when
    info = seal_modules(module).entity(module.Thing)
    # then
    assert info.indexes == (
        IndexInfo(terms=(IndexTerm(("b",), True), IndexTerm(("a",), False))),
        IndexInfo(terms=(IndexTerm(("total", "amount"), True),)),
    )


def test_seal_maps_checks_in_meta_order():
    # given
    module = thing_module(meta(checks("Thing.b >= 1", "Thing.a < Thing.b")))
    # when
    info = seal_modules(module).entity(module.Thing)
    # then
    assert info.checks == (
        CheckInfo(node=Compare("ge", ColumnRef(module.Thing, "b"), Param(1))),
        CheckInfo(node=Compare("lt", ColumnRef(module.Thing, "a"), ColumnRef(module.Thing, "b"))),
    )


def test_seal_maps_invariants_in_class_body_order_with_field_paths():
    # given
    module = thing_module(
        invariant_method("zeta", "(Thing.total.path(Money.amount), Thing.b)"),
        invariant_method("alpha", "(Thing.total,)"),
    )
    # when
    info = seal_modules(module).entity(module.Thing)
    # then
    assert info.invariants == (
        InvariantInfo(name="zeta", fields=(("total", "amount"), ("b",))),
        InvariantInfo(name="alpha", fields=(("total",),)),
    )
