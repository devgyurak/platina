# Spike 0017: What the job table costs

- Design section: 9.5 ("Write amplification and cleanup cost of the run ID and job tables"; this is
  the job half), 8.4 (outbox log and jobs)
- Issue: #32
- Date: 2026-12-25
- Code: `spikes/0017-job-table/` (throwaway; raw output in `results/`, git-ignored)

## Question
#32 keeps the jobs of `then` and of all `@process` handlers in one table, updates a job when it is
taken and when it is done, and allows one job at a time per handler and aggregate (ADR-0021).

1. What does a job cost in WAL, beside its event?
2. Does taking jobs stay fast with a large backlog, with many done rows, behind dead jobs, and while an
   old transaction keeps the dead row versions of the table alive?
3. Does the cleanup keep up, and does the table stop growing?

**One plain table is enough** if a take of 10 jobs has a median of at most 10 ms with a million jobs
waiting; at most 50 ms after a minute of 400 jobs a second beside an open old transaction; and if the
cleanup removes jobs at least ten times as fast as they arrive and the sizes level off. These limits
are the implementer's, not the maintainer's, and they were written down with the results, not before.
No limit was set for jobs that wait for an earlier one of their key (O3).

The statements were changed twice while this was measured. The numbers below are those of the last form;
what the earlier ones did, and who found it, is in O3 and under Reproduction.

## Setup
- Apple M5 Pro (15 cores); Docker VM, client and server on the same machine.
- PostgreSQL 18.6, the durable profile of `docker-compose.yml`; Python 3.14, psycopg 3.3 of `uv.lock`.
- The machine was not quiet (load average about 16, this repository's tests beside most parts). WAL
  bytes, sizes and buffers do not depend on that; times do, and single ones are noise.
- `wal` switches `full_page_writes` off for the **whole server** (`ALTER SYSTEM`) and resets it at the end.

## Method
`uv run python spikes/0017-job-table/bench.py [part ...]`, in a database of its own (`spike0017`). It
runs the statements of `platina.sql.dialects.postgresql.jobs`, in the batches the engine sends. The
event payload is about 200 bytes of JSON. Every job has a key of its own unless a part says otherwise. A
"look" is one round trip of a worker: put aside what waits, then take.

1. `wal`: WAL bytes per job for each step, without full-page images, 5,000 jobs.
2. `take`: 200 takes of 10 jobs, on an empty table, with 1,000,000 done, 1,000,000 waiting, and both.
3. `blocked`: 100 takes with 1,000 free jobs beside those behind dead ones, 50 with nothing free.
4. `keys`: 300 looks at a backlog of few keys, one worker that ends what it gets.
5. `decide`: 20 rounds of 20,000 jobs behind a dead one, four workers, and a `retry` or `skip` while they put
   jobs aside.
6. `snapshot`: one worker, 400 jobs a second; 300 s beside an older open transaction, 60 s without one.
7. `drain`: 1, 4 and 16 workers do 20,000 jobs, three rounds.
8. `cleanup`: `expire_jobs` of about 500,000 jobs beside four workers that do 200 jobs a second.
9. `steady`: 20 cycles of 100,000 jobs made, done and removed after two cycles, with a `VACUUM`.

## Observations

**O1 - WAL bytes per job**, by the number of events a pass hands out:

| Step | 1 event | 100 events |
|---|---|---|
| the event itself, in the run | 480 | 480 |
| handing it out (the job and the checkpoint) | 844 | 659 |
| taking it | 557 | 604 |
| marking it done | 337 | 313 |
| the claim of the job's run ID | 277 | 298 |
| the cleanup | 85 | 85 |

Handed out, taken and done: 1,576 to 1,738 bytes per event and handler, 3.3 to 3.6 times the event. The
claim is what every run costs.

**O2 - A look for 10 jobs**, 200 times, ms:

| Table | Median | p99 |
|---|---|---|
| empty | 1.1 | 2.9 |
| 1,000,000 done | 1.4 | 5.5 |
| 1,000,000 waiting | 4.3 | 8.6 |
| both | 4.2 | 7.4 |

The first 200 due jobs are looked at each time, so a small backlog costs more than in the first form
(0.4 to 2.8 ms), and a large one no more than a small one.

**O3 - Jobs that wait for an earlier one of their key**, behind a dead one or because the key has many.

*First form*: the jobs of each key were joined with each other. With 100,000 jobs behind one dead job a take ran
for more than 100 s.

*Second form*: for each due job a probe for the first open job of its key, until ten could be taken; and 200
jobs behind a dead one put off for an hour. The reproduction found three defects in it:
- PostgreSQL could answer the probe by walking the primary key past every done job. With 100,000 done and
  10,000 waiting jobs of one key, putting off took 1.2 s, and 26 s with ten times both.
- A backlog of few keys made a take read all of it: 5,444 ms with 1,000,000 jobs of 5 keys.
- A `retry` or `skip` that ran beside the statement that puts jobs off missed what that had not
  committed: in 9 of 20 rounds 200 or 400 jobs stayed put off for an hour, although nothing was in their way.

*Third form*, the one that is built: the probe is written so that only the index on the key can serve it; a
look reads the first 200 due jobs only, and puts those that wait aside when they are 50 or more; the end of a
job brings the next one of its key back. While it was measured a fourth defect showed: with statistics from
a time when the queue was empty, each of the 200 jobs was looked up by reading the front of the queue again
(100 ms for a take of one job, 5,000 waiting; now 4 ms). The jobs that were found are now looked up by primary
key whatever the statistics say, and two tests pin both plans.

Median of a look, ms:

| Dead keys | Jobs behind them | Beside 1,000 free jobs | Nothing free |
|---|---|---|---|
| 1 | 999 | 3.3 | 1.0 |
| 1 | 9,999 | 5.8 | 3.2 |
| 1 | 99,999 | 7.9 | 7.9 |
| 100 | 9,900 | 4.9 | 3.5 |
| 1,000 | 99,000 | 7.3 | 8.2 |
| 10,000 | 10,000 | 4.7 | 3.3 |

In the rows with about 100,000 blocked jobs none of the free ones was reached within the 100 looks: they are
younger, and 200 are put aside with each look. At 8 ms a look 100,000 are aside after some 4 s.

| Done | Waiting | Keys | Median | p99 | Jobs done in 300 looks |
|---|---|---|---|---|---|
| 0 | 10,000 | 1 | 2.1 | 7.7 | 300 |
| 100,000 | 10,000 | 1 | 2.4 | 7.6 | 300 |
| 0 | 100,000 | 1 | 7.8 | 12.4 | 300 |
| 0 | 100,000 | 5 | 8.5 | 11.3 | 1,500 |
| 0 | 100,000 | 50 | 7.1 | 9.8 | 3,000 |
| 0 | 100,000 | 1,000 | 4.3 | 5.6 | 3,000 |
| 1,000,000 | 100,000 | 1 | 8.1 | 15.7 | 300 |
| 0 | 1,000,000 | 5 | 5.5 | 11.5 | 1,500 |

One job per key and look is the most there can be. `decide`: in all 20 rounds the first 300 jobs were done, in
order, within the six seconds of a round.

**O4 - An older open transaction**, one worker, 400 jobs a second. Median of the looks of the last ten seconds of each minute, ms:

| | 1 min | 2 min | 3 min | 4 min | 5 min |
|---|---|---|---|---|---|
| without | 1.4 | | | | |
| with | 8.5 | 22.8 | 40.8 | 55.3 | 36.9 |

With it the time grows with the age of the transaction, not in a line, because no version of a row can be
removed. 50 ms are passed for the first time at the end of the fourth minute. The worker did not keep up: 80,620 of 120,000
jobs were done in the 300 s.

**O5 - Workers.** Jobs a second in three rounds: 364 / 431 / 481 with one worker, 1,359 / 1,798 / 2,082 with
four, 1,197 / 1,299 / 1,070 with 16. More workers than about four do not make an empty job faster on this
machine; handlers that wait for a service are what the slots are for. One worker was faster in the second
form (548 to 744), whose take did not look at 200 jobs for ten.

**O6 - Cleanup.** About 500,000 jobs and their claims in 1.4 to 2.8 s (180,000 to 360,000 a second), 300 MB of
WAL. Beside it, making, taking and finishing a job took 8.3 to 14.4 ms (median) instead of 6.6 to 8.4, p99 14 to
100 instead of 11 to 228. That is eight of nine rounds. In the other one the workers were behind their
schedule by seconds **before** the cleanup began (median 2.3 s), and the cleanup took 4.8 s. It did not come back in six
more rounds in which PostgreSQL logged every statement over 15 ms with its plan: none of a look was
logged. It is not explained.

**O7 - Size.** The table reached 311 MB in the third cycle and never exceeded it in 20; the indexes stayed at
61 MB from the fourth on, the claims between 43 and 54 MB.

## Verdict
**Holds** for the form that is built: one plain table, no partitions. The limits for a backlog, for an old
transaction of one minute, and for the cleanup are met. Consequences:
- A look reads the front of the queue, never the queue. What waits for an earlier job is put aside and
  brought back by the end of that job (ADR-0021).
- Jobs behind 100,000 blocked ones wait until those are aside, a few seconds, once.
- A transaction that stays open for minutes slows every take, as it holds back the readers of the event
  log. Keep transactions short on a server that runs Platina, also those of other programs.

## Reproduction
**Of the second form**, by the `pg-researcher` sub-agent on 2026-12-25, with scripts of its own in a database of
its own; PostgreSQL 18.6 (durable profile), psycopg 3.3.9, Python 3.14.7; load average 7 to 18. It **disagreed in
part**:
- Confirmed: O1 (1,413 to 1,490 bytes per event and handler, the cleanup 108); O2 with 100,000 keys (0.40 ms
  empty, 0.45 with 1,000,000 done, 1.2 waiting, 1.4 both); O4 for a minute (6.8 ms); O5 (895 to 1,204, 2,049 to
  2,111 and 1,158 to 1,255 jobs a second with 1, 4 and 16 workers); O6 (194,000 to 457,000 a second in four rounds; a
  job took 2.6 to 5.1 ms beside it and 2.2 to 3.2 before); O7 (168, 50 and 54 MB, level from the third cycle).
- One job at a time per key, in order: 169,380 takes by 24 to 32 workers with every ending, decisions and
  `VACUUM` took none of 44,460 jobs twice, no two of a key at once and none out of order; the same in seven
  interleavings with a take stopped between its snapshot and its lock.
- Not confirmed: O2 with few keys, and that a decision frees every job. These are the three defects in O3.
- Not confirmed: that an old transaction reaches 50 ms after five minutes in a line. It measured 5.2, 16, 38, 57,
  82, 123 and 144 ms after 1, 2, 3, 4, 5, 7 and 9 minutes, and four workers no longer kept up from 5.5 minutes on.
- Seen once and not explained: 24 takers in a tight loop, without the statement that puts jobs off, kept a
  reader of the log waiting for more than 10 s.
- Not reproduced: the first form, the WAL volume of the cleanup, a lease that ends early.

**Of the third form: pending.** The numbers above are the implementer's alone, so the checkbox in design
section 9.5 stays open.
