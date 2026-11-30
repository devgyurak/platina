"""Hypothesis strategies for the core laws (design section 11.3).

Small and bounded on purpose: few keys and few values, so equal entities are drawn often. Every
entity is built inside ``installed(...)`` by a builder of ``tests/support/entities.py``; which
columns have no value follows from the entity drawn (``Order``: ``version`` and ``created_at``;
``Item``: its parent key; ``Counter``: its ``identity`` key); ``Slug`` declares its key after
another column. ``column_refs()`` draws nested ``ColumnRef`` values for the reference laws.
"""

from decimal import Decimal

from hypothesis import strategies as st

from platina import Entity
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
