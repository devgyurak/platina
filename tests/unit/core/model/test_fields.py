"""The ``Col[T]`` descriptor: class access gives a ``Column``, instance access the value (#9 B1).

``column_ref`` is the internal accessor: ``Column`` has no public ``owner`` / ``name`` / ``ref``.
A ``Col`` field on a class that neither ``@value`` nor ``Entity`` claims is a ``UsageError`` on
every access.
"""

import copy
import pickle
from decimal import Decimal

import pytest

from platina import UsageError, column
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import Col, Column, column_ref
from tests.support.fields import (
    Money,
    Plain,
    claimed_field,
    declare_value_binding_one_col_to_two_names,
    fresh_amount_column,
    read_stored,
)
from tests.support.operations import Wallet


def test_col_class_access_on_value_returns_column():
    # when
    accessed = Money.amount
    # then
    assert isinstance(accessed, Column)


def test_col_class_access_returns_same_column_each_time():
    # when
    first, second = Money.amount, Money.amount
    # then
    assert first is second


@pytest.mark.parametrize("name", ["amount", "currency"])
def test_column_ref_of_class_access_names_owner_and_field(name):
    # when
    ref = column_ref(getattr(Money, name))
    # then
    assert ref == ColumnRef(Money, name)


@pytest.mark.parametrize("attribute", ["owner", "name", "ref"])
def test_column_has_no_public_owner_name_or_ref(attribute):
    # when
    present = hasattr(Money.amount, attribute)
    # then
    assert not present


def test_bare_col_annotation_gets_descriptor_from_decorator():
    # when
    declared = Money.__dict__["amount"]
    # then
    assert isinstance(declared, Col)


def test_col_instance_access_returns_field_value():
    # given
    money = Money(amount=Decimal(1))
    # when
    amount = money.amount
    # then
    assert amount == Decimal(1)


def test_col_instance_access_of_omitted_field_returns_its_default():
    # given
    money = Money(amount=Decimal(1))
    # when
    currency = money.currency
    # then
    assert currency == "KRW"


def test_col_class_access_on_unclaimed_owner_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Plain.x
    assert (raised.value.entity, raised.value.field) == (Plain, "x")


def test_col_instance_access_on_unclaimed_owner_raises_usage_error():
    # given
    plain = Plain()
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = plain.x
    assert (raised.value.entity, raised.value.field) == (Plain, "x")


def test_col_set_on_unclaimed_owner_raises_usage_error():
    # given
    plain = Plain()
    # when / then
    with pytest.raises(UsageError) as raised:
        plain.x = 1  # type: ignore[misc]
    assert (raised.value.entity, raised.value.field) == (Plain, "x")


def test_col_read_before_its_class_was_created_raises_usage_error():
    # given: a field object that no class statement has bound yet
    field = column()
    # when / then
    with pytest.raises(UsageError, match="before its class was created"):
        field.__get__(None, object)


def test_col_bound_to_two_names_raises_usage_error_naming_the_second_name():
    """Python 3.14 does not wrap an exception raised in ``__set_name__`` in ``RuntimeError``
    (it did before 3.12): the ``UsageError`` propagates as it is. The decorator never runs: the
    class statement fails first.
    """
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_binding_one_col_to_two_names()
    assert (raised.value.entity.__name__, raised.value.field) == ("Pair", "b")  # type: ignore[union-attr]


def test_col_bound_to_two_names_message_says_it_reuses_the_field():
    # when / then
    with pytest.raises(UsageError, match="reuses"):
        declare_value_binding_one_col_to_two_names()


def test_col_claimed_twice_raises_usage_error():
    # given
    field = claimed_field()
    # when / then
    with pytest.raises(UsageError):
        field.claim(read_stored)


# --------------------------------------------------------------------------- Column


@pytest.mark.parametrize("attribute", ["__platina_ref__", "other"])
def test_column_attribute_assignment_raises_usage_error(attribute):
    # given
    accessed = fresh_amount_column()
    # when / then
    with pytest.raises(UsageError):
        setattr(accessed, attribute, None)


@pytest.mark.parametrize("attribute", ["__platina_ref__", "other"])
def test_column_attribute_deletion_raises_usage_error(attribute):
    # given
    accessed = fresh_amount_column()
    # when / then
    with pytest.raises(UsageError):
        delattr(accessed, attribute)


@pytest.mark.parametrize("copier", [copy.copy, copy.deepcopy], ids=["copy", "deepcopy"])
@pytest.mark.parametrize(
    "column",
    [Money.amount, Wallet.balance, Wallet.balance.path(Money.amount)],
    ids=["value-field", "entity-field", "path"],
)
def test_column_copy_is_the_same_object(copier, column):
    """A class access is immutable, so ``copy`` and ``deepcopy`` give it back; they used to read
    the reference of an empty copy and raise ``AttributeError`` (maintainer, 2026-11-30)."""
    # when
    copied = copier(column)
    # then
    assert copied is column


@pytest.mark.parametrize(
    "column",
    [Money.amount, Wallet.balance, Wallet.balance.path(Money.amount)],
    ids=["value-field", "entity-field", "path"],
)
def test_column_pickle_raises_usage_error_when_dumped(column):
    """Pickling fails at ``dumps``, not later at ``loads`` (maintainer, 2026-12-01)."""
    # when / then
    with pytest.raises(UsageError, match="is a class access and is not pickled") as raised:
        pickle.dumps(column)
    assert raised.value.entity in (Money, Wallet)


def test_column_pickle_hint_says_to_read_it_again_and_serialise_the_op():
    # when / then
    with pytest.raises(UsageError) as raised:
        pickle.dumps(Wallet.balance)
    assert "`Wallet.balance`" in str(raised.value.hint)
    assert "`Op`" in str(raised.value.hint)


@pytest.mark.parametrize("copier", [copy.copy, copy.deepcopy], ids=["copy", "deepcopy"])
def test_column_copy_does_not_reach_the_pickle_rejection(copier):
    # given
    column = Wallet.balance.path(Money.amount)
    # when
    copied = copier(column)
    # then
    assert copied is column


def test_column_pickle_hint_of_a_path_names_the_path():
    # when / then
    with pytest.raises(UsageError) as raised:
        pickle.dumps(Wallet.balance.path(Money.amount))
    assert "`Wallet.balance.path(Money.amount)`" in str(raised.value.hint)
