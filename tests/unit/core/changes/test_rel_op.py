"""``RelOp[O]`` / ``AddOp[O]``: an operation on an aggregate's children as data (#9 part C2).

A frozen, slotted dataclass over ``(ref, kind, item, ops)``. ``AddOp`` subclasses ``RelOp`` and
adds no field; it is what ``add`` returns (and the only relation op ``insert`` takes, #13).
Equality and hash are identity in C2 (``eq=False``): the item may be an entity without a hash
(an ``identity`` key before commit), and the final equality is decided with ``Op``'s in #13. Only
``OwnedRelation`` builds one in user code (``test_owned_relation_ops.py``), through the core's
``build_rel_op``; here ``build_rel_op`` is called directly to pin the shape. ``RelOp()``,
``RelOp(...)``, ``AddOp(...)`` and ``dataclasses.replace`` raise ``TypeError``: construction is
non-public, as for ``Op``. A shallow copy is a second op holding the same child, not equal to the
first; ``deepcopy`` and ``pickle`` copy the child entity, which raises ``UsageError`` (design 8.2;
what #13's diff makes of copies is #13's).
"""

import copy
import dataclasses
import pickle

import pytest

import platina
from platina import UsageError
from platina.core.changes.types import AddOp, RelOp, build_op, build_rel_op
from platina.core.expr.refs import ColumnRef, RelationRef
from tests.support.operations import untyped
from tests.support.relations import Item, Order, field_names, new_counter, new_item

REF = RelationRef(Order, "items")


def test_build_rel_op_of_add_is_an_add_op():
    # given
    item = new_item()
    # when
    op = build_rel_op(REF, "add", item, ())
    # then
    assert type(op) is AddOp


@pytest.mark.parametrize("kind", ["remove", "update"])
def test_build_rel_op_of_remove_or_update_is_a_rel_op_not_an_add_op(kind):
    # given
    item = new_item()
    # when
    op = build_rel_op(REF, kind, item, ())
    # then
    assert type(op) is RelOp


def test_build_rel_op_holds_the_given_ref_kind_item_and_ops():
    # given
    item = new_item()
    ops = (build_op(ColumnRef(Item, "sku"), "to", "S"),)
    # when
    op = build_rel_op(REF, "update", item, ops)
    # then
    assert (op.ref, op.kind, op.item, op.ops) == (REF, "update", item, ops)


def test_rel_op_field_names_are_declared_in_order():
    # when
    names = field_names(RelOp)
    # then
    assert names == ("ref", "kind", "item", "ops")


def test_add_op_adds_no_field():
    # when
    names = field_names(AddOp)
    # then
    assert names == ("ref", "kind", "item", "ops")


def test_rel_op_declares_slots_for_its_four_fields():
    # when
    slots = RelOp.__slots__
    # then
    assert slots == ("ref", "kind", "item", "ops")


def test_add_op_is_a_subclass_of_rel_op():
    # when
    subclass = issubclass(AddOp, RelOp)
    # then
    assert subclass is True


# --------------------------------------------------------------------------- identity equality


@pytest.mark.parametrize("kind", ["add", "remove", "update"])
def test_rel_ops_built_from_the_same_fields_are_not_equal(kind):
    # given
    item = new_item()
    # when
    left, right = build_rel_op(REF, kind, item, ()), build_rel_op(REF, kind, item, ())
    # then
    assert left != right


def test_rel_op_is_equal_to_itself():
    # given
    op = build_rel_op(REF, "add", new_item(), ())
    # when
    equal = op == op
    # then
    assert equal is True


def test_rel_op_hash_is_its_identity_hash():
    # given
    op = build_rel_op(REF, "remove", new_item(), ())
    # when
    hashed = hash(op)
    # then
    assert hashed == object.__hash__(op)


@pytest.mark.parametrize("kind", ["add", "remove", "update"])
def test_rel_op_holding_a_child_without_a_hash_is_hashable(kind):
    # given
    op = build_rel_op(REF, kind, new_counter(), ())
    # when
    hashed = hash(op)
    # then
    assert hashed == object.__hash__(op)


def test_rel_op_shallow_copy_is_not_equal_to_the_original():
    # given
    op = build_rel_op(REF, "add", new_item(), ())
    # when
    copied = copy.copy(op)
    # then
    assert copied != op


def test_rel_op_shallow_copy_holds_the_same_child():
    # given
    op = build_rel_op(REF, "add", new_item(), ())
    # when
    copied = copy.copy(op)
    # then
    assert copied.item is op.item


@pytest.mark.parametrize(("kind", "cls"), [("add", AddOp), ("remove", RelOp), ("update", RelOp)])
def test_rel_op_shallow_copy_keeps_its_class(kind, cls):
    # given
    op = build_rel_op(REF, kind, new_item(), ())
    # when
    copied = copy.copy(op)
    # then
    assert type(copied) is cls


@pytest.mark.parametrize("deep", [copy.deepcopy, pickle.dumps], ids=["deepcopy", "pickle"])
def test_rel_op_deep_copy_or_pickle_raises_usage_error_for_its_child(deep):
    # given
    op = build_rel_op(REF, "add", new_item(), ())
    # when / then
    with pytest.raises(UsageError, match="not copied or pickled"):
        deep(op)


# --------------------------------------------------------------------------- immutability and construction


@pytest.mark.parametrize("field", ["ref", "kind", "item", "ops"])
def test_rel_op_declared_field_write_raises_frozen_instance_error(field):
    # given
    op = build_rel_op(REF, "add", new_item(), ())
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(op, field, None)


@pytest.mark.parametrize("cls", [RelOp, AddOp], ids=["rel-op", "add-op"])
def test_rel_op_called_without_arguments_raises_type_error(cls):
    # when / then
    with pytest.raises(TypeError):
        untyped(cls)()


@pytest.mark.parametrize("cls", [RelOp, AddOp], ids=["rel-op", "add-op"])
def test_rel_op_called_with_its_fields_raises_type_error(cls):
    # when / then
    with pytest.raises(TypeError):
        untyped(cls)(REF, "add", new_item(), ())


@pytest.mark.parametrize("cls", [RelOp, AddOp], ids=["rel-op", "add-op"])
def test_rel_op_called_with_one_argument_raises_type_error_naming_no_public_constructor(cls):
    # when / then
    with pytest.raises(TypeError, match="no public constructor"):
        untyped(cls)(REF)


@pytest.mark.parametrize("kind", ["add", "remove"])
def test_rel_op_replaced_through_dataclasses_raises_type_error(kind):
    # given
    op = build_rel_op(REF, kind, new_item(), ())
    # when / then
    with pytest.raises(TypeError):
        dataclasses.replace(op, kind="update")


@pytest.mark.parametrize("name", ["RelOp", "AddOp", "RelationRef", "build_rel_op"])
def test_relation_op_internals_are_not_exported_from_platina(name):
    # when
    exported = vars(platina)
    # then
    assert name not in exported
