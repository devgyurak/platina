"""Every row of the type mapping (design 8.2), written by one run and loaded by another (#103)."""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from platina import DatabaseError
from tests.support.kinds import Kinds

SEOUL = timezone(timedelta(hours=9))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("whole", 2**63 - 1),
        ("whole", -(2**63)),
        ("ratio", 0.1),
        ("ratio", float("inf")),
        ("amount", Decimal("12345678901234567890.12345678901234567890")),
        ("amount", Decimal("-0.10")),
        ("flag", True),
        ("flag", False),
        ("text", "line\nit's \\ % 한글"),
        ("short", "ab   "),
        ("day", date(1, 1, 1)),
        ("day", date(9999, 12, 31)),
        ("at", datetime(2026, 12, 24, 1, 2, 3, 456789, tzinfo=UTC)),
        ("at", datetime(2026, 12, 24, 1, 2, 3, tzinfo=SEOUL)),
        ("other", UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")),
        ("maybe", None),
        ("maybe", 0),
    ],
)
def test_a_value_comes_back_equal_and_of_its_type(database_dsn, name, value):
    # given
    kinds = Kinds(database_dsn, **{name: value})
    # when
    loaded = getattr(kinds.loaded(), name)
    # then
    assert loaded == value
    assert type(loaded) is type(value)


def test_an_int_in_a_float_column_comes_back_as_a_float(database_dsn):
    # when
    loaded = Kinds(database_dsn, ratio=3).loaded()
    # then
    assert repr(loaded.ratio) == "3.0"


def test_an_enum_column_stores_the_value_and_loads_the_member(database_dsn):
    # given
    kinds = Kinds(database_dsn, paint="it's blue")
    # when
    loaded = kinds.loaded()
    # then
    assert kinds.column("paint") == "it's blue"
    assert loaded.paint is type(loaded.paint).BLUE


def test_an_embedded_value_comes_back_equal(database_dsn):
    # when
    loaded = Kinds(database_dsn, price=42).loaded()
    # then
    assert loaded.price == type(loaded.price)(amount=42)


@pytest.mark.parametrize("variant", ["sync", "async"])
@pytest.mark.parametrize(
    ("setting", "name", "value"),
    [
        ("TimeZone=Asia/Seoul", "at", datetime(2026, 7, 1, 9, tzinfo=SEOUL)),
        ("TimeZone=Asia/Seoul", "at", datetime.max.replace(tzinfo=UTC)),
        ("TimeZone=America/New_York", "at", datetime.min.replace(tzinfo=UTC)),
        ("DateStyle=German", "at", datetime(2026, 7, 1, 9, tzinfo=UTC)),
        ("DateStyle=SQL,DMY", "day", date(2026, 7, 1)),
        ("extra_float_digits=0", "ratio", 0.1 + 0.2),
        ("client_encoding=SQL_ASCII", "text", "한글"),
        ("array_nulls=off", "label", None),
    ],
)
def test_the_settings_of_a_server_do_not_change_what_is_loaded(
    database_dsn, variant, setting, name, value
):
    # given
    kinds = Kinds(database_dsn, f"-c {setting}", variant=variant, **{name: value})
    # when
    loaded = getattr(kinds.loaded(), name)
    # then
    assert loaded == value


def test_a_time_is_loaded_in_utc(database_dsn):
    # when
    loaded = Kinds(database_dsn, at=datetime(2026, 7, 1, 9, tzinfo=SEOUL)).loaded()
    # then
    assert loaded.at.isoformat() == "2026-07-01T00:00:00+00:00"
    assert loaded.at.tzinfo is UTC


def test_a_signalling_nan_becomes_a_quiet_one(database_dsn):
    # when: a limit of PostgreSQL's numeric, which has one NaN
    loaded = Kinds(database_dsn, amount=Decimal("sNaN")).loaded()
    # then
    assert loaded.amount.is_qnan()


@pytest.mark.parametrize(
    ("name", "literal", "cause"),
    [
        ("day", "infinity", "too large"),
        ("day", "-infinity", "too small"),
        ("day", "10000-01-01", "too large"),
        ("day", "0001-01-01 BC", "too small"),
        ("at", "infinity", "too large"),
        ("at", "-infinity", "too small"),
        ("at", "10000-01-01", "too large"),
        ("at", "0001-01-01 BC", "too small"),
    ],
)
def test_a_stored_value_that_python_cannot_hold_is_a_database_error(
    database_dsn, name, literal, cause
):
    # given
    kinds = Kinds(database_dsn)
    kinds.overwrite(name, literal)
    # when / then
    with pytest.raises(DatabaseError, match=cause):
        kinds.loaded()


def test_a_text_too_long_for_its_column_is_a_database_error(database_dsn):
    # when / then
    with pytest.raises(DatabaseError) as raised:
        Kinds(database_dsn, short="abcdef")
    assert raised.value.sqlstate == "22001"


def test_postgresql_cuts_off_spaces_past_the_length(database_dsn):
    # when: the one part of a text that the SQL standard lets a varchar drop without an error
    loaded = Kinds(database_dsn, short="abcde   ").loaded()
    # then
    assert loaded.short == "abcde"
