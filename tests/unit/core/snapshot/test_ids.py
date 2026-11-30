"""The active ID source and the fallback sequence (#9 part B2, ADR-0002).

``installed(source)`` always installs and restores the outer source on every exit; the call
wrapper's "never replace an active source" rule (ADR-0002 Decision 2) is #12's, not this
function's. Fallback IDs are RFC 9562 version-8 UUIDs: the 48-bit marker ``0x706C6174696E``
(``custom_a``), ``custom_b`` = 0, and the sequence in the 62 low bits.
"""

import uuid

import pytest

from platina.core.snapshot.ids import active_source, fallback_id, is_fallback_id
from tests.support.ids import (
    Boom,
    active_after,
    active_after_raising,
    active_in_outer_after_inner_raised,
    active_inside,
    draw_inside,
    nested_actives,
    raise_inside,
    source_of,
    uuid_with,
)

KEY = uuid.UUID("01890000-0000-7000-8000-000000000001")
OTHER_KEY = uuid.UUID("01890000-0000-7000-8000-000000000002")
MARKER = 0x706C6174696E


# --------------------------------------------------------------------------- installed


def test_active_source_outside_installed_is_none():
    # when
    active = active_source()
    # then
    assert active is None


def test_installed_makes_the_source_active():
    # given
    source = source_of(KEY)
    # when
    active = active_inside(source)
    # then
    assert active is source


def test_installed_source_is_what_a_draw_calls():
    # when
    drawn = draw_inside(source_of(KEY))
    # then
    assert drawn == KEY


def test_installed_removes_the_source_on_exit():
    # when
    active = active_after(source_of(KEY))
    # then
    assert active is None


def test_installed_lets_an_exception_propagate():
    # when / then
    with pytest.raises(Boom):
        raise_inside(source_of(KEY))


def test_installed_removes_the_source_on_exception():
    # when
    active = active_after_raising(source_of(KEY))
    # then
    assert active is None


def test_installed_inside_installed_makes_the_inner_source_active():
    # given
    outer, inner = source_of(KEY), source_of(OTHER_KEY)
    # when
    inside, _ = nested_actives(outer, inner)
    # then
    assert inside is inner


def test_installed_inside_installed_restores_the_outer_source_on_exit():
    # given
    outer, inner = source_of(KEY), source_of(OTHER_KEY)
    # when
    _, after = nested_actives(outer, inner)
    # then
    assert after is outer


def test_installed_inside_installed_restores_the_outer_source_on_exception():
    # given
    outer, inner = source_of(KEY), source_of(OTHER_KEY)
    # when
    after = active_in_outer_after_inner_raised(outer, inner)
    # then
    assert after is outer


# --------------------------------------------------------------------------- fallback IDs


def test_fallback_id_is_a_uuid():
    # when
    drawn = fallback_id()
    # then
    assert type(drawn) is uuid.UUID


def test_fallback_id_is_version_8():
    # when
    drawn = fallback_id()
    # then
    assert drawn.version == 8


def test_fallback_id_has_the_rfc_variant():
    # when
    drawn = fallback_id()
    # then
    assert drawn.variant == uuid.RFC_4122


def test_fallback_id_carries_the_marker_in_custom_a():
    # when
    drawn = fallback_id()
    # then
    assert drawn.int >> 80 == MARKER


def test_fallback_id_custom_b_is_zero():
    # when
    drawn = fallback_id()
    # then
    assert (drawn.int >> 64) & 0xFFF == 0


def test_fallback_id_two_draws_differ():
    # when
    first, second = fallback_id(), fallback_id()
    # then
    assert first != second


def test_is_fallback_id_accepts_a_fallback_id():
    # given
    drawn = fallback_id()
    # when
    accepted = is_fallback_id(drawn)
    # then
    assert accepted is True


def test_is_fallback_id_rejects_a_uuid7():
    # given
    real = uuid.uuid7()
    # when
    accepted = is_fallback_id(real)
    # then
    assert accepted is False


def test_is_fallback_id_rejects_a_version_8_uuid_with_another_custom_a():
    # given
    other = uuid_with(version=8, custom_a=0x123456789ABC)
    # when
    accepted = is_fallback_id(other)
    # then
    assert accepted is False


def test_is_fallback_id_rejects_a_version_7_uuid_carrying_the_marker_bits():
    # given
    real = uuid_with(version=7, custom_a=MARKER)
    # when
    accepted = is_fallback_id(real)
    # then
    assert accepted is False
