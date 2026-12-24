"""An ``@invariant`` runs when a step returns, on the rows it wrote (#91, ADR-0016)."""

from decimal import Decimal

import pytest

from platina import InvariantViolation, UsageError
from tests.support.changes import shown
from tests.support.fields import Money
from tests.support.rules import (
    OPEN,
    Account,
    Band,
    Entry,
    OverdrawnError,
    Probe,
    Range,
    Ticket,
    Unnamed,
    add_and_lower,
    add_entry,
    delete,
    forgets_and_breaks,
    insert_account,
    insert_probe,
    insert_ticket,
    open_account,
    open_in_two_steps,
    open_through_a_step,
    open_through_a_use_case,
    set_kind,
    write,
    write_both,
    write_unnamed,
)

ONE = Money(amount=Decimal(1), currency="KRW")
MINUS = Money(amount=Decimal(-1), currency="KRW")
AMOUNT = Account.balance.path(Money.amount)

# --------------------------------------------------------------------------- which rows


def test_an_update_that_breaks_an_invariant_is_refused():
    # given
    account = Account.stub(status="closed", owner=None)
    # when
    with pytest.raises(InvariantViolation, match="breaks its invariant open_has") as raised:
        open_account(account)
    # then
    error = raised.value
    assert (error.invariant, error.entity) == ("open_has_an_owner", Account)
    assert error.usecase == "tests.support.rules.open_account"
    assert error.details == (
        ("Step", "open_account"),
        ("Fields", "Account.status, Account.owner"),
    )
    assert "tests/support/rules.py" in str(error)
    assert "(Account.open_has_an_owner)" in str(error)


def test_the_writes_of_one_step_are_checked_together():
    # when
    result = write_both(Account.stub(status="closed", owner=None), "kim")
    # then
    assert shown(result) == ["update Account status=open owner=kim"]


def test_every_step_of_a_chain_is_checked_by_itself():
    # when / then
    with pytest.raises(InvariantViolation, match="open_has_an_owner"):
        open_in_two_steps(Account.stub(status="closed", owner=None), "kim")


def test_a_write_to_another_field_does_not_run_an_invariant():
    # given
    account = Account.stub(status="open", owner=None)
    # when
    result = write(account, Account.note.to("n"), Account.limit.to(3))
    # then
    assert shown(result) == ["update Account note=n limit=3"]


@pytest.mark.parametrize(
    ("status", "balance", "error"),
    [("open", ONE, InvariantViolation), ("closed", MINUS, OverdrawnError)],
    ids=["first", "second"],
)
def test_an_inserted_row_is_checked_against_every_invariant(status, balance, error):
    # when / then
    with pytest.raises(error):
        insert_account(status, balance)


def test_a_step_that_a_use_case_runs_names_the_use_case():
    # given
    account = Account.stub(status="closed", owner=None)
    # when
    with pytest.raises(InvariantViolation) as raised:
        open_through_a_step(account)
    # then
    assert raised.value.usecase == "tests.support.rules.open_through_a_step"
    assert raised.value.details[0] == ("Step", "write")


def test_a_use_case_that_another_one_runs_is_the_one_an_error_names():
    # when
    with pytest.raises(InvariantViolation) as raised:
        open_through_a_use_case(Account.stub(status="closed", owner=None))
    # then
    assert raised.value.usecase == "tests.support.rules.open_account"


@pytest.mark.parametrize("kind", ["text", "note"], ids=["not-a-bool", "hidden-read"])
def test_an_error_in_an_invariant_names_the_use_case(kind):
    # when
    with pytest.raises(UsageError) as raised:
        set_kind(Probe.stub(kind="true", note="n"), kind)
    # then
    assert raised.value.usecase == "tests.support.rules.set_kind"


def test_a_hidden_server_default_points_to_a_check():
    # when
    with pytest.raises(UsageError, match=r"Probe\.made_at was read in the @invariant") as raised:
        insert_probe("made_at")
    # then
    assert "`Check(...)`" in str(raised.value)


def test_a_step_run_after_a_use_case_names_none():
    # given
    earlier = open_account(Account.stub(status="closed", owner="kim"))
    # when
    with pytest.raises(InvariantViolation) as raised:
        write(Account.stub(status="closed", owner=None), OPEN)
    # then
    assert shown(earlier) == ["update Account status=open"]
    assert raised.value.usecase is None


def test_one_set_that_writes_columns_and_a_child_checks_both():
    # given
    account = Account.stub(status="closed", owner=None)
    # when / then
    with pytest.raises(InvariantViolation, match="open_has_an_owner"):
        add_entry(account, 1, OPEN)
    with pytest.raises(InvariantViolation, match="counts_up"):
        add_entry(account, 0, Account.note.to("n"))


def test_a_child_that_is_added_and_then_written_is_checked_after_the_write():
    # when / then
    with pytest.raises(InvariantViolation, match="counts_up"):
        add_and_lower(Account.stub(entries=[]))


def test_a_forgotten_entity_is_reported_before_a_broken_invariant():
    # when / then
    with pytest.raises(UsageError, match="built a Entry and did not insert it"):
        forgets_and_breaks(Account.stub(status="closed", owner=None))


def test_an_inserted_child_is_checked_with_the_key_of_its_root():
    # when / then
    with pytest.raises(InvariantViolation, match="Entry breaks its invariant counts_up"):
        insert_account("closed", ONE, (1, 0))
    with pytest.raises(InvariantViolation, match="Entry breaks its invariant counts_up"):
        add_entry(Account.stub(), 0)
    assert shown(add_entry(Account.stub(), 1)) == ["update Account", "  add Entry count=1"]


def test_an_updated_child_is_checked():
    # given
    account = Account.stub(entries=[Entry.stub(id=1, count=1)])
    entry = account.entries[0]
    # when / then
    with pytest.raises(InvariantViolation, match="counts_up"):
        write(account, Account.entries.update(entry, Entry.count.to(0)))


def test_a_deleted_row_is_not_checked():
    # when
    deleted = delete(Account.stub(status="open", owner=None))
    # then
    assert shown(deleted) == ["delete Account"]


def test_a_removed_child_is_not_checked():
    # given
    account = Account.stub(entries=[Entry.stub(id=1, count=0)])
    # when
    removed = write(account, Account.entries.remove(account.entries[0]))
    # then
    assert len(shown(removed)) == 2


@pytest.mark.parametrize(
    "op",
    [AMOUNT.add(Decimal(-2)), Account.balance.to(MINUS)],
    ids=["increment", "whole"],
)
def test_an_invariant_over_a_part_of_a_value_sees_the_value_after_the_write(op):
    # when / then
    with pytest.raises(OverdrawnError):
        write(Account.stub(balance=ONE), op)


def test_a_write_to_another_part_of_the_value_does_not_run_it():
    # given
    broken = Range.stub(band=Band(low=0, high=1))
    # when
    result = write(broken, Range.band.path(Band.high).add(1))
    # then
    assert shown(result) == ["update Range band.high+=1"]
    with pytest.raises(InvariantViolation, match="low_is_positive") as raised:
        write(broken, Range.band.path(Band.low).add(-1))
    assert ("Fields", "Range.band.low") in raised.value.details


def test_building_a_stub_or_operations_runs_nothing():
    # when
    account = Account.stub(status="open", owner=None, balance=MINUS)
    # then
    assert account.set(OPEN) is not None


# --------------------------------------------------------------------------- what the method may do


def test_a_field_the_stub_was_not_given_is_an_error_that_names_it():
    # when / then
    with pytest.raises(UsageError, match=r"Account\.balance was not given to Account\.stub"):
        write(Account.stub(), AMOUNT.add(Decimal(1)))


@pytest.mark.parametrize(
    ("kind", "message", "hint"),
    [
        ("note", "Probe.note was read in the @invariant Probe.behaves", "add Probe.note to"),
        ("version", "Probe.version was read in the @invariant", "the engine writes the version"),
        ("account", "Probe.account was read in the @invariant", "in the use case that writes them"),
    ],
)
@pytest.mark.parametrize(
    ("row", "step"),
    [
        (lambda kind: write(Probe.stub(kind="true", note="n"), Probe.kind.to(kind)), "write"),
        (insert_probe, "insert_probe"),
    ],
    ids=["update", "insert"],
)
def test_an_invariant_reads_only_the_columns_it_names(kind, message, hint, row, step):
    # when
    with pytest.raises(UsageError, match=message) as raised:
        row(kind)
    # then
    assert hint in str(raised.value)
    assert raised.value.details == (("Step", step),)
    assert "(Probe.behaves)" in str(raised.value)


@pytest.mark.parametrize(
    "row",
    [insert_ticket, lambda: write(Ticket.stub(id=1, count=1), Ticket.count.to(2))],
    ids=["insert", "update"],
)
def test_an_invariant_cannot_read_a_key_the_database_makes(row):
    # when
    with pytest.raises(UsageError, match=r"Ticket\.id was read in the @invariant") as raised:
        row()
    # then
    assert "a new row has none" in str(raised.value)


def test_an_invariant_may_read_the_key():
    # when
    result = write(Probe.stub(kind="true"), Probe.kind.to("id"))
    # then
    assert shown(result) == ["update Probe kind=id"]


@pytest.mark.parametrize(("kind", "returned"), [("none", "NoneType"), ("text", "str")])
def test_an_invariant_that_does_not_return_a_bool_is_refused(kind, returned):
    # when
    with pytest.raises(UsageError, match=f"returned {returned}, not a bool") as raised:
        write(Probe.stub(kind="true"), Probe.kind.to(kind))
    # then
    error = raised.value
    assert (error.entity, error.field) == (Probe, "behaves")
    assert error.details == (("Step", "write"), ("Fields", "Probe.kind"))
    assert "(Probe.behaves)" in str(error)
    assert "return True when the row is valid" in str(error)


@pytest.mark.parametrize(
    "fields",
    [
        (Unnamed.count, "count"),
        Unnamed.count,
        (),
        (Account.status,),
        (Unnamed.id,),
        (Unnamed.version,),
        (Unnamed.made_at,),
    ],
    ids=["a-string", "no-tuple", "empty", "another-entity", "key", "version", "server-default"],
)
def test_fields_that_seal_would_refuse_are_refused_without_seal(fields):
    # when / then
    with pytest.raises(UsageError, match=r"Unnamed\.rule: @invariant.* is not a tuple of columns"):
        write_unnamed(fields)
