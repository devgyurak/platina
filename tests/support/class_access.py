"""The class-access types and one instance of each, for the ``ClassAccess`` contract test.

``concrete_access_types()`` finds every subclass of ``ClassAccess`` at run time, so a new kind of
class access joins the contract test by itself; ``sample(cls)`` gives one instance of it and fails
with ``KeyError`` until the new type has one here. ``ABSTRACT`` lists the bases that are never
built themselves.
"""

import importlib
import pickle
import pkgutil
import types

import platina.core.model
from platina import UsageError
from platina.core.model.class_access import ClassAccess
from platina.core.model.fields import Column
from platina.core.model.relations import OwnedRelation, Relation, RelationAccess, RelColumn
from tests.support.fields import Money
from tests.support.relations import Item, Order, Post

PATH_COLUMN = Item.total.path(Money.amount)

ABSTRACT: frozenset[type[object]] = frozenset({RelationAccess})

_SAMPLES: types.MappingProxyType[type[object], object] = types.MappingProxyType(
    {
        Column: Order.number,
        Relation: Post.comments,
        RelColumn: Order.user,
        OwnedRelation: Order.items,
    }
)


def _import_model_modules() -> None:
    """Import every module of ``platina.core.model``, so a class access defined in a module
    nothing else imports yet is found too."""
    for module in pkgutil.walk_packages(platina.core.model.__path__, "platina.core.model."):
        importlib.import_module(module.name)


def _subclasses(cls: type[object]) -> list[type[object]]:
    found: list[type[object]] = []
    for sub in cls.__subclasses__():
        found += [sub, *_subclasses(sub)]
    return found


def concrete_access_types() -> list[type[object]]:
    """Every subclass of ``ClassAccess`` that is built, in definition order."""
    _import_model_modules()
    return [cls for cls in _subclasses(ClassAccess) if cls not in ABSTRACT]


def sampled_access_types() -> list[type[object]]:
    return list(_SAMPLES)


def sample(cls: type[object]) -> object:
    """One instance of the class-access type ``cls``."""
    return _SAMPLES[cls]


def unbuilt(cls: type[object]) -> object:
    """An instance of ``cls`` whose reference was never set (``cls.__new__(cls)``)."""
    return object.__new__(cls)


def pickle_rejection(access: object) -> UsageError:
    """The ``UsageError`` that ``pickle.dumps(access)`` raises."""
    try:
        pickle.dumps(access)
    except UsageError as error:
        return error
    raise AssertionError(f"pickling {access!r} did not raise")


def change_rejection(access: object) -> UsageError:
    """The ``UsageError`` that setting an attribute of ``access`` raises."""
    try:
        setattr(access, "anything", None)  # noqa: B010 - an attribute name the test does not care about
    except UsageError as error:
        return error
    raise AssertionError(f"changing {access!r} did not raise")
