# Spike 0013: Cleanup cost of the run-ID tables

- Design section: 9.5 ("Write amplification and cleanup cost of the run ID and job tables"; this is
  the run-ID half)
- Issue: #72
- Date: 2026-12-24
- Code: `spikes/0013-run-id-table-cleanup/` (throwaway; raw output in `results/`, git-ignored)

## Question
ADR-0009 ships no DDL for `run_claim` and `run_result` before one thing is known: must they be
partitioned, because deleting expired rows costs too much, or is a plain table with a batched
`DELETE` enough? The partition key has to be part of the primary key, so changing it later rewrites
the table in every user's database.

Every command inserts a claim. Three kinds of run ID meet in the table (design 4.6): automatic ones
(uuid7), job IDs (uuid7, made when the job was), and caller keys (any string).

**Partitions are worth it** if a batched `DELETE` slows concurrent claims noticeably, cannot keep up
with the insert rate, or lets the table grow without a bound. **A plain table is enough** if it does
none of these, or if a partitioned one has a cost of its own that a command can meet: a claim that
waits for the maintenance, or one that finds no partition.

## Setup
- Host: Apple M5 Pro (15 cores); Docker VM, client and server on the same machine.
- PostgreSQL 18.6 (Debian 18.6-1.pgdg13+2, aarch64), the durable profile of `docker-compose.yml`:
  `fsync`, `full_page_writes` and `synchronous_commit` on, `shared_buffers` 256 MB, autovacuum on.
- Python 3.14 and psycopg 3.3 of `uv.lock`.
- **The machine was not quiet**: the load average was 20 to 33 on 15 cores during `cleanup` and
  `open`, from other containers and from this repository's own tests. Single latencies are
  therefore noisy (the p99 of a phase without maintenance ranges from 7 to 2,300 ms). Only effects
  that show in every round, or that follow from a lock, are used below. WAL bytes and sizes do not
  depend on the load.

## Method
Layouts, all with the primary key as the only unique key:

| Layout | Table | How expired rows go |
|---|---|---|
| `plain` | `id text COLLATE "C" PRIMARY KEY` | batched `DELETE` of a range of `id`: a uuid7 sorts by time |
| `btree` | the same + `claimed_at timestamptz DEFAULT now()` with a B-tree index | batched `DELETE` by `claimed_at` |
| `brin` | the same with a BRIN index | batched `DELETE` by `claimed_at` |
| `parts` | `plain`, `PARTITION BY RANGE (id)`, one partition per day, a default one for caller keys | `DROP TABLE` of a partition |
| `parts-nodefault` | the same without the default partition | `DETACH PARTITION ... CONCURRENTLY`, then `DROP TABLE` |

`uv run python spikes/0013-run-id-table-cleanup/bench.py <part>`, on the durable profile, in a
database of its own (`spike0013`):

1. `wal`: WAL bytes per claim (one transaction each, on a table that holds 500,000), 10,000 of them
   without the checkpoint's full-page images and 10,000 with them; the same for a caller key's claim and
   its result row, with a fingerprint of 32 bytes and with one of 1 kB.
2. `cleanup`: a table of 4,000,000 rows of which 2,000,000 are expired. Eight writers claim 400 IDs a
   second in total, on a fixed schedule, so that a stall shows in the latencies of the claims it
   delays. 20 s without maintenance, then the cleanup of the layout, then `VACUUM` where rows were
   deleted. The batch is `DELETE FROM claim WHERE ctid = ANY (ARRAY(SELECT ctid FROM claim WHERE id <
   $1 ORDER BY id LIMIT 10000))`, each one its own transaction. Reported: how long it took, its WAL, and the claims' p50 / p99 / maximum in each phase.
   Three rounds, the layouts in turn.
3. `open`: the same cleanup, on 400,000 rows of which 200,000 are expired, while one transaction that has claimed an ID stays open for 5 s, as a slow
   run does. Reported: the longest claim of the others.
4. `rules`: spike 0003's checks on every layout - a claim takes no SIRead lock, a reused ID is
   `23505`, a second claim waits for the first and gets `23505` after a commit; and what a claim gets
   whose ID belongs to no partition.
5. `steady`: 20 cycles of 200,000 claims, a delete of the oldest 200,000 and a `VACUUM`, with 400,000
   rows kept, on the layouts without partitions. All three delete by `id` in one statement here.
   Reported: the size of table and index after each cycle.
6. `results` (added on 2026-12-25 after a review): `plain` with 2,000,000 uuid7 claims and 400,000
   caller keys, each with a row in `result` (`id` primary key, a 32-byte fingerprint, a small `jsonb`,
   an indexed `stored_at`). The keys are appended after the uuid7 claims, not mixed with them in the
   order of time. Half of the caller keys are expired. One statement deletes 10,000 results
   by `stored_at` and, through `RETURNING id`, their claims. Three rounds beside the eight writers.
7. `held` (added with 6): 1,000,000 of 2,000,000 uuid7 claims deleted without other load, with and
   without a `REPEATABLE READ` transaction that stays open, by a batch that starts at the lowest ID
   each time and by one that goes on after the last ID it deleted. Three rounds.

## Observations

**O1 - The claim rules of spike 0003 (design 4.6, 8.3) hold on every layout.** A claim takes no SIRead lock, a second claim of
the same ID waits and gets `23505` after the commit, and so does a reused ID.

**O2 - WAL bytes per claim** (without full-page images / with):

| Layout | uuid7 | caller key (`key:` and a uuid4, 40 characters) |
|---|---|---|
| `plain` | 240 / 244 | 285 / 287 |
| `btree` | 314 / 319 | 369 / 406 |
| `brin` | 248 / 252 | 301 / 304 |
| `parts` | 239 / 281 | 287 / 284 |
| `parts-nodefault` | 239 / 239 | not possible (O5) |

A result row costs 372 bytes with a fingerprint of 32 bytes and 1,374 with one of 1 kB, both
without full-page images. The caller
keys went into a table that held none, so their full-page images are understated.

**O3 - Deleting 2,000,000 of 4,000,000 rows beside 400 claims a second** (rounds 1 / 2 / 3):

| Layout | Cleanup, s | `VACUUM`, s | WAL, MB (cleanup + vacuum) | claims' p99 before, ms | max before, ms | p99 during, ms | max during, ms |
|---|---|---|---|---|---|---|---|
| `plain` | 3.66 / 1.88 / 2.49 | 0.24 / 0.15 / 0.43 | 361 + 14 | 116 / 111 / 13 | 190 / 147 / 32 | 33 / 7 / 37 | 59 / 8 / 81 |
| `btree` | 3.51 / 2.08 / 1.62 | 1.54 / 0.31 / 0.36 | 312-330 + 107-126 | 86 / 27 / 7 | 134 / 43 / 13 | 19 / 39 / 8 | 26 / 53 / 10 |
| `brin` | 1.88 / 1.60 / 1.19 | 0.36 / 0.70 / 0.31 | 271 + 120 | 175 / 7 / 9 | 235 / 18 / 31 | 8 / 12 / 7 | 9 / 14 / 8 |
| `parts` | 0.11 / 0.07 / 0.06 | - | 0.1 | 213 / 2,300 / 148 | 263 / 2,397 / 186 | 220 / 8 / 6 | 220 / 8 / 6 |
| `parts-nodefault` | 0.04 / 0.06 / 0.22 | - | 0.2 | 7 / 22 / 166 | 18 / 47 / 280 | 6 / 11 / 182 | 6 / 11 / 182 |

No claim failed. Claims were slower during a delete than the slowest one before it in two of nine
rounds (81 against 32 ms, 53 against 43); the reproduction separates this from noise. The slowest delete removed about 550,000 rows a second, more than a thousand
times the rate at which the claims arrived. A partition's cleanup is so short that its phase
holds only 17 to 88 claims.

**O4 - The same cleanup while another run is open for 5 s** (a first run of one round, then three):

| Layout | Cleanup, s | claims' p50, ms | max, ms |
|---|---|---|---|
| `plain` | 0.17 / 0.42 / 0.24 / 0.30 | 3 / 45 / 5 / 6 | 7 / 116 / 11 / 13 |
| `btree` | 0.21 / 0.24 / 0.26 / 0.30 | 4 / 4 / 4 / 5 | 30 / 19 / 11 / 18 |
| `brin` | 0.42 / 0.15 / 0.28 / 0.19 | 596 / 4 / 7 / 7 | 921 / 9 / 64 / 20 |
| `parts` | 5.03 / 5.02 / 5.07 / 5.01 | **2,757 / 2,730 / 3,640 / 4,363** | **5,080 / 5,006 / 5,016 / 5,007** |
| `parts-nodefault` | 5.44 / 5.02 / 5.02 / 5.03 | 6 / 4 / 6 / 7 | 928 / 31 / 84 / 36 |

`DROP TABLE` of a partition needs an `ACCESS EXCLUSIVE` lock on the parent. It waits for every
transaction that has claimed an ID, and every new claim queues behind it: every command stops for
as long as the longest open run. This is true of `DROP TABLE`, a plain `DETACH` and, as the
reproduction found, `CREATE TABLE ... PARTITION OF` for the next day; not of `TRUNCATE`. `DETACH PARTITION ... CONCURRENTLY` waits too, without
holding the others back. The two slow values of the first run (`brin`, `parts-nodefault`) did not
come back in three more rounds.

**O5 - `DETACH PARTITION ... CONCURRENTLY` allows no default partition** (`55000 cannot detach
partitions concurrently when a default partition exists`). Without one, a caller key, the ID of a
job made last week and an ID of next week all fail with `23514 no partition of relation "claim"
found for row`. These follow from the ranges that this spike created: with a range for the caller
keys' prefix and open ends on both sides, only an ID inside a detached day fails (reproduction).

**O6 - No layout grows without a bound.** From the fourth of 20 cycles on, the table stays between 27
and 41 MB (`plain`) or 30 and 46 MB (`btree`, `brin`) and the index at 47 or 52 MB.

**O7 - Expired results with their claims** (rounds 1 / 2 / 3): 200,000 caller keys in 1.96 / 1.00 /
0.77 s, 370 bytes of WAL for each key, `VACUUM` of both tables 0.62 / 0.34 / 0.26 s with 28 MB. Claims
before and during, p50: 3.6 / 3.9 / 3.5 and 72 / 4.9 / 3.9 ms; longest: 20 / 178 / 36 and 641 / 23 /
8 ms. The first round's delete met a stall that went on through its `VACUUM` and did not come back.

**O8 - An old snapshot makes the simple batch slower and slower.** Seconds for 1,000,000 rows, and the
median of the first and the last ten batches:

| Batch | no old snapshot | old snapshot open |
|---|---|---|
| from the lowest ID each time | 1.49 / 1.43 / 1.46 s; 9 to 17 ms | 4.66 / 2.51 / 2.42 s; 8 to 40 ms |
| after the last deleted ID | 0.73 / 0.67 / 0.73 s; 7 to 6 ms | 1.48 / 0.86 / 1.09 s; 10 to 10 ms |

The rows that earlier batches deleted stay in the index until a `VACUUM` may remove them, and a batch
that starts at the lowest ID reads them all again: its cost grows with the square of the number of
batches. (First round of the old snapshot: 17 to 86 ms.)

## Verdict
**Do not partition.** The conditions for partitions are not met: a batched `DELETE` finished in 1.2
to 3.7 s for two million rows, it makes the slowest claim of a moment about a millisecond slower,
and sizes stay level. That is the reason. Partitions would work, with care: the plain ways to drop
and to create one stop every command for as long as the longest run is open (O4), and those that do
not (`CREATE TABLE` and then `ATTACH PARTITION` for a new one; `TRUNCATE`, `lock_timeout` with retries
or `DETACH ... CONCURRENTLY` with ranges for every kind of ID for an old one) leave empty partitions, can starve or refuse late IDs. All need a job that runs every day, for
a gain that no command notices. The price of the plain table is WAL: deleting a claim costs 180 bytes
on top of the 240 of making it (O2, O3), which is about 6 GB a day at 400 claims a second, for the
replicas and the archive.

**What it changes**: ADR-0009 Decision 4 (no partitions). The design's section 4.6 says what a run ID
is, not how it is stored; the keys below are proposals for #63, which decides them.

For the tables of ADR-0009 (#63, #22):
- `run_claim` is one column, `id text COLLATE "C" PRIMARY KEY`. Expired automatic IDs are a range
  of it: they are made when they are claimed. **A job's ID is not**: it is as old as the job, and
  the claim of a job that waited longer than the retention would be deleted at once, after which
  the job could run twice (shown in the reproduction). So a job's ID has a prefix of its own too,
  and goes when its job goes (#32). A column for the age costs 8 (`brin`) to 74 (`btree`) bytes of WAL per claim and
  makes the cleanup no better in a way a command would notice.
- A caller's key has no time in it. Its age comes from its row in `run_result`, and it needs a
  prefix that sorts after every uuid7 (`k` after `f`, `COLLATE "C"`). Its claim and its result are
  deleted in one transaction, or a repeat would find one without the other.
- The fingerprint is stored as a hash: its size is paid with every caller key (O2).
- The cleanup deletes in batches of 10,000, each its own transaction, by `ctid = ANY (ARRAY(SELECT
  ctid ... LIMIT n))`. The common `id IN (SELECT id ... LIMIT n)` reads the whole table for every
  batch and was 10 to 20 times slower (reproduction). A batch goes on after the last ID that the one
  before it deleted (O8).

Not measured: a cleanup after months without one (the 4,000,000 rows of O3 are three hours of claims
at 400 a second), replicas, a table much larger than memory, and a machine without other load. The job tables are #32's and the outbox log #73's.

## Reproduction
By the `pg-researcher` sub-agent on 2026-12-24 and 25, from this text alone, with scripts of its own
in a database of its own; PostgreSQL 18.6 (durable profile), psycopg 3.3.9, Python 3.14.7; load average
20 to 51. The text above was corrected afterwards where it says so.
- **O1, O5** confirmed on every layout, including the wait and both error codes. If the first claim
  rolls back, the second succeeds.
- **O2** confirmed for uuid7: 240 (`plain`) and 314 (`btree`) bytes. Caller keys were not comparable:
  the text did not give their length then (38 characters gave 258 to 261 and 335 to 338).
- **O3** confirmed on `plain`, 1,000,000 of 2,000,000 rows beside 400 claims a second: 270,000 to
  2,600,000 rows a second with a `ctid` array or a bounded range, but 50,000 to 100,000 with `id IN
  (SELECT ... LIMIT)`. In 42 pairs of a short delete and an equally long window without one, the
  longest claim was 4.2 ms and 3.3 ms (medians), the p50 2.5 ms in both. One of 14 full runs had a
  claim of 1.9 s that did not come back.
- **O4** confirmed in 4 of 4 rounds with a run open for 3 s; `pg_locks` shows the claims queued behind
  the waiting `ACCESS EXCLUSIVE` lock on the parent. Longest claim, ms:

  | Maintenance | Rounds |
  |---|---|
  | `DROP TABLE` / plain `DETACH` / `CREATE TABLE ... PARTITION OF` | 2,996 to 3,544 |
  | `DETACH ... CONCURRENTLY`, no default partition | 111 / 22 / 36 / 467 |
  | batched `DELETE`, no partitions | 14 / 67 / 49 / 122 |
  | `TRUNCATE` of the old partition, with a default one | 9 / 49 / 75 / 56 |
  | `DROP TABLE` with a `lock_timeout` of 50 ms and retries | 103 / 104 / 75 / 106 |

  With overlapping runs of 1 s the last one never succeeded in 12 s.
- **The age of a job's ID**: a claim of an ID made 31 days ago, a delete of everything older than 30
  days, and a second claim of the same ID was accepted.
- **O7, O8** were first measured by the independent reviewer of this spike on 2026-12-25, with other
  sizes and scripts, before the parts 6 and 7 above were written: 100,000 expired caller keys among
  800,000 uuid7 claims went at 93,000 a second with 268 bytes of WAL each (a table without the index on
  the age); 1,000,000 of 2,000,000 claims took 1.32 s, and 3.01 s beside an old snapshot, the batches
  growing from 16 to 39 ms. The reviewer also reproduced O1, O4, O5, the uuid7 row of O2 and O3 on
  `plain`, and found that `CREATE TABLE` followed by `ATTACH PARTITION` holds no claim back.
- Not reproduced: O6, the `brin` layout, and the size of result rows.
