# Spike 0015: What `53200` under SERIALIZABLE means

- Design section: 4.6 (retry rule), 10.12; spike 0003, side finding (iv) and open question 5
- Issue: #74
- Date: 2026-12-25
- Code: `spikes/0015-ssi-out-of-memory/` (throwaway; raw output in `results/`, git-ignored)

## Question
Spike 0003 met `53200` ("not enough elements in RWConflictPool to record a read/write conflict") 23 times
and could not repeat it. The design retries only `40001` and `40P01`.

1. Where in PostgreSQL does it come from, and which transactions cause it?
2. Can it be produced on demand?
3. Does running the transaction again help? **It is retried like `40001`** if that saves runs in at least one
   of its causes, and the client can tell it from errors that would come again.
4. Can it come at `COMMIT`, and is the transaction rolled back then?
5. What else has this SQLSTATE, and how is it told apart?
6. Which settings avoid it?
7. What does `app.run` do with it, once the rule is built?

## Setup
- PostgreSQL 18.6 (`postgres:18`, arm64) in a container of its own, source read at `REL_18_6`; default
  durability and settings unless stated (`max_connections=100`, `max_pred_locks_per_transaction=64`).
- psycopg 3.3.9 (binary), Python 3.14.7; Apple M5 Pro, client and server on one machine.
- The machine was busy (load average 10 to 14): read rates as magnitudes. The counts of Q1, Q2 and Q6's
  first table are deterministic.

## Method
From the root of the repository; each script starts its container `platina-spike-0015-pg` on port 26434.

- `uv run python spikes/0015-ssi-out-of-memory/pools.py [long_readers|all_active|held_back|active_locks|sizing]`:
  interleavings in one thread that fill one table, compared with the sizes in the source.
- `.../load.py`: 64 workers, 1,000 transactions a second, with and without an older open transaction,
  under different retry rules.
- `.../meaning.py [commit|diagnostics|korean]`: the error at `COMMIT`; other errors with the SQLSTATE.
- `PYTHONPATH=. uv run python .../app.py`: use cases of `tests/market` through `App.run_sync`.

## Observations
Two causes look the same to the client: **too many SERIALIZABLE transactions at once**, and **one older
transaction that stays open**.

### Q1 - Where predicate.c raises 53200

`slots = MaxBackends + max_prepared_transactions`. `InitializeMaxBackends` (postinit.c) sets `MaxBackends = max_connections + autovacuum_worker_slots + max_worker_processes + max_wal_senders + 2`. With defaults, slots = 136; with `max_connections=300`, 336.

| Function | errmsg / errhint | Pool and size | At 100 / 300 connections |
|---|---|---|---|
| `SetRWConflict` | "not enough elements in RWConflictPool to record a read/write conflict" / "You might need to run fewer transactions at a time or increase \"max_connections\"." | RWConflictPool, 50 x slots | 6,800 / 16,800 |
| `SetPossibleUnsafeConflict` (READ ONLY transaction, at its first snapshot) | "... to record a **potential** read/write conflict", same hint | same pool | same |
| `CreatePredicateLock` (2 places) | "out of shared memory" / "You might need to increase \"max_pred_locks_per_transaction\"." | lock targets: setting x slots; locks: 2 x that | 8,704 and 17,408 / 21,504 and 43,008 |
| `ReleaseOneSerializableXact` (when summarizing) | same as the row above | locks | same |
| `predicatelock_twophase_recover` | "out of shared memory", no hint | transaction list, 10 x slots | crash recovery of prepared transactions only |

Both lock tables are `HASH_FIXED_SIZE`, so they borrow no spare shared memory.

**Committed transactions count too.**
- *Locks* of a committed transaction stay until no active SERIALIZABLE transaction has a snapshot xmin older than its end (`ClearOldPredicateLocks`). They are also cleared at a moment with no SERIALIZABLE transaction active.
- *Conflict records* need at least one active end. `ReleasePredicateLocks` drops them once both ends have committed.
- Summarizing starts only when the 10 x slots transaction list is full, not when a lock or conflict pool is full.
- So one active transaction can hold about 10 x slots records in one direction, and the pool is always 5 times that. Six such transactions empty it at any `max_connections`.

The comment in `PredicateLockShmemInit` accepts this: "Beyond that, there may be occasional transactions canceled when trying to flag conflicts. That's probably OK."

**Which open, idle transaction causes it** (pinned interleaving). C: 1,000 committed readers of one table, then new writers. D: transactions that each read 30 random rows by primary key and commit.

| Idle transaction | C: writer that fails (conflict pool) | D: transaction that fails (lock table) |
|---|---|---|
| none | never (30 tried) | never (3,000) |
| SERIALIZABLE, snapshot only | never | 210th |
| SERIALIZABLE READ ONLY, nothing else running at its start | never | never |
| SERIALIZABLE READ ONLY, started beside a writer | never | 210th |
| SERIALIZABLE with an xid | 7th | 209th |
| REPEATABLE READ, snapshot only | never | never |
| READ COMMITTED with an xid | 7th | 210th |
| READ COMMITTED with an xid, **in another database** | 7th | 210th |

So any long transaction that has written something, at any level and in any database of the cluster (a migration, a batch job), can cause it. The first transaction after the holder ended succeeded in every D case.

### Q2 - Reproduction on demand: yes, to the exact transaction

`uv run python spikes/0015-ssi-out-of-memory/pools.py [long_readers|all_active|held_back|active_locks|sizing]` (single-threaded)

**A. k open readers of a table, then writers that insert and commit one after another**

| max_connections | k | Predicted first failure (pool/k + 1) | Observed |
|---|---|---|---|
| 100 | 5 | none | none in 4,000 |
| 100 | 6 | 1,134 | 1,134 |
| 100 | 20 | 341 | 341 |
| 100 | 50 | 137 | 137 |
| 300 | 20 | 841 | 841 |

While the readers stay open:
- 0/20 retries at 50 ms intervals succeed.
- The same write under REPEATABLE READ succeeds, and so does a SERIALIZABLE write to a table nobody read.
- A SERIALIZABLE READ ONLY transaction fails with the "potential" message.

After one reader ends, 10/10 writes succeed (2/10 with k=50, because only 136 records were freed).

**B. n transactions all active: all read, then all write, nobody has committed**

| max_connections | n | First failing write | Predicted |
|---|---|---|---|
| 100 | 82 | none | none |
| 100 | 83 | 83rd | 83rd |
| 100 | 95 | 73rd | 73rd |
| 300 | 130 | none | none |
| 300 | 131 | 130th | 130th |

**Lock table, ordinary statements only.** See D above. Without any older transaction: 90 active transactions reading 30 rows by primary key per table fail in the third table.

**Spike 0003's 53200.** The script runs a close copy of its `insert_update` load (16 workers, `max_connections=300`, 3 x 10 s):

| Idle transaction | 53200, % of attempts |
|---|---|
| none | 0 |
| SERIALIZABLE, snapshot only (what its probe 2(a) tried) | 0 |
| READ COMMITTED with an xid | 71.5 (70.6-72.0), all in `SetRWConflict` |

This gives a sufficient cause and explains why that probe found nothing. It does not prove what happened in that run.

### Q3 - Is a retry sensible?

`load.py`: 64 workers, 1,000 runs/s offered, 5-15 ms of "use case" time inside each transaction, 3 x 10 s. 40001 is always retried; the rules differ only for 53200:
- **surface**: 53200 ends the run (the behaviour before ADR-0022)
- **design**: 4 attempts, base 10 ms, full jitter
- **patient**: 5 attempts, base 50 ms, full jitter

`rooms` reads 10 rows of a room and updates one. `orders` inserts an order (uuid7) and 3 items with a foreign key.

**Runs that succeeded, %, median (range)**

| Load | Older transaction | surface | design | patient |
|---|---|---|---|---|
| rooms | none | 100 | 100 | 100 |
| rooms | SERIALIZABLE, always open | 0 | 0 | 0 (only 161 runs/s started) |
| rooms | xid, always open | 96.2 (95.7-96.5) | 99.1 (99.1-99.4) | 100 |
| rooms | SERIALIZABLE, 2 s of every 5 | 80.6 | 81.4 | 97.5 |
| rooms | xid, 2 s of every 5 | 99.5 (98.9-99.5) | 99.9 | 100 |
| orders | none | 100 | 100 | 100 |
| orders | SERIALIZABLE, always or 2 s of 5 | 100 (one run 99.2) | 100 | 100 |
| orders | xid, always open | 44.4 (43.2-44.4) | **35.9 (32.4-41.7)** | 78.5 (77.2-82.0), only 488 runs/s started |
| orders | xid, 2 s of every 5 | 84.0 | 86.1 | 98.4 |

- `orders`, xid always open, successful runs/s: surface 444 / 432 / 444, design 416 / 324 / 359, patient 382 / 413 / 312. **Retrying completes less work here.** Read from the source, not measured separately: retries remove the idle moments in which PostgreSQL cleans up.
- With SERIALIZABLE always open, `design` makes 4.0 attempts per run for nothing. `patient` keeps workers asleep, so most of the offered runs never start.
- With the 2 s bursts, `patient` pays in latency: p99 about 0.9 s, against 30-37 ms for `rooms` under the other two rules.

**No older transaction, only concurrency** (`claims` load back to back, `max_connections=100`)

| Workers | surface | design | Reps |
|---|---|---|---|
| 32, 48 | 100 % | 100 % | 1 |
| 64 | 99.55 % | 100 % | 1 |
| 80 | 74.3 % | 99.98 % | 1 |
| 95 | 51.7 / 52.4 % | 99.4 / 99.5 % | 2 |

At 95 workers `design` also completes more: about 34,400 successes in 8 s against 25,600.

### Q4 - 53200 at COMMIT

**Yes, but only through work that COMMIT itself triggers, and the transaction is rolled back.**

- *Source:* `CommitTransaction` (xact.c) runs `AfterTriggerFireDeferred` first. `PreCommit_CheckForSerializationFailure` raises only 40001 and allocates nothing from the pools. Both come before `RecordTransactionCommit`. An error after that point is a PANIC ("cannot abort transaction %u, it was already committed"), so it reaches the client as a lost connection, not as a 53200.
- *Experiment* (`meaning.py commit`, 5 repetitions each):

| Pool filled while the transaction was open | COMMIT | `pg_xact_status` | Row visible |
|---|---|---|---|
| lock table, deferred foreign key | 53200, 5/5 | aborted | no |
| conflict pool, deferred trigger that writes | 53200, 5/5 | aborted | no |
| lock table, no deferred work | ok, 5/5 | committed | yes |
| conflict pool, no deferred work | ok, 5/5 | committed | yes |

*Caveat:* a statement sent after `COMMIT` in the same pipeline (the WAL position query) could fail with an ordinary "out of memory" 53200 after a successful commit. The position of the failed statement must decide.

### Q5 - Other meanings, and telling them apart

`meaning.py diagnostics korean`:

| Case | message_primary | source_file / source_function | Same transaction again, alone |
|---|---|---|---|
| lock table of SSI full | out of shared memory | predicate.c / CreatePredicateLock | ok |
| RWConflictPool empty | not enough elements ... | predicate.c / SetRWConflict or SetPossibleUnsafeConflict | ok |
| one transaction takes too many locks | out of shared memory | lock.c / LockAcquireExtended | **53200 again** |
| lock table filled by another session | out of shared memory | lock.c / LockAcquireExtended | ok |
| prepared transactions used up | maximum number of prepared transactions reached | twophase.c / MarkAsPreparing | ok (slot free) |
| palloc failure (`work_mem=4GB`, address space limited) | out of memory | mcxt.c / MemoryContextAllocationFailure | **53200 again** |

- psycopg raises `psycopg.errors.OutOfMemory` for all of them. `diag.source_file`, `source_line` and `source_function` were set every time. Platina's `DatabaseFault` had only `cause` then.
- With `lc_messages=ko_KR.UTF-8`, message and hint are translated; `source_file` and `source_function` are unchanged. The setting name in the hint also survives translation.
- predicate.c and lock.c share the same primary message, so the message alone is not enough even in English.
- The function names in predicate.c are the same in 14.0, 15.0, 16.0, 17.0, 18.6 and master. Line numbers change; do not use them.
- `lock.c` is ambiguous: transient or permanent, with identical fields.
- Exceeding `work_mem` is not an error: the same query with the default `work_mem` succeeded.

### Q6 - Settings

**No setting makes it disappear; the length of the longest transaction decides.**

**Deterministic limits** (A: 20 open readers; D: one idle SERIALIZABLE transaction)

| Settings | A fails at writer | D fails at transaction | Shared memory |
|---|---|---|---|
| default | 341 | 209 | 150 MB |
| max_connections=300 | 841 | 631 | 162 MB |
| max_connections=1000 | 2,591 | 2,186 | 197 MB |
| max_prepared_transactions=200 (same slots as 300 connections) | 841 | 631 | 159 MB |
| max_pred_locks_per_transaction=256 | 341 | 1,086 | 157 MB |
| max_pred_locks_per_transaction=1024 | 341 | 4,888 | 183 MB |
| 300 connections and 1024 | 841 | never (12,000) | 240 MB |

**Under load, older transaction always open, rule `surface`, 2 runs: success %**

| Settings | rooms, SERIALIZABLE | rooms, xid | orders, SERIALIZABLE | orders, xid |
|---|---|---|---|---|
| default | 0 | 96 | 100 | 44 |
| max_pred_locks_per_transaction=1024 | 100 | 100 | 100 | 38-44 |
| max_prepared_transactions=900 (1,036 slots) | 99-99.6 | 99.7-99.8 | **72** | 50-55 |
| both | 100 | 100 | 98-100, one run overloaded (779 runs/s, 28 % 40001) | 36-45 |
| idle_in_transaction_session_timeout=1s | 100 | 99.8-99.9 | 100 | 78-81 |
| idle_in_transaction_session_timeout=5s | 21 | 97 | 100 | 45-50 |

(The timeout rows reopen the older transaction at once, so "1s" means it is never older than 1 s.)

- `max_pred_locks_per_transaction` fixes the lock-table kind cheaply: +33 MB for 1024 at 136 slots. It does nothing for RWConflictPool.
- More slots only delay the RWConflictPool kind, and with 64 locks per transaction they made `orders` beside a SERIALIZABLE transaction worse.
- With the default `max_pred_locks_per_relation=-2`, raising the lock setting also raises the point at which row locks become a relation lock.
- The hint "increase max_connections" is therefore weak advice. What works: short transactions everywhere in the cluster, a timeout on idle ones, and fewer concurrent SERIALIZABLE transactions than about sqrt(50 x slots) (82 at the default).

### Not established
- What caused spike 0003's original 23 errors (only a sufficient cause).
- `ReleaseOneSerializableXact` and the recovery case: read in the source, never triggered.
- `transaction_timeout` (PostgreSQL 17+), which should also cover busy long transactions: not tested.
- Whether poolers or managed services (PgBouncer, Aurora) pass `source_file` through.
- READ ONLY **DEFERRABLE**: only plain READ ONLY was tested; the source shares the path.

### Q7 - `app.run` with the rule
20 idle SERIALIZABLE transactions had read `accounts`. 340 transfers committed; the 341st failed in each of
its 20 attempts within 1.8 s, with the `RetryExhausted` of ADR-0022. The prediction of Q2 A for 20 readers is
341. Another transfer began, the 20 transactions ended 15 ms later, and it committed in its fourth
attempt, after 64 ms.

## Verdict
**`53200` of SSI is a conflict and is retried like `40001`; no other `53200` is** (ADR-0022, Proposed).
- A retry is what the concurrency case needs. It does not help while an old transaction is open, so the
  final error names that cause.
- `source_file` is the only thing that tells them apart in every language. The driver now reports it.
- Section 7.3 gets the settings: a timeout for idle transactions, more predicate locks, a bound on the
  transactions at once. PostgreSQL's own hint, a higher `max_connections`, only delays the failure.
- The backoff stays as it is.

## Reproduction
Reproduced by `pg-researcher` (2026-12-25, PostgreSQL 18.6) with its own scripts on a server with 49 slots,
and with this code on another port; it had seen these results before it wrote its own. Q1 to Q6 were first
established by another run of the same sub-agent, Q7 by the implementer; Q7 has not been rerun.

- Confirmed: `53200` from `predicate.c`; the first failure at pool/k + 1 (246 and 123 on its server, the
  numbers above on this one); the error at `COMMIT` only through deferred work, with the transaction aborted;
  about 470 to 520 runs per round that committed after a `53200`.
- More exact: an idle transaction with an xid fills the lock table only when SERIALIZABLE transactions
  overlap.
- The load table was rerun only briefly on a very busy host (load average up to 98): directions, not values.
- **New: a leak in PostgreSQL.** A `SERIALIZABLE READ ONLY` transaction, also `DEFERRABLE`, that fails with
  "potential read/write conflict" (`SetPossibleUnsafeConflict`) leaves its entry in the server's list of
  transactions. With every session closed, about 850 of the next 1,000 SERIALIZABLE transactions then failed
  with `53200`, until a restart (18.6 on four servers; also 14.25 and 17.11). Neither ending old transactions
  nor retrying helps then. It has not been reported to PostgreSQL.
