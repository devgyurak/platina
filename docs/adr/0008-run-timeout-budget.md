# ADR-0008: `timeout=` is one budget for the whole run; `57014` and the deadline raise `RunTimeout`

- Status: Accepted (maintainer, 2026-11-26)
- Date: 2026-11-26
- Related: design sections 4.1, 4.5, 4.6 ("Options", "Execution order", "Exception handling"),
  8.3 ("Retry policy"), 10.5, 10.12; issue #61 (decided 2026-11-26), #17, #22, #64, #74;
  ADR-0005, ADR-0006; spikes 0002 (the one `57014` observed) and 0003 (C4: none at 2 s)

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- Design 4.6 wrote `timeout="2s"` as `SET LOCAL statement_timeout = '2s'` at `BEGIN` of each of up
  to 4 attempts, and did not say what a `57014` (`query_canceled`) does. The maintainer decided
  #61 on 2026-11-26: `57014` is not retried, it becomes a named error (working name `RunTimeout`),
  `timeout=` is a budget for the whole run, and there is no `lock_timeout` option. Three questions
  were left for this ADR: how the clock-free core gets the remaining budget, how the client-side
  deadline relates to the server's `57014`, and whether the server-side budget applies to the
  commit batch.
- Facts established for this ADR (pg-researcher, PostgreSQL 18.6, psycopg 3.3.9 / libpq 18.0.6,
  one run each in throwaway databases, summarised in the
  [#61 decision comment](https://github.com/devgyurak/platina/issues/61#issuecomment-7185864996).
  An independent review session reproduced all five with its own scripts on the same versions,
  and the author reran the review's scripts: same results. The synchronous-replication case ran
  in a separate `postgres:18` container, because `synchronous_standby_names` is server-wide):
  - **`statement_timeout` limits each statement, also inside a pipeline.** "In extended query
    protocol, the timeout starts running when any query-related message (Parse, Bind, Execute,
    Describe) arrives, and it is canceled by completion of an Execute or Sync message" (PostgreSQL
    18, `runtime-config-client`). The per-Execute behaviour dates from PostgreSQL 11 (release
    notes: "make statement_timeout apply to each Execute message separately, not to all commands
    before Sync"), and `finish_xact_command` disabling the timer before the commit work is older
    still; the observations are from 18.6 only, and the integration tests run on other versions
    with #38. psycopg sends no Sync between
    pipelined statements (`_pipeline_base.py`, `_enqueue_sync`). Observed: three
    `pg_sleep(0.6)` in one pipeline under `SET LOCAL statement_timeout = '1s'` completed in 1.81 s
    without error; one `pg_sleep(1.2)` got `57014` at 1.00 s.
  - **A `57014` before `COMMIT` in the commit batch is a definite rollback**: the pipeline skips
    the rest, including `COMMIT`; `pg_xact_status` was `aborted`.
  - **`COMMIT` itself is not limited by `statement_timeout`.** `finish_xact_command` disables the
    timer before `CommitTransactionCommand()` (`postgres.c`), so deferred triggers and constraint
    checks, the SSI pre-commit check, the WAL flush and a synchronous-replication wait run
    unbounded. Observed: a 1 s deferred trigger under a 500 ms timeout committed.
  - **A cancel during a synchronous-replication wait does not roll back**: the client gets
    `COMMIT` plus `WARNING: canceling wait for synchronous replication due to user request ... The
    transaction has already committed locally` (`syncrep.c`, `SyncRepWaitForLSN`); a terminated
    backend loses the connection with the transaction committed. Neither `statement_timeout` nor
    `transaction_timeout` fired during that wait.
  - **Statements after `COMMIT` run under the session's `statement_timeout`** (`SET LOCAL` ends
    with the transaction): a `57014` on the post-commit `pg_current_wal_insert_lsn()` query came
    after a committed transaction, and psycopg raises it at pipeline exit like any other error -
    only the per-statement results show that `COMMIT` succeeded. From the source only (not
    observed): a timeout that fires in a narrow window at the end of `COMMIT`'s Execute can
    surface on the next statement after the commit.
  - `transaction_timeout` (PostgreSQL 17+) spans the transaction but terminates the session with
    `FATAL 25P04` (in pipeline mode psycopg reports only a lost connection, no SQLSTATE; for a
    single statement it raises `TransactionTimeout`). It also fires while `COMMIT` runs deferred
    triggers - the session ends and the transaction is aborted. Only the synchronous-replication
    wait is not interrupted by it. So it is not a statement-level budget.
  - Facts about the statement this ADR adds (independent review, rerun by the author):
    - `SELECT set_config(...)` is a query, so it takes the transaction's snapshot - before the
      claim INSERT when it heads round trip 1. `SET LOCAL statement_timeout` takes none (the
      snapshot is then taken by the claim).
    - Its value parameter must be text: an `int` parameter fails with `42883` (`function
      set_config(unknown, smallint, boolean) does not exist`); `$1::text` or a `str` works.
    - The local value replaces a smaller session, role or database default `statement_timeout`
      for the rest of the transaction (observed: a database default of 200 ms, `set_config` of
      1000 ms - a 600 ms statement completed); `0` would switch it off.
  - After an error inside a transaction, a `COMMIT` sent in a new pipeline returns no error: its
    result is `COMMAND_OK` with the tag `ROLLBACK`, and the transaction is aborted.

## Decision
1. **`timeout=` is one deadline for the run**, measured by the runner from the start of `app.run`
   (pool acquisition included) across every attempt, round trip, use case invocation and backoff.
   It is set the existing three ways (`TxDefaults`, `@usecase`, `app.run`); the default is no
   budget. `TxDefaults(statement_timeout=...)` is renamed `TxDefaults(timeout=...)`, since it no
   longer means PostgreSQL's setting.
2. **The runner reports facts, the engine decides** (the core reads no clock; a runner makes no
   decisions).
   - The engine emits `set_config('statement_timeout', $1, true)` as a compiled statement at the
     head of every round trip before `COMMIT` (not when there is no budget); the runner only binds
     the remaining milliseconds, rounded up, never below 1 (`0` would switch the timeout off). The
     arithmetic is a pure helper in the engine package that takes the runner's clock reading.
   - Whether the deadline applies before a command is a property of the command (`bounded`:
     `Pipeline`, `CommitBatch` and `Sleep` are; `Rollback`, `ResolveClaim`, `StoredResult` and
     `FreshLsn` are not, Decision 6), not a table in the runner. The runner checks it
     mechanically - for a `Sleep`, against the end of the sleep - and reports a passed deadline as
     a bare fact, `DeadlineReached`, at that yield point. Replies to `Pipeline` and `CommitBatch` carry the per-statement outcome (the index
     of the failing statement and its SQLSTATE, or "connection lost") and whether the deadline had
     passed when the reply arrived.
   - A failed statement reaches the engine the same way, as a fact (`StatementFailed`: which
     statement, the driver-typed error with its SQLSTATE, whether the deadline had passed). The
     engine classifies it - claimed, retryable, deadline, unknown outcome, committed, or a
     `DatabaseError` to raise. The runner maps nothing to a meaning.
   - **The budget replaces a smaller default.** The local `statement_timeout` it sets replaces a
     smaller session, role or database default for the statements before `COMMIT`, so the run's
     budget, not the connection's default, bounds them (decided by the maintainer, 2026-11-26).
   - The engine turns `DeadlineReached`, and a `57014` that arrives with the deadline passed on a
     statement before `COMMIT`, into a rollback and **`RunTimeout`, never retried**. A `57014` with
     the deadline not passed (`pg_cancel_backend`, or a role or database default
     `statement_timeout` in a run without a budget - with a budget the local value replaces it
     before `COMMIT`) stays `DatabaseError(57014)`. Design 10.5's `Begin` loses its `timeout`
     field.
   - Both runners give the same guarantee: the deadline is checked at every yield point and the
     server bounds each statement. Interrupting a round trip already in flight on the client side
     (the async runner's cancel scope; a watchdog calling psycopg's `cancel_safe()` in the sync
     runner) is decided with #17, after pg-researcher has established what psycopg leaves on the
     connection when a pipeline is interrupted. The runner's own deadline is told apart from an
     outer cancellation, which still propagates. **#17 (Proposed): there is none for now.** The
     server-side bound ends a statement before `COMMIT`; an anyio cancel scope was seen to close
     the connection while the server went on to commit (#17's comment), so it cannot be used.
3. **One error for both sides.** `RunTimeout` sits directly under `PlatinaError` (a deadline is
   neither a conflict nor a database fault; the client-side deadline has no SQLSTATE). Its own
   fields (ADR-0006): `budget: timedelta`, `stage: Literal["load", "backoff", "commit"]` and
   `sqlstate: str | None` (`"57014"` when the server cancelled). There is no `"use case"` stage:
   the engine sees the deadline only at a yield point, so a deadline that passes while the use
   case runs is reported at the next one, the commit batch, as `"commit"`. In the `"backoff"`
   stage the last `40001` is its `__cause__`. It is distinct from `RetryExhausted` ("the row was
   contended" and "the deadline passed" call for different reactions).
4. **The commit batch: the budget applies up to `COMMIT`, not to it.** The statements before
   `COMMIT` carry the remaining budget server-side; a budget `57014` there is a definite rollback
   and becomes `RunTimeout`. `COMMIT` itself and what follows cannot be bounded without making the
   outcome unknown (PostgreSQL does not time out `COMMIT`; a cancelled sync-rep wait still
   commits), and the batch stays shielded from client-side cancellation (4.6).
5. **Commit outcome by position, not by SQLSTATE**, decided by the engine from the per-statement
   reply:
   - an error on a statement before `COMMIT`, or on `COMMIT` itself (a `40001` from the SSI
     pre-commit check, a deferred constraint), is a rollback, classified as usual (`40001` is
     retried);
   - a `COMMIT` result with the tag `COMMIT` means committed, whatever a later statement reports (a
     `57014` on the LSN query included; the LSN is then queried fresh, as on the replay path); the
     tag `ROLLBACK` (a transaction already aborted) is a rollback;
   - no `COMMIT` result and no error (connection lost) is unknown: `CommitUnknown`.
6. **An unknown outcome is resolved before any deadline or retry limit ends the run.** After
   `CommitUnknown` the engine yields its own command, `ResolveClaim` (`BEGIN` and the claim
   INSERT only, no `set_config`, no load), which the runner sends without a deadline check; it may
   wait on the earlier transaction. `ResolveClaim` is not counted as an attempt.
   - A `23505` means the earlier attempt committed: `Rollback`, then the replay path
     (`StoredResult` / `FreshLsn`, also unbounded), never an error.
   - A successful claim means it did not commit: a second claim of the same ID waits until the
     first transaction ends, and gets `23505` if it committed or proceeds if it rolled back (spike
     0003, reproduced). The engine yields `Rollback` - nothing is lost - and, with attempts and
     budget left, starts a normal attempt from `BEGIN` and the claim. With none left, the run
     ends with `RetryExhausted` or `RunTimeout`, both only after the outcome is known. This also
     closes the gap for `RetryExhausted` after a `CommitUnknown` on the last attempt.
   - Decided by the maintainer on 2026-11-26, over continuing in the resolving transaction
     (Alternatives).
   - **Amended with #17 (Proposed, 2026-12-24): `ResolveClaim` can fail too** - no connection, a
     server that is starting up, any error but `23505`. It is tried up to 8 times, with waits
     whose limit doubles from 100 ms to 5 s (full jitter; the deadline does not apply), about 11 s
     of waiting at most besides the tries themselves. Then the run ends with **`OutcomeUnknown`**, directly under
     `PlatinaError`, with the run ID as `run_id`. Repeating without a limit would keep a caller
     waiting as long as the database is down; ending at the first failure would give up during the
     failover that most often causes the unknown outcome. The numbers are a judgement, not a
     measurement. A `FreshLsn` that fails is no error: the run is committed, and the token's
     position is `None`.
   - For a **job ID**, a `23505` here does not say whose commit it was, because another worker may
     have waited for the claim: the run is `already_done`.
7. **No `lock_timeout` option and no retry of `55P03` in Phase 1** (#61; revisit with #64). A user
   who sets `lock_timeout` themselves gets `DatabaseError(55P03)`.

## Consequences
- "`timeout="2s"`" means what a caller expects for everything before `COMMIT`; a waiter behind a
  hot row either gets `40001` and retries inside its budget, or runs out of it and fails with
  `RunTimeout` (ADR-0005's hot-row text is unchanged).
- The server-side value is a per-statement ceiling, not the budget: within one round trip, N
  statements can each run up to the remaining time. In the shielded commit batch it is the only
  bound.
- A run can exceed its budget by its own `COMMIT` (deferred constraints, the WAL flush) - without
  limit when a synchronous standby is down, since PostgreSQL waits for it - and by the resolution
  of an unknown commit outcome.
- The engine's replay tests inject `DeadlineReached` at every yield point like any database error,
  and the per-statement `CommitBatch` reply with the error before, at and after `COMMIT`; after a
  `CommitUnknown`, no injected deadline may produce `RunTimeout` or `RetryExhausted`.
- `RunTimeout` is in `platina.core.errors` since #17.
- One `set_config` per round trip inside the pipelines that already exist: no extra round trip.
- `set_config` at the head of round trip 1 fixes the transaction's snapshot before the claim, so
  a claim that waits on a concurrent run with the same ID does so on a snapshot taken before the
  wait (with `SET LOCAL` the claim itself took it). Decision 6 does not carry such a snapshot
  forward: after `ResolveClaim` the engine rolls back.
- The run's budget replaces a smaller session, role or database default `statement_timeout`
  before `COMMIT` (Decision 2): a connection default no longer cuts a run short inside its
  budget, and an operator who relies on a short default for runs needs a short `timeout=`.
- If the server stops answering, neither runner can end the run by itself: the server bounds each
  statement, and a round trip in flight is not interrupted (Decision 2). `ResolveClaim` may
  wait without limit on the earlier transaction (it is unbounded by design, Decision 6).
- `timeout=` on `app.run` is a run option, not an async-function timeout (ruff `ASYNC109`, spike
  0001 L3): an outer `anyio.fail_after` around `app.run` is a cancellation (rollback unless the
  commit batch is running, no `RunTimeout`, no server-side limit, nothing in the sync runner).

## Alternatives considered
- **Retry `57014`** (option 2 of #61): spends more than the caller allowed and repeats the same
  wait; PostgreSQL singles out `40001` / `40P01` as retryable.
- **`SET LOCAL statement_timeout` once at `BEGIN` as the budget**: limits each statement, not the
  attempt (fact above), and resets on each attempt.
- **`transaction_timeout`**: terminates the session (`FATAL 25P04`), also during `COMMIT`'s
  deferred triggers, so a run past it loses its connection instead of rolling back one statement.
- **Continue in the resolving transaction after a successful `ResolveClaim`** (the earlier text of
  Decision 6): saves one round trip on a rare path, but the `claimed` state it needs broke the
  design 10.5 sketch twice in a row (a later retry sent neither `BEGIN` nor the claim and reported
  a commit), and the claim that waited holds an old snapshot, which raises the `40001` rate
  (spike 0003).
- **Bind `min(remaining, the connection's default statement_timeout)`**: keeps a smaller default
  in force, at the cost of reading the default once per connection; the maintainer chose the
  run's budget instead (Decision 2).
- **The runner maps `57014` to the deadline error itself**: it would have to know which statement
  is `COMMIT` and would report a committed run as rolled back on a post-`COMMIT` `57014`.
- **Bound the commit batch client-side too** (cancel it at the deadline): a cancel that lands on
  `COMMIT`'s deferred work or the sync-rep wait makes the outcome unknown or commits anyway - the
  shield exists to avoid exactly that.
- **`lock_timeout` + retry of `55P03`**: an option whose value interacts with `statement_timeout`
  and turns a wait into more retries on the rows ADR-0005 says cannot escape them (#64).

## History
- 2026-11-26 - created (Proposed) from the maintainer's #61 decision and pg-researcher's
  `statement_timeout` / commit-batch facts.
- 2026-11-26 - amended after the architect review: the engine emits the `set_config` statement
  and classifies every outcome (the runner reports facts), the remaining time never rounds to 0,
  an error on `COMMIT` itself is a rollback, an unknown outcome is resolved before `RunTimeout` or
  `RetryExhausted`, a non-budget `57014` stays `DatabaseError`, the sync runner's guarantee, the
  field types, the version range of the facts.
- 2026-11-26 - round 2 of the architect review: the resolving claim is its own command,
  `ResolveClaim`, never stopped by the deadline, and the replay reads are unbounded.
- 2026-11-26 - amended after an independent review: the five facts reproduced; `transaction_timeout`
  also fires during `COMMIT`'s deferred triggers; `set_config` takes the snapshot, needs a text
  parameter and replaces a smaller default; the `ROLLBACK` tag after an error; `bounded` as a
  property of the command and failed statements as facts the engine classifies; no second
  `BEGIN` / claim after `ResolveClaim`; consequences for an unresponsive server; open questions
  1, 2, 3 and 7.
- 2026-11-26 - the maintainer's decisions: after a successful `ResolveClaim` the engine rolls back
  and starts a normal attempt (Decision 6; continuing moved to Alternatives); `RunTimeout`'s
  stages are `load` / `backoff` / `commit` (no `use case`); the budget replaces a smaller default
  `statement_timeout` (Decision 2; `min(...)` moved to Alternatives). The open questions are
  answered and removed.
- 2026-11-26 - accepted by the maintainer, on the condition that the decisions above (Decisions 2,
  3 and 6) are in the text.
- 2026-12-24 - amended with #17 (Proposed): `ResolveClaim` is tried up to 8 times and then the run
  ends with `OutcomeUnknown`; a job's lost commit is `already_done`; no runner interrupts a round
  trip in flight; the version matrix of the facts is #38's.
