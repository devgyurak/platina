# ADR-0022: A run is tried again when SSI has no room

- Status: Proposed
- Date: 2026-12-25
- Related: design sections 4.6, 7.3, 8.3, 10.12; issue #74; ADR-0008, ADR-0013; spikes 0003, 0015

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- Section 8.3 retries `40001` and `40P01`. Under SERIALIZABLE PostgreSQL can also fail with `53200`, when
  its tables of what transactions have read are full. Until now that ended the run.
- Spike 0015: this has two causes that look the same to the client. Either too many SERIALIZABLE
  transactions overlap, and a retry helps (52 % of the runs succeeded without, 99.5 % with four
  attempts). Or one older transaction stays open, anywhere on the server, and no retry helps until it
  ends.
- A third cause is a defect of PostgreSQL (spike 0015, found in 14, 17 and 18). A `SERIALIZABLE READ ONLY`
  transaction, `DEFERRABLE` or not, that itself fails with this `53200` leaves an entry behind on the server.
  From then on most SERIALIZABLE transactions failed with it (about 850 of 1,000), also with every other
  session closed, until the server was restarted.
- The attempt is rolled back in the first two, also when the error comes at `COMMIT`.
- Other errors have the same SQLSTATE and even the same text: a transaction that takes too many locks
  (`lock.c`), a failed allocation (`mcxt.c`). Some of them fail again every time.

## Decision
1. **A `53200` that `predicate.c` raised is a conflict**: rollback, backoff and another attempt, with the
   attempts, waits and budget of `40001`. Every other `53200` ends the run with a `DatabaseError`, also
   when the server does not say which file raised it.
2. **The driver reports the file**: `DatabaseFault.source_file`, passed on in the engine's reply. It is
   part of PostgreSQL's error message protocol, is not translated, and names `predicate.c` in every
   version from 14 to 18.
3. **When no attempt is left**, `RetryExhausted` says that the server has no room to track SERIALIZABLE
   transactions, to look for the oldest `xact_start` in `pg_stat_activity`, and that only a restart helps
   when no transaction is open.
4. **A query is not retried**, also with `consistency="serializable"` (ADR-0019: no query is). It is the one
   statement of Platina that is `SERIALIZABLE READ ONLY`, so each new attempt could leave one more entry.

## Consequences
- With an old transaction open, runs that fail do so after four attempts instead of one. In one of the
  measured loads that completed 5 to 25 % less work than giving up at once.
- The position of the failed statement still decides whether the run committed (ADR-0008): a `53200`
  after `COMMIT` is not a conflict.
- Section 7.3 names the settings that avoid it. None of them makes up for a transaction that stays
  open.
- An application that uses `consistency="serializable"` on a server short of this room can bring the third
  cause about. The settings of section 7.3 make that less likely, and nothing in Platina can undo it.
- A proxy that drops the field turns the retry off. That is today's behaviour.

## Alternatives
- **Leave it an error.** Safe, but it fails runs that the next attempt would commit, and it looks like a
  broken server.
- **Retry every `53200`.** Repeats work that cannot succeed, on a server that is short of memory.
- **Tell them apart by the message.** `predicate.c` and `lock.c` share the text "out of shared memory",
  and the server translates it.
- **Longer waits for it.** They got more runs through short bursts (97.5 instead of 81 %), and kept the
  workers asleep when the cause stayed.

## History
- 2026-12-25 - proposed with #74.
