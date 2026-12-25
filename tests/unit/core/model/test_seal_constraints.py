"""Seal checks an entity's indexes, checks and ``@invariant`` fields (#9 part E3, maintainer
2026-12-01).

Every lambda runs under E2's wrapping: any ``Exception`` becomes a ``SealError`` naming the
declaration and the original type, with the original as ``__cause__`` and the lambda's location
(a ``Meta`` lambda's function is ``Thing.Meta.<lambda>``, an ``@invariant`` one's
``Thing.<lambda>``); a ``BaseException`` that is not an ``Exception`` propagates. An error about
what a lambda returned carries the lambda's location too. Every error names the entity
(``entity=``), the invariant method for an invariant (``field=``, ``None`` for an index or a
check) and has a hint. A lambda raising a ``PlatinaError`` (a ``UsageError`` from ``Thing.total ==
1`` or ``Thing.a == None``) gives a ``SealError`` holding the inner message only - its string has
exactly one "Fix:" line - and the inner hint, with the inner error as ``__cause__``. Two checks
that cannot be compared (each holding ``Decimal("sNaN")``) are a ``SealError`` with the
``InvalidOperation`` as ``__cause__``, never a raw ``decimal.InvalidOperation``.

An element whose ``__platina_ref__`` access raises is a ``SealError`` naming the original type,
with the original as ``__cause__`` and the lambda's location. A second identical index or check
is reported at the second one's lambda.

- ``Index``: a tuple of columns or orderings of the entity (a path's owner is the entity), not
  empty, no relation (not a column), no whole embedded value (the hint names ``.path(...)``), no
  column twice whatever the direction, at most 32 columns (PostgreSQL 18.6), and no two identical
  indexes (same columns, directions and order) in one ``Meta``.
  An index of the primary key alone is accepted.
- ``Check``: a ``Pred`` whose every ``ColumnRef`` is the entity's, and no two identical checks.
  An always-false ``Thing.a.in_(*[])`` and a column compared with itself are accepted on purpose.
- ``@invariant(fields=...)``: a non-empty tuple of the entity's columns - a whole embedded value
  and a path included - but no relation (not a column), no parent key, primary key or version
  column (``.to()`` refuses them, so there is nothing to protect), and no field twice: the same
  field twice "names Thing.a twice", a whole embedded value and one of its parts names both and
  says they overlap. Every invariant error is labelled with the method: "Thing.rule:
  @invariant(fields=...) ...".
"""

from decimal import InvalidOperation

import pytest

from platina import SealError, SourceLocation, UsageError
from tests.support.constraints import (
    TRAP,
    USER_RELATION,
    checks,
    indexes,
    invariant_method,
    mentions,
    meta,
    thing_module,
    thing_source,
    wide_module,
)
from tests.support.seal import line_of, seal_modules

# --------------------------------------------------------------------------- accepted


@pytest.mark.parametrize(
    "block",
    [
        meta(indexes("(Thing.a,)")),
        meta(indexes("(Thing.a, Thing.b.desc())")),
        meta(indexes("(Thing.maybe.desc(), Thing.name)")),
        meta(indexes("(Thing.total.path(Money.amount), Thing.total.path(Money.currency))")),
        meta(indexes("(Thing.root_id, Thing.id.desc())")),
        meta(indexes("(Thing.a, Thing.b)", "(Thing.b, Thing.a)")),
        meta(indexes("(Thing.a, Thing.b)", "(Thing.a, Thing.b.desc())")),
        meta(checks("Thing.a >= 0")),
        meta(checks("Thing.a < Thing.b")),
        meta(checks("Thing.maybe.is_null()")),
        meta(checks("Thing.name.in_('a', 'b')")),
        meta(checks("Thing.total.path(Money.amount) >= Decimal(0)")),
        meta(checks("Thing.a >= 0", "Thing.a >= 1")),
        invariant_method("rule", "(Thing.a,)"),
        invariant_method("rule", "(Thing.a, Thing.b, Thing.maybe)"),
        invariant_method("rule", "(Thing.total,)"),
        invariant_method("rule", "(Thing.total.path(Money.amount),)"),
        invariant_method(
            "rule", "(Thing.total.path(Money.amount), Thing.total.path(Money.currency))"
        ),
        meta(checks("Thing.a.in_(*[])")),
        meta(indexes("(Thing.id,)")),
        meta(checks("Thing.a == Thing.a")),
    ],
    ids=[
        "index-one-column",
        "index-with-an-ordering",
        "index-nullable-ordering",
        "index-of-paths",
        "index-of-keys",
        "indexes-in-another-order",
        "indexes-in-another-direction",
        "check-against-a-value",
        "check-against-a-column",
        "check-null-test",
        "check-in",
        "check-on-a-path",
        "checks-of-other-values",
        "invariant-one-column",
        "invariant-columns",
        "invariant-whole-embedded-value",
        "invariant-path",
        "invariant-two-parts",
        "check-always-false-in",
        "index-of-the-primary-key-alone",
        "check-column-against-itself",
    ],
)
def test_seal_accepts_well_formed_constraints(block):
    # given
    module = thing_module(block)
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).cls is module.Thing


def test_seal_accepts_an_index_of_32_columns():
    # given
    module = wide_module(32)
    # when
    sealed = seal_modules(module)
    # then
    assert len(sealed.entity(module.Wide).indexes[0].terms) == 32


# --------------------------------------------------------------------------- rejected

REJECTED = pytest.mark.parametrize(
    ("block", "field"),
    [
        (meta(indexes("Thing.a")), None),
        (meta(indexes("[Thing.a]")), None),
        (meta(indexes("(Thing.a, 1)")), None),
        (meta(indexes("(Thing.a, 'b')")), None),
        (meta(indexes("(Thing.a == 1,)")), None),
        (meta(indexes("()")), None),
        (meta(indexes("(Thing.total,)")), None),
        (meta(indexes("(Thing.a, Thing.a)")), None),
        (meta(indexes("(Thing.a, Thing.a.desc())")), None),
        (
            meta(
                indexes("(Thing.total.path(Money.amount), Thing.total.path(Money.amount).desc())")
            ),
            None,
        ),
        (meta(indexes("(Thing.a, Thing.b.desc())", "(Thing.a, Thing.b.desc())")), None),
        (USER_RELATION + "\n\n" + meta(indexes("(Thing.user,)")), None),
        (meta(checks("Thing.a")), None),
        (meta(checks("True")), None),
        (meta(checks("Thing.a.desc()")), None),
        (meta(checks("Thing.a >= 0", "Thing.a >= 0")), None),
        (invariant_method("rule", "Thing.a"), "rule"),
        (invariant_method("rule", "[Thing.a]"), "rule"),
        (invariant_method("rule", "(Thing.a == 1,)"), "rule"),
        (invariant_method("rule", "(Thing.a.desc(),)"), "rule"),
        (invariant_method("rule", "(1,)"), "rule"),
        (invariant_method("rule", "()"), "rule"),
        (invariant_method("rule", "(Thing.root_id,)"), "rule"),
        (invariant_method("rule", "(Thing.id,)"), "rule"),
        (invariant_method("rule", "(Thing.v,)"), "rule"),
        (invariant_method("rule", "(Thing.a, Thing.a)"), "rule"),
        (invariant_method("rule", "(Thing.total, Thing.total.path(Money.amount))"), "rule"),
        (invariant_method("rule", "(Thing.total.path(Money.amount), Thing.total)"), "rule"),
        (
            invariant_method(
                "rule", "(Thing.total.path(Money.amount), Thing.total.path(Money.amount))"
            ),
            "rule",
        ),
        (USER_RELATION + "\n\n" + invariant_method("rule", "(Thing.user,)"), "rule"),
    ],
    ids=[
        "index-not-a-tuple",
        "index-a-list",
        "index-element-an-int",
        "index-element-a-str",
        "index-element-a-predicate",
        "index-empty",
        "index-whole-embedded-value",
        "index-column-twice",
        "index-column-twice-other-direction",
        "index-path-twice",
        "index-twice",
        "index-a-relation",
        "check-a-column",
        "check-a-bool",
        "check-an-ordering",
        "check-twice",
        "invariant-not-a-tuple",
        "invariant-a-list",
        "invariant-element-a-predicate",
        "invariant-element-an-ordering",
        "invariant-element-an-int",
        "invariant-empty",
        "invariant-parent-key",
        "invariant-primary-key",
        "invariant-version",
        "invariant-column-twice",
        "invariant-whole-value-and-its-part",
        "invariant-part-and-its-whole-value",
        "invariant-path-twice",
        "invariant-a-relation",
    ],
)


@REJECTED
def test_seal_rejects_a_malformed_constraint_naming_the_entity_and_field(block, field):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, field)


@REJECTED
def test_seal_rejects_a_malformed_constraint_with_a_hint(block, field):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.hint


@pytest.mark.parametrize(
    ("block", "needle"),
    [
        (meta(indexes("Thing.a")), "trailing comma"),
        (meta(checks("Thing.a")), "return a comparison"),
        (invariant_method("rule", "Thing.a"), "trailing comma"),
    ],
    ids=["index-not-a-tuple", "check-not-a-predicate", "invariant-not-a-tuple"],
)
def test_seal_rejects_a_malformed_constraint_with_a_hint_for_its_kind(block, needle):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert needle in str(raised.value.hint)


@pytest.mark.parametrize(
    "block",
    [
        USER_RELATION + "\n\n" + meta(indexes("(Thing.user,)")),
        USER_RELATION + "\n\n" + invariant_method("rule", "(Thing.user,)"),
    ],
    ids=["index", "invariant"],
)
def test_seal_rejects_a_relation_as_not_a_column(block):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError, match="holds a RelColumn, not a column"):
        seal_modules(module)


@pytest.mark.parametrize(
    ("fields", "both"),
    [
        (
            "(Thing.total, Thing.total.path(Money.amount))",
            "names Thing.total and Thing.total.path(Money.amount), which overlap",
        ),
        (
            "(Thing.total.path(Money.amount), Thing.total)",
            "names Thing.total (its part amount) and Thing.total, which overlap",
        ),
    ],
    ids=["whole-value-then-part", "part-then-whole-value"],
)
def test_seal_rejects_overlapping_invariant_fields_naming_both(fields, both):
    # given
    module = thing_module(invariant_method("rule", fields))
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert both in str(raised.value.args[0])


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ("(Thing.a, Thing.a)", "Thing.rule: @invariant(fields=...) names Thing.a twice"),
        (
            "(Thing.total.path(Money.amount), Thing.total.path(Money.amount))",
            "Thing.rule: @invariant(fields=...) names Thing.total.path(Money.amount) twice",
        ),
    ],
    ids=["column-twice", "path-twice"],
)
def test_seal_rejects_an_invariant_field_named_twice_saying_twice(fields, message):
    # given
    module = thing_module(invariant_method("rule", fields))
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.args[0] == message


@pytest.mark.parametrize(
    "fields",
    ["(User.name,)", "(Thing.a, Wallet.total)", "(Wallet.total.path(Money.amount),)"],
    ids=["another-entity", "embedded-of-another-entity", "path-of-another-entity"],
)
def test_seal_rejects_an_invariant_over_another_class_labelled_with_the_method(fields):
    # given
    module = thing_module(invariant_method("rule", fields))
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert str(raised.value.args[0]).startswith("Thing.rule: @invariant(fields=...) names ")


def test_seal_rejects_an_index_of_33_columns():
    # given
    module = wide_module(33)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Wide, None)


def test_seal_rejects_an_index_of_a_whole_embedded_value_with_a_hint_naming_the_path():
    # given
    module = thing_module(meta(indexes("(Thing.total,)")))
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert ".path(" in str(raised.value.hint)


@pytest.mark.parametrize(
    "block",
    [
        invariant_method("rule", "()"),
        invariant_method("rule", "(Thing.root_id,)"),
        invariant_method("rule", "(Thing.id,)"),
        invariant_method("rule", "(Thing.v,)"),
    ],
    ids=["empty", "parent-key", "primary-key", "version"],
)
def test_seal_rejects_invariant_fields_with_nothing_to_protect(block):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError, match="nothing to protect"):
        seal_modules(module)


def test_seal_rejects_an_invariant_over_a_server_default():
    # given
    module = thing_module(
        "made: Col[datetime] = column(server_default=server_now())\n"
        + invariant_method("rule", "(Thing.a, Thing.made)")
    )
    # when
    with pytest.raises(SealError, match=r"names Thing\.made, a server default") as raised:
        seal_modules(module)
    # then
    assert "`Check(...)`" in str(raised.value.hint)


@pytest.mark.parametrize(
    ("block", "other"),
    [
        (meta(indexes("(User.name,)")), "User"),
        (meta(indexes("(Thing.a, Wallet.a.desc())")), "Wallet"),
        (meta(indexes("(Wallet.total.path(Money.amount),)")), "Wallet"),
        (meta(indexes("(Money.amount,)")), "Money"),
        (meta(checks("Wallet.a >= 0")), "Wallet"),
        (meta(checks("Thing.a == Wallet.a")), "Wallet"),
        (meta(checks("Thing.name == User.name")), "User"),
        (meta(checks("Wallet.maybe.is_null()")), "Wallet"),
        (meta(checks("Wallet.a.in_(1, 2)")), "Wallet"),
        (invariant_method("rule", "(User.name,)"), "User"),
        (invariant_method("rule", "(Thing.a, Wallet.total)"), "Wallet"),
        (invariant_method("rule", "(Wallet.total.path(Money.amount),)"), "Wallet"),
    ],
    ids=[
        "index-another-entity",
        "index-ordering-of-another-entity",
        "index-path-of-another-entity",
        "index-field-of-a-value",
        "check-left-of-another-entity",
        "check-right-of-another-entity",
        "check-two-entities",
        "check-null-test-of-another-entity",
        "check-in-of-another-entity",
        "invariant-another-entity",
        "invariant-embedded-of-another-entity",
        "invariant-path-of-another-entity",
    ],
)
def test_seal_rejects_a_constraint_over_another_class_naming_both(block, other):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert mentions(str(raised.value.args[0]), "Thing", other)


# --------------------------------------------------------------------------- the lambdas

LAMBDAS = pytest.mark.parametrize(
    ("block", "field", "function"),
    [
        (meta(indexes("(Missing.a,)")), None, "Thing.Meta.<lambda>"),
        (meta(checks("Missing.a >= 0")), None, "Thing.Meta.<lambda>"),
        (invariant_method("rule", "(Missing.a,)"), "rule", "Thing.<lambda>"),
    ],
    ids=["index", "check", "invariant"],
)


@LAMBDAS
def test_seal_constraint_lambda_raising_becomes_seal_error_naming_the_declaration(
    block, field, function
):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError, match="raised NameError") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, field)


@LAMBDAS
def test_seal_constraint_lambda_raising_chains_the_original_exception(block, field, function):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, NameError)


@LAMBDAS
def test_seal_constraint_lambda_raising_points_at_the_lambda(block, field, function):
    # given
    source = thing_source(block)
    module = thing_module(
        block, name="shop.billing.models", file="/work/src/shop/billing/models.py"
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="shop/billing/models.py", line=line_of(source, "Missing"), function=function
    )


TRAPPED = pytest.mark.parametrize(
    ("block", "field", "function"),
    [
        (meta(indexes("(Thing.a, Trap())")), None, "Thing.Meta.<lambda>"),
        (invariant_method("rule", "(Thing.a, Trap())"), "rule", "Thing.<lambda>"),
    ],
    ids=["index", "invariant"],
)


@TRAPPED
def test_seal_element_whose_ref_access_raises_becomes_seal_error_naming_the_type(
    block, field, function
):
    # given
    module = thing_module(block, after=TRAP)
    # when / then
    with pytest.raises(SealError, match="whose attribute access raised RuntimeError") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, field)


@TRAPPED
def test_seal_element_whose_ref_access_raises_chains_the_original_exception(block, field, function):
    # given
    module = thing_module(block, after=TRAP)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, RuntimeError)


@TRAPPED
def test_seal_element_whose_ref_access_raises_points_at_the_lambda(block, field, function):
    # given
    source = thing_source(block, after=TRAP)
    module = thing_module(
        block, after=TRAP, name="shop.billing.models", file="/work/src/shop/billing/models.py"
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="shop/billing/models.py", line=line_of(source, "Trap()"), function=function
    )


INNER_ERRORS = pytest.mark.parametrize(
    "block",
    [meta(checks("Thing.total == 1")), meta(checks("Thing.a == None"))],
    ids=["whole-embedded-value", "never-null-column"],
)


@INNER_ERRORS
def test_seal_constraint_lambda_raising_a_platina_error_chains_it(block):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, UsageError)


@INNER_ERRORS
def test_seal_constraint_lambda_raising_a_platina_error_holds_its_message(block):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    inner = getattr(raised.value.__cause__, "args", ("<no cause>",))
    assert str(inner[0]) in str(raised.value.args[0])


@INNER_ERRORS
def test_seal_constraint_lambda_raising_a_platina_error_renders_one_fix_line(block):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert str(raised.value).count("Fix:") == 1


@INNER_ERRORS
def test_seal_constraint_lambda_raising_a_platina_error_takes_its_hint(block):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.hint == getattr(raised.value.__cause__, "hint", None)


SIGNALLING_NAN_CHECKS = meta(
    checks(
        'Thing.total.path(Money.amount) == Decimal("sNaN")',
        'Thing.total.path(Money.amount) == Decimal("sNaN")',
    )
)


def test_seal_checks_that_cannot_be_compared_raise_seal_error_naming_the_entity():
    # given
    module = thing_module(SIGNALLING_NAN_CHECKS)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, None)


def test_seal_checks_that_cannot_be_compared_chain_the_invalid_operation():
    # given
    module = thing_module(SIGNALLING_NAN_CHECKS)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert isinstance(raised.value.__cause__, InvalidOperation)


@pytest.mark.parametrize(
    "block",
    [
        meta(indexes("interrupt()")),
        meta(checks("interrupt()")),
        invariant_method("rule", "interrupt()"),
    ],
    ids=["index", "check", "invariant"],
)
def test_seal_constraint_lambda_raising_a_base_exception_propagates_it(block):
    # given
    module = thing_module(block)
    # when / then
    with pytest.raises(KeyboardInterrupt):
        seal_modules(module)


@pytest.mark.parametrize(
    ("block", "needle", "function"),
    [
        (meta(indexes("Thing.b")), "Thing.b", "Thing.Meta.<lambda>"),
        (meta(indexes("(User.name,)")), "User.name", "Thing.Meta.<lambda>"),
        (meta(checks("Thing.b")), "Thing.b", "Thing.Meta.<lambda>"),
        (meta(checks("User.name == 'x'")), "User.name", "Thing.Meta.<lambda>"),
        (invariant_method("rule", "Thing.b"), "Thing.b", "Thing.<lambda>"),
        (invariant_method("rule", "(Thing.b, Thing.b)"), "Thing.b", "Thing.<lambda>"),
        (
            meta(indexes("(Thing.a, Thing.b.desc())", "(Thing.a,Thing.b.desc())")),
            "(Thing.a,Thing.b.desc())",
            "Thing.Meta.<lambda>",
        ),
        (meta(checks("Thing.a >= 0", "Thing.a>=0")), "Thing.a>=0", "Thing.Meta.<lambda>"),
    ],
    ids=[
        "index-not-a-tuple",
        "index-another-entity",
        "check-not-a-predicate",
        "check-another-entity",
        "invariant-not-a-tuple",
        "invariant-field-twice",
        "index-twice",
        "check-twice",
    ],
)
def test_seal_error_about_a_returned_value_points_at_the_lambda(block, needle, function):
    # given
    source = thing_source(block)
    module = thing_module(
        block, name="shop.billing.models", file="/work/src/shop/billing/models.py"
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="shop/billing/models.py", line=line_of(source, needle), function=function
    )
