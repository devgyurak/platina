"""Entity rules that keep a class from bypassing what ``Entity`` enforces (maintainer, 2026-11-30;
design 4.2): the members ``Entity`` owns (``__init_subclass__``, the copy and pickle hooks,
``__replace__``, ``__signature__`` and its internal attributes, as a definition or an
annotation), an unknown ``pk(generated=...)``, and fallback IDs that stay unique when drawn from
several threads at once.
"""

import pytest

from platina import UsageError
from tests.support.entities import (
    declare_entity_defining,
    declare_entity_with_field,
    declare_entity_with_key,
)
from tests.support.ids import fallback_counter
from tools.concurrent_draws import duplicate_draws

# --------------------------------------------------------------------------- members Entity owns


@pytest.mark.parametrize(
    "member",
    [
        "__init_subclass__",
        "__copy__",
        "__deepcopy__",
        "__reduce__",
        "__reduce_ex__",
        "__replace__",
        "__signature__",
    ],
)
def test_entity_defining_a_member_entity_owns_raises_usage_error(member):
    # when / then
    with pytest.raises(UsageError, match=f"defines {member}, which Entity owns") as raised:
        declare_entity_defining(member)
    assert raised.value.entity.__name__ == "Defining"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "name",
    ["__eq__", "__init__", "__platina_state__", "__platina_layout__"],
    ids=["generated-eq", "generated-init", "internal-state", "internal-layout"],
)
def test_entity_annotation_with_a_name_entity_owns_raises_usage_error(name):
    # when / then
    with pytest.raises(UsageError, match=f"defines {name}, which Entity owns") as raised:
        declare_entity_with_field(f"{name}: Col[int]")
    assert raised.value.entity.__name__ == "Fielded"  # type: ignore[union-attr]


# --------------------------------------------------------------------------- primary key


def test_entity_pk_with_an_unknown_generated_value_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_key('id: Col[Id[Keyed]] = pk(generated="uuid")')
    assert (raised.value.entity.__name__, raised.value.field) == ("Keyed", "id")  # type: ignore[union-attr]


# --------------------------------------------------------------------------- fallback IDs


@pytest.mark.thread_unsafe(
    reason="brings its own 8 threads, like the itertools.count check in test_fallback_id_counter"
)
def test_fallback_id_drawn_from_eight_threads_has_no_duplicates():
    """ADR-0002: the fallback sequence takes no lock; on 3.14t this is the real check."""
    # when
    duplicates = duplicate_draws(fallback_counter, threads=8, per_thread=50_000)
    # then
    assert duplicates == 0
