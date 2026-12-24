"""Entities with ``@invariant`` methods, and steps that write them (#91, ADR-0016)."""

from collections.abc import Callable
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Final, cast

from platina import (
    Changes,
    Col,
    Entity,
    Id,
    Owned,
    Rel,
    StepResult,
    chain,
    column,
    embedded,
    fk,
    insert,
    invariant,
    many_to_one,
    owns_many,
    parent_fk,
    pk,
    server_now,
    step,
    usecase,
    value,
    version_column,
)
from tests.support.fields import Money


class OverdrawnError(Exception):
    """A domain exception an invariant raises itself."""


class Account(Entity, table="accounts", aggregate_root=True):
    id: Col[Id[Account]] = pk()
    status: Col[str]
    owner: Col[str | None] = column(default=None)
    limit: Col[int] = column(default=0)
    balance: Col[Money] = embedded(prefix="balance_")
    note: Col[str] = column(default="")
    version: Col[int] = version_column()
    entries: Owned[list[Entry]] = owns_many(lambda: Entry.account_id)

    @invariant(fields=lambda: (Account.status, Account.owner))
    def open_has_an_owner(self) -> bool:
        return self.status != "open" or self.owner is not None

    @invariant(fields=lambda: (Account.balance.path(Money.amount),))
    def not_overdrawn(self) -> bool:
        if self.balance.amount < 0:
            raise OverdrawnError(self.id)
        return True


class Entry(Entity, table="entries"):
    id: Col[int] = pk(generated="identity")
    account_id: Col[Id[Account]] = parent_fk(lambda: Account)
    count: Col[int]

    @invariant(fields=lambda: (Entry.count,))
    def counts_up(self) -> bool:
        return self.count > 0 and self.account_id is not None


def _probe(kind: str) -> Any:
    """What the invariant of ``Probe`` does, chosen by the row's ``kind``."""
    reads: dict[str, Callable[[Probe], object]] = {
        "note": lambda row: row.note,
        "version": lambda row: row.version,
        "account": lambda row: row.account,
        "made_at": lambda row: row.made_at,
        "none": lambda row: None,
        "text": lambda row: "yes",
        "id": lambda row: row.id is not None,
        "true": lambda row: True,
    }
    return reads[kind]


class Probe(Entity, table="probes"):
    id: Col[Id[Probe]] = pk()
    kind: Col[str]
    note: Col[str] = column(default="")
    account_id: Col[Id[Account]] = fk(lambda: Account)
    version: Col[int] = version_column()
    made_at: Col[datetime] = column(server_default=server_now())
    account: Rel[Account] = many_to_one(via=lambda: Probe.account_id)

    @invariant(fields=lambda: (Probe.kind,))
    def behaves(self) -> bool:
        return cast(bool, _probe(self.kind)(self))


@value
class Band:
    low: Col[int]
    high: Col[int]


class Range(Entity, table="ranges"):
    id: Col[Id[Range]] = pk()
    band: Col[Band] = embedded(prefix="band_")

    @invariant(fields=lambda: (Range.band.path(Band.low),))
    def low_is_positive(self) -> bool:
        return self.band.low > 0


class Ticket(Entity, table="tickets"):
    """Its key is made by the database, which its invariant wrongly reads."""

    id: Col[int] = pk(generated="identity")
    count: Col[int]

    @invariant(fields=lambda: (Ticket.count,))
    def reads_the_key(self) -> bool:
        return self.id > 0


class Unnamed(Entity, table="unnamed"):
    """An invariant whose ``fields=`` gives what ``FIELDS`` holds under the row's test."""

    id: Col[Id[Unnamed]] = pk()
    count: Col[int]
    version: Col[int] = version_column()
    made_at: Col[datetime] = column(server_default=server_now())

    @invariant(fields=lambda: _FIELDS.get())
    def rule(self) -> bool:
        return True


_FIELDS: ContextVar[Any] = ContextVar("fields")


def write_unnamed(fields: object) -> StepResult:
    """Write ``Unnamed.count`` while the invariant's ``fields=`` gives ``fields``."""
    token = _FIELDS.set(fields)
    try:
        return write(Unnamed.stub(count=1), Unnamed.count.to(2))
    finally:
        _FIELDS.reset(token)


OPEN: Final = Account.status.to("open")


@step
def write(entity: Any, *ops: Any) -> Changes:
    return cast(Changes, entity.set(*ops))


@usecase
def open_account(account: Account) -> Changes:
    return account.set(OPEN)


@step
def open_in_two_steps(account: Account, owner: str) -> Changes:
    with chain(account) as (c, view):
        c.run(write, view, OPEN)
        c.run(write, view, Account.owner.to(owner))
    return c.changes


@step
def write_both(account: Account, owner: str) -> Changes:
    return account.set(OPEN) + account.set(Account.owner.to(owner))


@step
def insert_account(status: str, balance: Money, counts: tuple[int, ...] = ()) -> Changes:
    account = Account(status=status, balance=balance)
    return insert(account, *(Account.entries.add(Entry(count=count)) for count in counts))


@step
def add_entry(account: Account, count: int, *ops: Any) -> Changes:
    return account.set(*ops, Account.entries.add(Entry(count=count)))


@usecase
def open_through_a_step(account: Account) -> Changes:
    with chain(account) as (c, view):
        c.run(write, view, OPEN)
    return c.changes


@usecase
def open_through_a_use_case(account: Account) -> Changes:
    with chain(account) as (c, view):
        c.run(open_account, view)
    return c.changes


@usecase
def set_kind(probe: Probe, kind: str) -> Changes:
    return probe.set(Probe.kind.to(kind))


@step
def insert_probe(kind: str) -> Changes:
    return insert(Probe(kind=kind, account_id=Account.stub().id))


@step
def insert_ticket() -> Changes:
    return insert(Ticket(count=1))


@step
def add_and_lower(account: Account) -> Changes:
    """Add a valid entry, then break it in a later step."""
    with chain(account) as (c, view):
        c.run(add_entry, view, 1)
        c.run(write, view, Account.entries.update(view.entries[-1], Entry.count.to(0)))
    return c.changes


@step
def forgets_and_breaks(account: Account) -> Changes:
    Entry(count=1)  # built and not inserted
    return account.set(OPEN)


@step
def delete(entity: Any) -> Changes:
    return cast(Changes, entity.delete())
