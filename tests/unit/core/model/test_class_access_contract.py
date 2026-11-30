"""The contract every class access keeps (``ClassAccess``: ``Column``, the relation accesses).

A class access is immutable: ``copy`` and ``deepcopy`` give the same object, ``pickle`` fails at
``dumps`` with a ``UsageError`` (maintainer, 2026-12-01), and setting or deleting an attribute is a
``UsageError``, also on an object whose reference was never set. The types are found at run
time, so a new kind of class access is checked here without editing this module.
"""

import copy
import pickle

import pytest

from platina import UsageError
from tests.support.class_access import (
    concrete_access_types,
    sample,
    sampled_access_types,
    unbuilt,
)

ACCESS_TYPES = concrete_access_types()


def test_class_access_every_concrete_type_has_a_sample():
    # when
    found = set(concrete_access_types())
    # then
    assert found == set(sampled_access_types())


@pytest.mark.parametrize("copier", [copy.copy, copy.deepcopy], ids=["copy", "deepcopy"])
@pytest.mark.parametrize("cls", ACCESS_TYPES, ids=lambda cls: cls.__name__)
def test_class_access_copy_is_the_same_object(cls, copier):
    # given
    access = sample(cls)
    # when
    copied = copier(access)
    # then
    assert copied is access


@pytest.mark.parametrize("cls", ACCESS_TYPES, ids=lambda cls: cls.__name__)
def test_class_access_pickle_raises_usage_error_at_dumps(cls):
    # given
    access = sample(cls)
    # when / then
    with pytest.raises(UsageError, match="is a class access and is not pickled"):
        pickle.dumps(access)


@pytest.mark.parametrize("cls", ACCESS_TYPES, ids=lambda cls: cls.__name__)
def test_class_access_set_attribute_raises_usage_error(cls):
    # given
    access = sample(cls)
    # when / then
    with pytest.raises(UsageError, match="cannot be changed"):
        setattr(access, "__platina_ref__", None)  # noqa: B010 - the declared slot itself


@pytest.mark.parametrize("cls", ACCESS_TYPES, ids=lambda cls: cls.__name__)
def test_class_access_delete_attribute_raises_usage_error(cls):
    # given
    access = sample(cls)
    # when / then
    with pytest.raises(UsageError, match="cannot be changed"):
        delattr(access, "__platina_ref__")


@pytest.mark.parametrize("cls", ACCESS_TYPES, ids=lambda cls: cls.__name__)
def test_class_access_set_attribute_before_init_raises_usage_error(cls):
    """The write is rejected without reading the reference that is not set yet."""
    # given
    access = unbuilt(cls)
    # when / then
    with pytest.raises(UsageError, match=f"this {cls.__name__} cannot be changed"):
        setattr(access, "__platina_ref__", None)  # noqa: B010 - the declared slot itself


@pytest.mark.parametrize("cls", ACCESS_TYPES, ids=lambda cls: cls.__name__)
def test_class_access_delete_attribute_before_init_raises_usage_error(cls):
    # given
    access = unbuilt(cls)
    # when / then
    with pytest.raises(UsageError, match=f"this {cls.__name__} cannot be changed"):
        delattr(access, "__platina_ref__")


@pytest.mark.parametrize("cls", ACCESS_TYPES, ids=lambda cls: cls.__name__)
def test_class_access_change_before_init_hint_says_read_it_from_its_class(cls):
    # given
    access = unbuilt(cls)
    # when / then
    with pytest.raises(UsageError) as raised:
        delattr(access, "__platina_ref__")
    assert raised.value.hint == "a class access is read-only; read it from its class"
