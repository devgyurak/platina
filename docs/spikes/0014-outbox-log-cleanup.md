# Spike 0014: Key and cleanup of the outbox log

- Design section: 9.5 ("Write amplification and cleanup cost of the run ID and job tables"; this is
  the outbox half), 8.4 (outbox log and consumer checkpoints)
- Issue: #73
- Date: 2026-12-25
- Code: `spikes/0014-outbox-log-cleanup/` (throwaway; raw output in `results/`, git-ignored)

## Question
#23 creates the outbox log. Three things have to be known first, because each is expensive to change
in a user's database:

1. Is the log partitioned by time, so that old events go by dropping a partition, or is a batched
   `DELETE` enough?
2. What is its key? Consumers read in the order `(xid, seq)`, only rows with `xid <
   pg_snapshot_xmin(pg_current_snapshot())` (section 8.4). `(xid, seq)` can be the primary key of a
   plain table; on a table partitioned by time the key must contain the time (spike 0004, P1).
3. What does an event cost in WAL?

**Partitions are worth it** if a batched `DELETE` slows the INSERTs or the reader in every round,
cannot keep up with the insert rate, or lets the table grow without a bound. **A plain table is
enough** if it does none of these. **`(xid, seq)` is the key** if the reader's query is an index scan
that reads only the rows it returns, before, during and after a cleanup.

## Setup
- Host: Apple M5 Pro (15 cores); Docker VM, client and server on the same machine.
- PostgreSQL 18.6, the durable profile of `docker-compose.yml`: `fsync`, `full_page_writes` and
  `synchronous_commit` on, data checksums on, `shared_buffers` 256 MB, `max_wal_size` 1 GB (the
  default), autovacuum on.
- Python 3.14.7 and psycopg 3.3.9.
- The machine was not quiet (other programs ran beside it), and latencies moved by a factor of ten between
  rounds, also without a cleanup. So only effects that show in every round, or that follow from a lock,
  are used below. The WAL of a single statement comes from `EXPLAIN (ANALYZE, WAL)`, which counts its own
  records only; the WAL of a whole cleanup is a difference of positions in the server's WAL and
  includes what the inserts wrote.

## Method
Layouts. The columns are the same: `xid xid8 DEFAULT pg_current_xact_id()`, `seq bigint GENERATED
ALWAYS AS IDENTITY`, `at timestamptz DEFAULT now()`, `type text`, `aggregate_id text`,
`aggregate_version bigint`, `payload jsonb` (218 characters).

| Layout | Key | How old events go |
|---|---|---|
| `key` | `PRIMARY KEY (xid, seq)`, no other index | batched `DELETE` of the oldest rows in key order |
| `id` | `PRIMARY KEY (seq)` and an index on `(xid, seq)` | the same, by that index |
| `parts` | `PRIMARY KEY (xid, seq, at)`, `PARTITION BY RANGE (at)`, one partition per day | `DROP TABLE` of a partition |

A batch takes the next 10,000 rows in key order **after the last key of the batch before**, deletes
those of them that are old enough, and needs no index on the time. The cleanup ends with the first
batch that has no old row. This is the statement #23 runs:

```sql
WITH batch AS MATERIALIZED (SELECT ctid, xid, seq, at < $1 AS expired FROM log
       WHERE (xid, seq) > ($2, $3) ORDER BY xid, seq LIMIT 10000),
     gone AS (DELETE FROM log WHERE ctid = ANY (ARRAY(SELECT ctid FROM batch WHERE expired))
       RETURNING 1),
     last AS (SELECT xid, seq FROM batch ORDER BY xid DESC, seq DESC LIMIT 1)
SELECT (SELECT count(*) FROM batch WHERE expired), (SELECT count(*) FROM gone), last.xid, last.seq
FROM last
```

The first version of this spike began every batch at the start of the index and ended with the first
batch that was not full. The reproduction showed what is wrong with both; O6 compares them. Everything
below was measured again with the statement above.

The reader asks every 50 ms for the next 1,000 rows after its position:
`SELECT xid, seq, payload FROM log WHERE (xid, seq) > ($1, $2) AND xid <
pg_snapshot_xmin(pg_current_snapshot()) ORDER BY xid, seq LIMIT 1000`.

`uv run python spikes/0014-outbox-log-cleanup/bench.py <part>`, on the durable profile, in a database
of its own (`spike0014`):

1. `wal`: WAL bytes of the INSERT of one event, the mean of 10,000 on a table that holds 500,000,
   without the few that wrote a full-page image; and of a deleted row, over ten batches right after a
   checkpoint, images included.
2. `plan`: `EXPLAIN (ANALYZE, BUFFERS)` of the reader's query on 2,000,000 rows (700 different
   transaction IDs), from a position near the end and from the very beginning, after a delete of the
   older half without a `VACUUM`, and after one.
3. `cleanup`: 4,000,000 rows of four days, two of them old. Eight writers insert 400 events a second in
   total on a fixed schedule, a transaction each (`SERIALIZABLE`), and one reader follows them. 20 s
   without maintenance, the cleanup, then `VACUUM` for `key` and `id`. Three rounds, the layouts in turn.
4. `open`: the cleanup of 400,000 rows (half of them old) while one transaction that has written an
   event stays open for 5 s.
5. `steady`: 20 cycles of 200,000 INSERTs, a cleanup of the oldest 200,000 and a `VACUUM`, with
   400,000 rows kept. Reported: the size after each cycle.
6. `snapshot`: the cleanup of 1,000,000 of 2,000,000 rows, without other load, with and without one idle
   SERIALIZABLE transaction whose snapshot is older; each batch from the start of the index, and each
   after the last key.
7. `locks`: three ways to empty a partition while a transaction that has written an event stays open for
   3 s. `refusals`: what PostgreSQL refuses on a partitioned log. `young`: rows that are not old in front
   of 50,000 old ones.

## Observations

**O1 - WAL of one event**, without the commit record: `key` 456 bytes, `id` 522, `parts` 465. The second
index costs 66 bytes. **Deleting a row costs 412 bytes** right after a checkpoint, in both layouts, most
of it the images of the pages (4,547 images for 100,000 rows).

**O2 - A reader that keeps up reads only its rows.** From the current position its query is an index scan at
every stage: 52 buffers for 1,000 rows, under 4 ms, for `key` and `id`. From the very beginning, the
first read after a delete of a million rows without a `VACUUM` visits their rows: 52,990 buffers, 0.7 s
(`key`) and 1.3 s (`id`), and 52 buffers again after the `VACUUM`. On `parts` the query reads every
partition: 61 to 69 buffers.

**O3 - Deleting 2,000,000 of 4,000,000 rows beside 400 inserts a second** (rounds 1 / 2 / 3):

| Layout | Cleanup, s | `VACUUM`, s | WAL, MB (cleanup + `VACUUM`) | INSERT p99 before, ms | during the cleanup | during the `VACUUM` |
|---|---|---|---|---|---|---|
| `key` | 7.0 / 5.4 / 5.5 | 4.5 / 3.6 / 3.0 | 832 + 765 / 847 + 678 / 832 + 730 | 91 / 8 / 12 | 271 / 11 / 12 | 142 / 243 / 198 |
| `id` | 7.7 / 4.6 / 5.6 | 8.6 / 4.7 / 3.9 | 832 + 800 / 890 + 700 / 832 + 793 | 57 / 22 / 62 | 280 / 14 / 22 | 2,094 / 271 / 289 |
| `parts` | 0.2 / 0.2 / 0.1 | - | 0.1 to 0.2 | 724 / 1,083 / 7 | 13 / 842 / 6 | - |

No insert and no read failed. The cleanup itself did not slow the inserts in every round; **the `VACUUM`
after it did**: their p99 was 142 to 243 ms with `key`, against 8 to 91 ms before, for the 3 to 5 s
that it took. (Autovacuum does the same work more slowly; it was not measured apart.) The delete
removed 285,000 to 373,000 rows a second with `key`, some 700 times the rate at which events arrived.
The cleanup wrote about 416 bytes of WAL per deleted row, the inserts beside it included, and its `VACUUM`
340 to 400 more: together more than the 456 bytes of the INSERT, the delete alone a little less.

Both the WAL of the `VACUUM` and its effect on the inserts belong to **a cleanup that writes more WAL than
`max_wal_size` lets pass without a checkpoint**. The review of this spike saw one requested during the
cleanup of 2,000,000 rows, and the `VACUUM` after it write some 135,000 page images. For 1,000,000
deleted rows, with no checkpoint between, it measured 415 bytes a row for the cleanup and 44
(`key`) and 67 (`id`) for the `VACUUM`, and slower inserts during it in one run of four.

**O4 - The same cleanup while another run is open for 5 s** (three rounds):

| Layout | Cleanup, s | INSERT p50, ms | max, ms |
|---|---|---|---|
| `key` | 0.34 / 0.44 / 0.44 | 4 / 5 / 5 | 11 / 36 / 20 |
| `id` | 0.28 / 0.39 / 0.49 | 4 / 4 / 5 | 12 / 19 / 20 |
| `parts` | 5.04 / 5.10 / 5.05 | **2,622 / 3,608 / 3,092** | **5,018 / 5,065 / 5,026** |

As in spike 0013 (O4 there): `DROP TABLE` of a partition waits for every transaction that has written an
event, and every run that emits one, and the reader, queue behind it.

**O5 - Neither plain layout grows without a bound.** Over 20 cycles the table of both alternates
between 149 and 223 MB; the index of `key` stays at 25 MB, the two of `id` at 43 MB.

**O6 - Where a batch starts decides what an old snapshot costs** (1,000,000 of 2,000,000 rows, one run
each):

| Each batch starts | Without an older snapshot, s | With one, s | Buffers of the last batch, without | with one |
|---|---|---|---|---|
| at the start of the index | 2.4 | 12.9 | 14,347 | 59,801 |
| after the last key of the one before | 2.3 | 2.4 | 953 | 920 |

The last batch is the one that finds no old row. From the start of the index it passes every deleted row
again before it knows that. After the last key, a batch that deletes
touches some 31,000 buffers, with or without the snapshot; from the start of the index some 21,000, and
more with each batch beside a snapshot (both measured by the review).

**O7 - Partitions can be emptied without a stall, and have two limits.** Longest INSERT while a run is open
for 3 s, in ms (three rounds): `DROP TABLE` 3,017 / 3,009 / 3,011; `DETACH ... CONCURRENTLY` and then
`DROP TABLE` 18 / 38 / 128; `TRUNCATE` of the old partition 64 / 9 / 66. An event of a day that has no
partition is refused (23514), which fails the user's run. A default partition would take it, and with
one `DETACH ... CONCURRENTLY` is refused (55000).

**O8 - Young rows in front of old ones.** With 1 and with 9,999 of them the cleanup removes all 50,000 old
rows. With 10,000, a whole batch, it ends at once and removes none.

## Verdict
**Do not partition; the key is `PRIMARY KEY (xid, seq)`, and it is the only index.**

One of the question's three conditions for partitions **is met**: in every round the inserts were slower
while old rows were removed, through the `VACUUM` that a `DELETE` needs. The other two are not: the
delete is hundreds of times faster than the events arrive, and the sizes stay level. By the criterion
alone partitions would be worth it, and they also save the WAL of the delete. The plain table is chosen
all the same, for a reason the question did not name:

- **A partition that is missing fails the user's run** (O7). Somebody has to create the next ones in time,
  in every user's database, and Platina may not: nothing but its schema command runs DDL (ADR-0009,
  Decision 2), and an application that only writes events runs no worker. The way out, a default
  partition, takes away the one way to drop a partition that leaves no trace and does not stall. A
  cleanup that does not run costs a plain table disk space only.
- **A ring of fixed partitions** (a slot computed from the time, say one for each of eight days, and
  `TRUNCATE` of the oldest) has neither limit. It was not built here; the review tried one, and it took
  events of any day and truncated in 0.04 to 0.07 s beside an open run. It is not chosen now, for what
  follows from how it works:
  - The number and the width of the slots fix how long events stay. `older_than` is then a matter of
    DDL in the user's database, not an argument of the cleanup.
  - A cleanup that comes a round too late finds new events among the old ones in the slot, and must not
    truncate it. The batched `DELETE` is needed all the same, for that case.
  - `TRUNCATE` is not MVCC-safe: a reader whose snapshot is older finds the slot empty instead of the
    events it should see.
  - `(xid, seq)` alone is no longer a key, and every read looks into every slot.

  What it saves, the WAL and the `VACUUM`, matters only to a log with millions of events to delete at a
  time. **For such a log it is the candidate.** Changing over later means a new table and a copy of the
  events that are kept, days of them and not a history; the order `(xid, seq)` and the reader's query
  stay.

What it changes: [ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md) Decision 4 is answered for
the outbox log.

What that costs: a cleanup of millions of events writes, with its `VACUUM`, more WAL than their inserts did,
and the inserts are slower while the table is vacuumed. At the 400 events a second of this spike a day has
34.6 million events: by the rates above, which were not measured at that size, some two minutes of deleting
and in the order of 27 GB of WAL. **A log of that size is where this decision should be measured again.**

For #23 and #31:
- The query of a reader that keeps up is an index scan over the rows it returns, before, during and
  after a cleanup. One that starts before the deleted rows passes them until the next `VACUUM`.
- **Each batch of the cleanup starts after the last key of the one before** (O6).
- **It ends with the first batch that has no old row**, not with the first that deletes fewer than
  10,000: one young row in front (a clock that jumped, a transaction that was open for long) would
  end it at once, and so would a second cleanup that deleted the batch first. A whole batch of
  young rows in front still ends it (O8); the next cleanup after they have aged removes the rest.
- `(xid, seq)` names an event. `seq` is an identity column, and nothing else makes it unique.
- The cleanup knows only the age of an event. **A consumer that is behind misses what it deletes, and
  cannot notice it**, because `seq` has gaps anyway. Once consumers exist, the cleanup must stop at the
  oldest of their positions (#31).
- **A dump restored into another cluster starts with low transaction IDs again**: every row and
  position of the old one is then ahead of `pg_snapshot_xmin`, and a consumer waits until the new
  cluster has caught up. The new events sort before the old ones, so the cleanup finds no old row
  either until they have aged. `pg_upgrade` keeps the counter, and so, by how it works, does a physical
  replica. #31 has to say what to do about it.

Not measured: a replica, a table much larger than memory, autovacuum in place of `VACUUM`, a day's worth of
events at the full rate, and a machine without other load.

## Reproduction
By the `pg-researcher` sub-agent on 2026-12-25, from this text alone, with scripts of its own in a
database of its own; PostgreSQL 18.6 (durable profile), psycopg 3.3.9, Python 3.14.7; load average 7 to
24. It reproduced the first version of the measurements, whose batches began at the start of the index. The
text above was corrected afterwards, and everything was measured again with the corrected statement
and with the variants that the reproduction had added (O6 to O8). Its sizes and bytes differ from
those above by up to 44 % (indexes 36 and 54 MB against 25 and 43, an INSERT 487 bytes against
456), and lead to the same answers.

**The corrected statement was run again by an adversarial review**, on 2026-12-25, in a database of its
own on the same server: `bench.py` in part at a smaller size, and scripts of its own. It confirmed the
INSERT's 456 bytes; the cleanup's 416 bytes a row and 371 to 374 for the `VACUUM` at full size; O4 (one
round); the sizes of O5; O6 at a quarter (0.3 and 0.4 s after the last key, 0.4 and 0.7 s from the
start); O7 in three rounds; O8. It found the 412 bytes of O1, where this text had 206: half of the
batches had deleted nothing. Its host was too busy to confirm or refute the latencies of O3.

What follows is about the first version: the line on the batch statement and the first three rows on older
snapshots describe batches that begin at the start of the index.
- **O1** confirmed: 487 (`key`), 553 (`id`) and 496 (`parts`) bytes per event without full-page images,
  489, 556 and 499 with them, counted from the events' own WAL records.
- **O2** confirmed at the current position (53 buffers). From the beginning, the first read after a
  one-statement delete of a million rows took 53,046 buffers and 240 to 337 ms, the next ones 3,885.
  While an older snapshot was open, every read took about 49,000.
- **O3** confirmed: 476,000 to 511,000 rows a second on `key`. In 14 pairs of 1 s windows the inserts' p99
  was 12.5 ms during a delete and 10.2 ms without (medians), but 163 to 188 ms in three of the 14; no
  window without a delete exceeded 19 ms. The reader's query on `key` had a p99 of 1.4 to 6.4 ms during
  the delete and 1.3 to 1.8 ms before.
- **An older snapshot**, that of one idle SERIALIZABLE transaction:

  | Deleted | Without it, s | With it, s |
  |---|---|---|
  | 1,000,000 of 2,000,000 rows, no writers | 1.0 | 8.2 |
  | 2,000,000 of 4,000,000 rows, no writers | 3.2 | 41.8 |
  | the same, beside 400 inserts a second | 3.2 to 4.2 | 28.6 to 30.7 |
  | 1,000,000 of 2,000,000 rows, each batch after the last key | 1.3 | 1.6 |

- **O4** confirmed in 3 of 3 rounds with a run open for 3 s; the reader waited too. Longest insert, ms:

  | Maintenance | Rounds |
  |---|---|
  | `DROP TABLE` / `CREATE TABLE ... PARTITION OF` | 3,007 to 3,014 |
  | `DETACH ... CONCURRENTLY`, then `DROP TABLE` | 11 / 14 / 11 |
  | `TRUNCATE` of the old partition | 11 / 17 / 10 |
  | batched `DELETE`, no partitions | 11 / 13 / 12 |
  | `DROP TABLE` with a `lock_timeout` of 50 ms and retries | 68 / 63 / 62 |

- **O5** confirmed over 22 cycles: the table between 135 and 203 MB, the indexes 36 MB (`key`) and 54 MB
  (`id`).
- **The batch statement** deleted no wrong row and none twice in 13,766 batches beside writers, two other
  cleanups and `VACUUM`, with 1.17 million reused `ctid`s. It is an index scan and a Tid Scan from 20,000
  rows on, also without `ANALYZE`; smaller tables get a sequential scan. With one row dated in the
  future in front of 50,000 old ones it deleted 9,999 and ended (the end rule has changed since, O8).
- **A reader far behind** was not slowed by the cleanup and missed 910,000 events without an error.
- **A restored dump**, simulated with transaction IDs a billion ahead: a consumer reads none of the new
  events from its old position, and with 10,100 new events in front the cleanup deleted nothing.
- Not reproduced: `parts` in O3, and a real second cluster.
