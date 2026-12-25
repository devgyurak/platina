"""``@projection``: its declaration, its call and seal's checks (#23, design 4.10, ADR-0018)."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from platina import SealError, SourceLocation, UsageError, projection
from platina.core.model.registry import Registry, collect
from tests.market.events import UserGreeted
from tests.market.spending import OrderNotes, UserSpending, user_greetings, user_spending
from tests.support.commits import key
from tests.support.event_log import NOW, greeted
from tests.support.projections import (
    PROJECTIONS,
    ops_of,
    paid,
    projection_module,
    returning,
    sealed,
    starting,
    the_record,
)

# --------------------------------------------------------------------------- the call


def test_a_direct_call_gives_the_operations():
    # when / then
    assert ops_of(user_spending, paid(1, 2, 3)) == [
        ("total", "add", Decimal(3)),
        ("payments", "add", 1),
        ("paid_at", "to", NOW),
        ("last", "to", "paid"),
    ]
    assert repr(user_spending) == "<projection user_spending>"


@pytest.mark.parametrize(
    ("returned", "message"),
    [
        pytest.param([1], "did not return a tuple of field operations", id="no operation"),
        pytest.param([OrderNotes.notes.add(1)], "writes OrderNotes.notes", id="another table"),
        pytest.param(
            [UserSpending.payments.add(1), UserSpending.payments.to(2)],
            "writes UserSpending.payments twice",
            id="a column twice",
        ),
    ],
)
def test_a_body_that_returns_something_else_is_refused(returned, message):
    # given
    declared = returning(returned, of=user_greetings)
    # when / then
    with pytest.raises(UsageError, match=message):
        declared(greeted(1))


def test_a_body_that_returns_one_operation_is_refused_and_located():
    # given
    declared = returning(UserSpending.greetings.add(1), of=user_greetings)
    # when / then
    with pytest.raises(UsageError, match="did not return a tuple") as raised:
        declared(greeted(1))
    assert isinstance(raised.value.location, SourceLocation)
    assert raised.value.location.file == "tests/support/projections.py"


def test_a_coroutine_is_no_projection():
    # given
    declare: Any = projection(on=UserGreeted, into=UserSpending, key=UserGreeted.user_id)

    async def waits(event: UserGreeted) -> None:
        return None

    # when / then
    with pytest.raises(UsageError, match="is not a plain function"):
        declare(waits)


def test_a_use_case_cannot_add_a_row_to_a_read_model():
    # given
    made: Any = UserSpending
    # when / then
    with pytest.raises(UsageError, match="only a projection adds rows to a read model"):
        made(payments=1)


def test_a_test_builds_a_row_of_a_read_model_with_its_key():
    # when
    row = UserSpending.stub(user_id=key(1), payments=2)
    # then
    assert (row.user_id, row.payments) == (key(1), 2)


# --------------------------------------------------------------------------- the registry


def test_collect_finds_the_projections_a_module_defines():
    # given
    module = projection_module()
    # when
    registry = collect([module])
    # then
    assert registry.projections == (module.spending,)
    assert Registry.of(user_spending).projections == (user_spending,)


# --------------------------------------------------------------------------- what seal gives


def test_the_record_has_the_key_and_the_values_of_a_new_row():
    # given
    module = projection_module(
        "count: Col[int]",
        "exact: Col[Decimal]",
        "note: Col[str | None]",
        "status: Col[Status] = column(default=Status.OPEN)",
        "made: Col[date | None]",
        "version: Col[int] = version_column()",
    )
    event = module.Paid(
        order_id=key(1), user_id=key(2), maybe_id=None, count=1, day=date(2026, 12, 25)
    )
    # when
    record = the_record(module)
    # then
    assert record.name == f"{PROJECTIONS}.spending"
    assert (record.event, record.target.cls) == (module.Paid, module.Spending)
    assert starting(record) == {"count": 0, "exact": Decimal(0), "status": module.Status.OPEN}
    assert (record.key(event), record.invoke(event)) == (key(2), ())


DATE_KEY = 'day: Col[date] = pk(generated="projection")'
REASON = ', allow_hot_key="few runs"'


def test_a_reason_allows_a_key_that_is_no_entity_id():
    # given
    by_field = projection_module(key_line=DATE_KEY, key="Paid.day", given=REASON)
    computed = projection_module(key_line=DATE_KEY, key="lambda e: e.day", given=REASON)
    given = {"order_id": key(1), "user_id": key(2), "maybe_id": None, "count": 1}
    day = date(2026, 12, 25)
    # when
    found = [
        the_record(by_field).key(by_field.Paid(**given, day=day)),
        the_record(computed).key(computed.Paid(**given, day=day)),
    ]
    # then
    assert found == [day, day]


@pytest.mark.parametrize("key", ["Paid.day", "lambda e: e.day"])
def test_an_async_projection_takes_any_key_and_no_run_writes_it(key):
    # given
    module = projection_module(key_line=DATE_KEY, key=key, given=', mode="async"')
    # when
    found = sealed(module)
    # then
    assert found.consumed[0].name == f"{PROJECTIONS}.spending"
    assert (len(found.consumed), found.inline) == (1, {})


@pytest.mark.parametrize("computed", ["None", "'today'", "e.count"])
def test_a_computed_key_of_another_type_is_refused_when_it_is_used(computed):
    # given
    module = projection_module(key_line=DATE_KEY, key=f"lambda e: {computed}", given=REASON)
    event = module.Paid(order_id=key(1), user_id=key(2), maybe_id=None, count=1, day=NOW.date())
    # when / then
    with pytest.raises(UsageError, match=r"Spending\.day is date"):
        the_record(module).key(event)


# --------------------------------------------------------------------------- what seal refuses


@pytest.mark.parametrize(
    ("given", "message"),
    [
        pytest.param({"on": "Money"}, "is on Money, which is not an event", id="no event"),
        pytest.param({"into": "Money"}, "is into Money, which is not an entity", id="no entity"),
        pytest.param({"into": "User"}, "whose key a use case gives", id="a uuid7 key"),
        pytest.param({"given": ', mode="later"'}, "has mode='later'", id="another mode"),
        pytest.param(
            {"given": ', mode="async", allow_hot_key="busy"'},
            "the key of async projection spending has an allow_hot_key",
            id="a reason that says nothing",
        ),
        pytest.param(
            {"given": ', mode="async"', "key": "Paid.maybe_id"},
            "Spending.user_id is",
            id="an async key that may be NULL",
        ),
        pytest.param(
            {"parameters": ""}, "does not take the event as its one argument", id="no argument"
        ),
        pytest.param(
            {"parameters": "a, b"},
            "does not take the event as its one argument",
            id="two arguments",
        ),
        pytest.param({"key": "User.id"}, "is User.id, not a field of Paid", id="another class"),
        pytest.param({"key": "Paid.order_id"}, "Spending.user_id is", id="another entity's ID"),
        pytest.param(
            {"key": "Paid.maybe_id"},
            r"never NULL: .user_id: Col\[Id\[User\]\] =",
            id="a key that may be NULL",
        ),
        pytest.param({"key": "42"}, "is int", id="neither a field nor a function"),
        pytest.param({"key": "lambda e: e.user_id"}, "is a function of the event", id="a function"),
        pytest.param(
            {"key": "Paid.day", "key_line": DATE_KEY}, r"is not an entity ID \(date\)", id="a date"
        ),
        pytest.param({"given": ', allow_hot_key=" "'}, "which is no reason", id="an empty reason"),
        pytest.param({"given": ", allow_hot_key=True"}, "=True, which is no reason", id="a flag"),
        pytest.param(
            {"key_line": 'user_id: Col[float] = pk(generated="projection")'},
            "a key is never NULL, a float or a Decimal",
            id="a float key",
        ),
        pytest.param(
            {"key_line": 'user_id: Col[Id[User] | None] = pk(generated="projection")'},
            "a key is never NULL",
            id="a nullable key",
        ),
        pytest.param({"options": ", aggregate_root=True"}, "is an aggregate root", id="a root"),
        pytest.param(
            {
                "after": "class Link(Entity, table='links'):\n    id: Col[Id[Link]] = pk()\n"
                "    to_id: Col[Id[User]] = fk(lambda: Spending)\n"
            },
            "a read model whose rows only projections add",
            id="a foreign key to a read model",
        ),
        pytest.param(
            {
                "after": "class Lost(Entity, table='lost'):\n"
                "    user_id: Col[Id[User]] = pk(generated='projection')\n"
            },
            "no projection is into it",
            id="a read model without a projection",
        ),
    ],
)
def test_seal_refuses_a_declaration(given, message):
    # given
    module = projection_module(**given)
    # when / then
    with pytest.raises(SealError, match=message):
        sealed(module)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("note: Col[str]", "Spending.note has no value in a new row"),
        ('total: Col[Money] = embedded(prefix="t_")', "Spending.total.currency has no value"),
        ("count: Col[int] = column(default=5)", "starts at 5, and a projection adds to 0"),
        (
            "version: Col[int] = version_column()\n\n    class Meta:\n        checks = (Check(lambda: Spending.version > 0),)",
            "Spending has a Check",
        ),
        (
            "count: Col[int]\n    @invariant(fields=lambda: (Spending.count,))\n"
            "    def positive(self) -> bool:\n        return True",
            "Spending has an @invariant",
        ),
    ],
)
def test_seal_refuses_a_read_model_that_a_first_event_cannot_fill(line, message):
    # given
    module = projection_module(line)
    # when / then
    with pytest.raises(SealError, match=message):
        sealed(module)
