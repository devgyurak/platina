# ADR-0021: How the jobs of `then` and `@process` are stored, done and given up

- Status: Proposed
- Date: 2026-12-25
- Related: design sections 3.5, 4.6, 4.10, 8.3, 8.4, 10.10; issue #32 (also #22, #31); ADR-0001,
  ADR-0009, ADR-0018, ADR-0020; spike 0017

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- The design settles the shape: events are split into jobs, a worker takes a job with a short lease
  outside of any long transaction, a handler returns the description of a use case, and that use case
  runs with the job's ID as its run ID, whose claim is the record that the job is done. For each
  aggregate only the earliest job is at work, and a job that is given up blocks those behind it.
- It leaves open where `then` puts its use cases, how the arguments are kept, which failures are tried
  again and for how long, and what an operator can do. The job table is created in every user's
  database.

## Decision
1. **`then(...)` inserts a job in the commit batch of its run**, not an event. A use case has one
   reader, so the detour through the event log would write it twice and make it wait for the oldest
   open transaction. The jobs of `then` have no order among each other.
2. **Each `@process` handler reads the event log like an async projection** (ADR-0020): it has a row in
   `platina_internal.consumer` and begins at the start of the log. The statement that moves its place
   also inserts its jobs. `on=(A, B)` keeps two types of events in one order.
3. **One table**, `platina_internal.job`, for all handlers. A handler is a column; adding or renaming one
   needs no DDL.
4. **The order** is per handler and aggregate, in the order of the log. Events of an `ordered=False`
   type have none, so their jobs do not wait.
5. **The lease is a time**, `due_at`: the handler's `timeout`, plus the largest budget of a use case (60 s
   for one without), plus 30 s. When it ends too early, two workers do the job, both under one run
   ID, and one of them commits.
6. **The ID of a job** is a random uuid. It is the run ID, and `ctx.idempotency_key` for the services
   that a handler calls, the same in every attempt.
7. **When a job is done** its row gets a mark after the commit of its use case. A worker that dies in
   between leaves a job that is taken again, found claimed and marked. A handler that returns `None`
   commits the claim and the mark alone.
8. **A failure** is of one of three kinds:

   | What failed | Then |
   |---|---|
   | the database: a lost connection, 40001 until the attempts were used up, `RunTimeout`, `OutcomeUnknown` | again after 1 s, 2 s, ... 5 min, without a limit |
   | the handler: any exception, or its `timeout` | again within its `retry=`, 15 attempts in 24 h if it does not say |
   | the use case, or a mistake (`UsageError`) | set aside at once |

   An exception whose class is a `DomainError` with `retry_later=RetryLater(...)` follows that,
   wherever it was raised; a `DomainError` without it is set aside at once. The waits of a
   `RetryLater` double and fill its time, from its first failure on. Only the failures of the last two
   kinds count as attempts: after a day without the database, a handler still has all of them. Its time runs
   on all the same: `within` is counted from the first failure, whatever happened since. A value that
   the driver cannot send is a mistake.
   When jobs cannot be taken at all, the log and the plugins with `consumed` hear of it. If that cannot
   pass, as with a missing table or right, this part of the worker ends with `ConsumerStopped`, like a
   projection (ADR-0020).
9. **A job that was set aside stays**, with its error, until somebody decides: `platina jobs dead` lists
   them, `retry N --reason ...` tries one again with the same key, `skip N --reason ...` lets it be. Who,
   when and why stays in the row. The number of an attempt says who has the job, so a retry goes on
   counting and only the failures begin again. The later jobs of its key wait until then. `platina jobs list` and
   `count_jobs` count the blocked keys, and a plugin with `job_ended` is told about each attempt.
10. **A take looks at the first 200 due jobs of a handler only**, so that its cost does not grow with the
    backlog. When 50 or more of them wait for an earlier job of their key, those are put aside for an
    hour and the worker looks again at once. The end of a job, or `skip`, brings the next one of its key
    back to the place it had, so the hour is only a safeguard. Putting aside locks the job that is
    waited for, and bringing back is a statement of its own after the end: neither can miss the other.
11. **A done job goes with its claim**: `platina expire-jobs --days N`, at least a day. It stays that long
    because a worker that lost its lease may still hold it, and only the claim stops it.
12. **Arguments are stored** in the form that `run_result` has (#22), with enums, refs,
    `@value` objects and dataclasses by name. Only a class that the use case's own annotations name
    is built again. A parameter that a release added takes its default. Anything else that does
    not fit is a `UsageError`, and the job is set aside.
13. **`app.provide(cls, factory)`** makes what a handler's parameter of the class `cls` gets, once per
    worker. An async context manager is entered at the start and left at the end. A second call for a
    class replaces the first, as a test does.
14. **`platina work` does both**, the projections and the jobs, with up to `--jobs 10` at a time per handler.
    `await app.catch_up()` does what is due, with everything that leads to, and raises the first
    error at the end. `catch_up_sync` refuses an app with handlers, which are `async def`.

## Consequences
- A handler and its follow-up take three commits beside the use case's own: making the job, taking it
  and the mark. In WAL that is about 1.6 KB per event and handler, over three times the event
  (spike 0017).
- **A new handler gets the whole log.** `platina consumers skip NAME` before its first start leaves the
  old events out.
- **Deploying**: while a job waits, its event and its use case keep their names and fields; a new field or
  parameter needs a default. A job of a handler or use case that is gone stays, and `platina
  jobs list` counts it as waiting. No worker can know that no release will have the handler again, so
  deleting such jobs is left to the user: `DELETE FROM platina_internal.job WHERE handler = '...' AND
  done_at IS NULL`.
- **A use case that runs out of attempts on conflicts** repeats its whole job, the handler's call
  included, with the same key. The review measured 422 calls for 400 events, with 30 jobs at a time. Each changed a
  row of its own: rows on one page conflict under SERIALIZABLE.
- A job whose handler kills the whole worker is tried again without a limit: nobody is left to count.
- **A key with very many waiting jobs** costs an update more for each of them, and all of them are put
  aside before the jobs behind them are reached: 200 with each look of a few ms, so 10,000 jobs take one
  worker about half a second (spike 0017).
- An API without idempotency keys is called again after a crash. Its handler has to ask first.
- mypy refuses a `Protocol` as `cls` of `app.provide` unless `type-abstract` is disabled. The checked
  alternative does not exist; a signature that accepts it also accepts a factory of the wrong class.

## Alternatives considered
- **`then` through the event log**, as the design had it: one path for both, but twice the writes, and a
  long transaction anywhere on the server delays every follow-up.
- **A table per handler**: smaller indexes, but DDL with each deploy of a handler, by a role that has to
  be allowed to do it. With one table a take reads one index range.
- **Deleting a job when it is done**: the claim has to stay for the worker that lost its lease, and
  without the row nothing says when the claim may go.
- **Moving dead jobs to a table of their own**: the blocked ones would have to look in two places.
- **`LISTEN`/`NOTIFY`**: saves up to a poll of latency and needs a connection of its own, which poolers
  refuse. It can come later without a change to the table.
- **A limit for database trouble**: an outage of a day would set every job aside.

- **Marking a job as waiting when it is made**: a take would never see it. But making a job and ending the
  one before it would have to lock each other out for every event, and a job that nobody wakes would
  wait for ever.

## History
- 2026-12-25 - created (#32).
- 2026-12-25 - point 10 replaced after the reproduction of spike 0017: a take passed over every due job
  until it had ten that could be done, and a decision could miss jobs that were being put off.
