# ADR-0018: What the event log stores, and what an inline projection writes

- Status: Proposed
- Date: 2026-12-25
- Related: design sections 3.4, 4.2, 4.10, 8.4, 10.7, 10.10; issue #23 (also #24, #31, #33, #34,
  #73); spike 0014; ADR-0005, ADR-0009, ADR-0010

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- The table of the event log is created in every user's database, and what is stored in it is read by
  later releases and by tools such as Debezium. Neither can be changed cheaply.
- An event has to say its place among the events of its aggregate. Two runs that only emit events do
  not write the aggregate, so nothing would put them in an order.
- A projection does not read the row it writes: `total + 5` has to be right for a row that exists and
  for one that does not.
- PostgreSQL checks the constraints of the row that `INSERT ... ON CONFLICT DO UPDATE` proposes
  before it looks for the conflict. With 10 in the table, an increment of -5 fails
  `CHECK (n >= 0)`, although 5 would be stored (PostgreSQL 18, run for this ADR).

## Decision

### The log
1. **Table** `platina_internal.event_log`: `xid`, `seq` (identity), `type`, `aggregate`,
   `aggregate_id` (text), `aggregate_version`, `position`, `payload` (`jsonb`), `stored_at`. The key
   is `(xid, seq)`, the only index, and the table is not partitioned (spike 0014). `type` and
   `aggregate` are the module and the class: renaming either is a new type to a consumer.
2. **Payload**: a JSON object with a member per field, by the sealed type and never by the value:
   a `Decimal`, a UUID, a date, an instant (in UTC) and a non-finite float are text, an enum its
   value, a `@value` an object. A value of another type, a NUL, a lone surrogate or a test-only ID is a
   `UsageError` that names the field, before anything is written.
3. **`aggregate_version` is the `version` the root has after the commit**, and `position` the place
   among the events of the run. A root that the run writes has it already. **A root that it does not
   write is written: `version + 1`** in the statement that appends the events, so two runs that emit
   an event of one aggregate wait for each other. A root that does not exist is a `NotFound`. The
   last event of a deleted root has the version after its last one.
4. An ordered event needs a root with a `version_column()` (`SealError`). `@event(...,
   ordered=False)` stores the version 0, writes no root and does not ask whether it exists.
5. `platina expire-events --days N` (`platina.migrate.expire_events`) deletes by age. Once there are
   consumers, it also stops at the oldest of their positions (ADR-0020).

### Projections
6. **The key** of an inline projection is a field of the event of type `Id[E]`, never NULL, and has the
   type of the read model's key. Any other field, or a function of the event, needs
   `allow_hot_key="reason"`. A key a function gives is checked when it is used.
7. **A read model declares `pk(generated="projection")`**, with any column type but a float or a
   `Decimal`. Only projections add rows to it: its constructor is a `UsageError`, no `fk` points to
   it, it is no aggregate root, and one that no projection is into is a `SealError`.
8. **A new row starts at** 0 for a number, the declared default, or `NULL`. A column that has none of these
   is a `SealError`, and so are a number with another default, a `Check` and an `@invariant` on a
   read model, for the reason in the context.
9. The bodies run after the use case, in the order of the events. What they do to one row is folded
   into one write; a body that returns nothing writes no row. The commit batch is rows, then
   projections (by table name), then events. The rows of one statement are written in the order of
   their keys, and there is a statement for each set of columns: two runs that write different
   columns of the same rows can deadlock, which PostgreSQL ends and the run repeats (40P01).
10. `mode="async"` is ADR-0020.

### The metric
11. `App(plugins=[observer])` takes an `Observer`, whose `run_ended(report)` is called once per
    `app.run`, also for one that is cancelled, and not for a call that is refused as wrong (an
    unknown use case, an empty key). It is an ordinary method: nothing would await a coroutine. The report has the use case, the time, the error and every attempt: how it ended, its
    SQLSTATE, the projections it was to write, and the ones whose statement failed. The retry rate of
    a projection follows from that. A conflict that PostgreSQL reports at `COMMIT` belongs to no
    statement, so the attempt names no projection as refused. A commit whose answer was lost is
    `committed` or `claimed` once that is known, and `unknown` when it is not. An observer that raises is logged.

## Consequences
- An event of an aggregate that many runs share makes that row hot: twelve runs at once that wrote
  one row did not all commit within the default four attempts. `ordered=False` and async projections
  (#31) are the ways out; ADR-0005 has the rest.
- The columns can be mapped to those of the Debezium outbox router (`aggregate`, `aggregate_id`,
  `type`, `payload`).
- A module that is moved changes the names of its events. A name that is declared, and stays, can be
  added later without a change to the table.
- A read model cannot be filled by a use case. ADR-0020 says how to rebuild one
  from the log.

## Alternatives considered
- **A name given in `@event(name=...)`**: safe against renames, and one more thing to write for every
  event. It can still be added.
- **Read the version, and store it**: a read of the root in every run that emits; the bump is one
  statement and no round trip.
- **`MERGE` instead of `ON CONFLICT`**: it checks only the row it stores, so a `Check` would work, but
  two runs that insert the same new row get a unique violation instead of one adding to the other.
- **A metrics dependency (OpenTelemetry)**: the `Observer` can feed one, and the library needs none.
