"""Repositories for the tests of #11: well-formed ones shared read-only, and malformed ones built
one per call."""

import types
from typing import Any, cast

from platina import Finder, Repository
from tests.support.entities import Order, Tag
from tests.support.fields import Money

type Alias = Order


class OrderRepo(Repository[Order]):
    by_number = Finder(Order.number)
    by_note = Finder(Order.note)
    by_amount = Finder(Order.total.path(Money.amount))


def declare_repository_of_another_entity() -> type[object]:
    """A ``Repository[Order]`` with a Finder of ``Tag``: the types reject it only where the
    Finder is read, so creating the class does."""

    class Mixed(Repository[Order]):
        by_label = Finder(Tag.label)

    return Mixed


class Mixin:
    """A second base, which a repository may not have."""


def declare_repository_without_an_entity(*bases: object) -> type[object]:
    """A repository class derived from ``bases``."""
    return types.new_class("Lost", cast(Any, bases))
