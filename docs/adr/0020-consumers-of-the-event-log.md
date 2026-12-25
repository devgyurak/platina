# ADR-0020: How an async projection follows the event log

- Status: Proposed
- Date: 2026-12-25
- Related: design sections 3.4, 4.10, 8.3, 8.4, 10.10; issue #31 (also #32, #34); ADR-0001,
  ADR-0009, ADR-0018; spike 0014

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- The design settles the shape: one serial consumer per projection, the log read by `xid` watermark
  in READ COMMITTED, the effect and the checkpoint in one REPEATABLE READ transaction, and a stop at
  an event that cannot be applied. It leaves open what runs a consumer, how "one per projection" is
  kept when two workers are started, and what an operator can do.
- The table of the checkpoints is created in every user's database.
- `xid` belongs to a server. A database copied with `pg_dump` or logical replication keeps the stored
  `xid`s, and its server counts from the start.

## Decision
1. **A worker**: `platina work`, or `await app.work(poll="1s")` in a process of the user's own. It runs
   every `mode="async"` projection of the app, each on its own, until it is cancelled or gets
   SIGTERM. Cancelling is safe at any moment.
2. **`app.catch_up(timeout="30s")`** (and `catch_up_sync`) applies what is committed and returns: for
   tests and scheduled jobs.
3. **The checkpoint** is a row of `platina_internal.consumer`: `name` (the registry name of the
   projection), `xid`, `seq`, `moved_at`. It is written with the first event the consumer meets. A
   projection without a row begins at the start of the log.
4. **Two workers do no harm.** The checkpoint moves only from the place the worker read: any other
   place makes the statement fail (a not-null violation, or 40001), and the read model is not
   written. A consumer that `forget` removed meanwhile is not put back behind the events of the pass.
   There is no lease and no lock that a dead worker could leave behind.
5. **No outcome is asked for.** After a lost connection the next pass reads the checkpoint, which says
   what was committed.
6. **A pass** looks at 1,000 events of any type, writes those of its own type as one upsert per set of
   columns, and moves behind all of them.
7. **An event that cannot be applied stops its consumer right before it.** The events before it are
   applied. When the database refuses the rows of many events, each is applied on its own to find the
   one. The other consumers go on; the error is logged by the logger `platina` and reported to the
   observers; when all have stopped, `app.work()` raises `ConsumerStopped`. Starting the worker
   again tries the same event. A database that is away is no such event: the consumer tries again,
   after at most 30 s.
8. **The metric**: a plugin with `consumed(report: ConsumerReport)` is told about each pass. `lag` is
   the age of the oldest committed event that is not applied, `held` that of the oldest one that
   waits for an older open transaction.
9. **`platina expire-events` keeps every event that a consumer in the table has not applied**, those
   that stopped or are no longer run included. `platina consumers list` shows what is left to each,
   `forget NAME` removes one, and `skip NAME` puts one behind the events of now.
10. **A checkpoint or an event that is ahead of the server** stops the consumer: its transaction is one
    that the server has not begun, and new events would come before it. In a copied database the log and
    the checkpoints are emptied once, after the consumers of the original have caught up.
11. `mode="async"` takes any key. `allow_hot_key` with it is a `SealError`: it would say nothing.

## Consequences
- A read model is behind by up to `poll`, and by the longest transaction that is open on the server,
  in any of its databases.
- Each consumer reads the whole log. That is one index range per pass and projection; one reader
  that serves all can come later without a change to the tables.
- **Rebuilding a read model** is stopping the worker, emptying the table, `platina consumers forget`
  and starting it again. It is right only as far back as the log reaches.
- **An inline projection that becomes async** has already applied the log. Its consumer has to begin
  with `platina consumers skip` while nothing runs; without it every old event counts twice. The
  command waits for the transactions that began before the last event, as reading that event would.
- Renaming a projection is a new consumer, as renaming an event is a new type (ADR-0018).
- A server that is not the primary cannot run a worker; its errors count as a database that is away.

## Alternatives considered
- **An advisory lock or a lease per consumer**: saves the reads of a second worker, and adds a state
  that has to end when the worker dies; session locks do not work behind a transaction pooler.
- **`run_claim` with a run ID per batch**: a second record of what the checkpoint already says.
- **End the process when one consumer stops**: a supervisor would restart it, and the others would
  stand still between the restarts.
- **`LISTEN`/`NOTIFY` instead of polling**: transactions that `NOTIFY` commit one after the other, on
  one lock for the whole server. The poll costs one index lookup per projection.
- **Go on after an event that fails, and store it aside**: the read model would be wrong and look
  right.
