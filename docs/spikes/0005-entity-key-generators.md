# Spike 0005: Entity key generators (uuid4 vs uuid7) before ADR-0007

- Design section: 9.5 "Entity key generators ([ADR-0007](../adr/0007-ever-increasing-entity-keys.md),
  before it is decided; #65): uuid4 vs uuid7 insert rate and WAL bytes per insert with the
  primary-key index at about 1x and 10x `shared_buffers`; the false-conflict window of an
  ever-increasing key (spike 0003 C3 with the row read aged by N inserts); the 40001 and
  `RetryExhausted` rates of a "create a parent and its children" load with a real foreign key
  (spike 0003 A7 under concurrency), uuid7 vs uuid4", plus the three additions of the
  maintainer's comment on #65.
- Issue: #65
- Date: 2026-11-26
- Code: `spikes/0005-entity-key-generators/` (throwaway; raw output in `results/`, git-ignored)

## Question
ADR-0007 (Proposed) would change the default entity key from a client-side uuid7
(`pk(generated="uuid7")`, design 4.2 "Client-generated IDs are the default") to a random uuid4,
because an ever-increasing key puts reads of recent rows and new inserts on the same B-tree leaf,
and SSI's page-granular predicate locks then fail unrelated commands (spike 0003 A6, A7, C3). The
maintainer decides after the measurements below; this spike states them, it does not decide.

The questions, each with what would confirm or refute the hypothesis, written before running:

1. **Load-then-insert exists (M1).** Hypothesis (#65 comment): two commands that each load a
   different recent parent with its children and then insert a child of that parent conflict
   with uuid7 parent keys and not with uuid4. Confirmed if the engine-shaped interleaving fails
   in 10/10 pinned repetitions with uuid7 recent parents and 0/10 with uuid4 parents (and with
   uuid7 old parents); refuted if uuid7 recent parents commit.
2. **Foreign-key rate in the engine's shape (M2).** Hypothesis (#65 comment): with the writes and
   COMMIT in one batch (design 4.6) the window between the FK check's read and the commit is so
   short that "create a parent and its children" has a 40001 rate near zero with uuid7 parents.
   **Near zero** is fixed here as: at most 0.1 % of attempts and no `RetryExhausted`, or not above
   uuid4's range in the same cell - at every worker count (8, 32, 64). If it holds, ADR-0007's
   sentence that the most common write is affected is withdrawn; if it holds only at some worker
   counts, the sentence is narrowed to the measured conditions. A7's statement-per-round-trip
   shape is measured alongside as the upper bound.
3. **Conflict window (M3).** How fast the false-conflict rate of C3 (read one row by primary key +
   INSERT into the same table) falls as the row read ages by N inserts into that index. ADR-0007's
   alternatives say "a window that closes within a few inserts strengthens keep uuid7". Reported
   as the curve and the N at which uuid7's rate reaches uuid4's line, read against the measured
   number of entries per leaf. Expected from the B-tree's rightmost split (the left page keeps
   90 %, so a new rightmost leaf starts with about 29 of about 291 entries): high while N is below
   about 29 index entries, then falling roughly linearly to uuid4's line at about one leaf
   (about 290 entries). A curve that is already at uuid4's line after a few inserts refutes the
   expectation and favours "keep uuid7".
4. **Load-then-insert rate (M4)**, if M1 reproduces: 40001 per attempt and `RetryExhausted` of
   the pattern under concurrency.
5. **Fixed request rates (M5).** M2's engine shape, M3's workload and M4's mix in an open loop at
   about 10, 100 and 1,000 commands per second.
6. **Insert cost (M6).** uuid4 vs uuid7 inserts per second and WAL bytes per insert (full-page
   images reported separately) with the primary-key index at about 1x and 10x `shared_buffers`;
   page splits and index size as secondary numbers.

**The maintainer's decision rule** (comment on #65): "if uuid7 shows practically no
`RetryExhausted` at about 100 commands per second and the load-then-insert pattern is quiet, keep
uuid7 and document the cost; if failures are visible at that load, accept the uuid4 default. The
insert and WAL cost of uuid4 is weighed after that."

**What "at about 100 commands per second" can mean on this machine.** A conflict needs
transactions that overlap; at a fixed request rate the number open at once is the rate times
the time from a transaction's snapshot to its commit. Client and server share one machine, so
that time is a few milliseconds (spike 0003 C3: 4.5-10.5 ms per attempt at 32 workers): at 100
cmd/s about 0.2-0.5 transactions are open at once, and a quiet result would follow from the
localhost round trip, not from the key. A deployment adds a network round trip and the use
case's own time between round trip 1 and round trip 2. M5 therefore runs 100 cmd/s also with a
**gap d of 5 ms and 20 ms** held between the two round trips (the transaction stays open), and
records for every run the **mean number of transactions in flight** (the summed time from BEGIN
to the end of every attempt, divided by the window). The rule is read at each d, and the d = 0
result alone is not evidence for a deployment.

Thresholds for reading M5 at 100 cmd/s (per workload, per d), fixed before running:
- **practically no `RetryExhausted`**: no event in the pooled 100 cmd/s runs (3 runs x about
  12,000 commands; zero events bound the rate below about 0.01 % at 95 %); **visible**: one event
  or more. (At 10 cmd/s, zero events in 3 x 1,800 commands only bound it below about 0.06 %.)
- **quiet load-then-insert**: the add-child command's 40001 per attempt at most 1 % and no
  `RetryExhausted`; a rate above 1 %, or any `RetryExhausted`, is "not quiet"; a rate between
  0.1 % and 1 % is reported as such.
- A cell whose open loop saturated (see M5) is reported separately and not read against the rule.
The time-bucketed key is reported next to both, as ADR-0007's middle-ground alternative.

## Setup
- Host: Apple M5 Pro (15 cores), 24 GiB; Docker 29.8.0 (VM with 15 CPUs, 15.6 GiB). Client and
  server run on the same machine: only ratios and trends are conclusions, not absolute rates.
- Python 3.14.7 (`uuid.uuid4()`, `uuid.uuid7()` from the standard library), psycopg 3.3.9 (binary,
  libpq 18.0.6); pyright 1.1.414, mypy 2.4.1 (not used: no typing question).
- PostgreSQL: `PostgreSQL 18.6 (Debian 18.6-1.pgdg13+2) on aarch64-unknown-linux-gnu, compiled by
  gcc (Debian 14.2.0-19) 14.2.0, 64-bit`, image `postgres:18`, both profiles of
  `docker-compose.yml`, unchanged: fast (26432: `fsync = off`, `full_page_writes = off`, tmpfs) and
  durable (26433: `fsync = on`, `full_page_writes = on`, a Docker volume). Both: `shared_buffers =
  256MB`, `max_connections = 300`, `checkpoint_timeout = 5min`, `checkpoint_completion_target =
  0.9`, `max_wal_size = 1GB`, `wal_compression = off`, `data_checksums = on`,
  `max_pred_locks_per_transaction = 64`, `max_pred_locks_per_page = 2`,
  `max_pred_locks_per_relation = -2`, `synchronous_commit = on`, `autovacuum = on`.
- The containers are shared with the main checkout and were already running (started with spike
  0003's bridge override, Setup of `docs/spikes/0003-ssi-internal-tables.md`: this machine cannot
  create the compose network). They are not restarted or reconfigured by this spike. Everything it
  creates lives in database `platina` under the prefix `k5_` (tables, indexes) and is dropped by
  the scripts (`load.py cleanup`); spike 0003's tables are not touched. Two contrib extensions,
  absent before (only `plpgsql` was installed), are created for the measurement and dropped at
  the end: `pageinspect` (entries per leaf, M1/M3) and `pg_walinspect` (full-page-image bytes, M6).
- Docker VM disk: 502 GB free inside the VM, 100 GiB free on the host volume that holds the VM
  image (2026-11-26 11:46). M6 checks the host's free space before each load and stops below
  30 GiB.

## Method

Everything runs from the worktree root after `uv sync --group spike`. Connections as in spike
0003: `autocommit=True`, explicit `BEGIN ISOLATION LEVEL ...`, `prepare_threshold=None`,
`application_name = 'k5'`. Spike 0003's harness is copied, not imported (`harness.py`,
`common.py`: retry policy, pipeline round trips, error recording, quiet-host gate), and changed
only where stated.

The method was reviewed by pg-researcher before anything ran (its probes ran on the fast
database only and are not used as evidence). Its findings changed: the M5 gap d and the
in-flight count (the decision rule otherwise reads a localhost artefact); the M5 cool-down,
drain and saturation criterion; the thresholds (no gap between "none" and "visible"); N counted
in index entries as well as commits and the first-attempt curve in M3; HOT statistics per run;
the M1 `update-child` and parent-only controls and the per-repetition lock record; M6's phase
length (whole checkpoint cycles), its fixed-rate pass, WAL without full-page images, checkpoint
counts by kind, and the reload/growth cap; `pg_stat_slru` and autovacuum in the records; the
target age of add-child.

### Key generators (`keys.py`)
- `uuid7`: `uuid.uuid7()` of the client (one process per worker; keys of different processes in
  the same millisecond interleave randomly, as with several application processes).
- `uuid4`: `uuid.uuid4()`.
- `tbucket` (M2-M5; M6 only if uuid4's insert cost is large, see M6): a UUIDv8 (RFC 9562 custom
  layout, the same as Python's `uuid.uuid8(a, b, c)` with `a = minute << 16 | random16`): bits 0-31
  = `floor(unix_time_ms / 60000)` (the minute, big-endian), bits 32-47 random, bits 48-51 version
  `8`, bits 52-63 random, bits 64-65 variant `10`, bits 66-127 random (90 random bits). Within a
  minute keys are random across that minute's key range; each new minute's range starts empty to
  the right of all older keys, so its conflict rate depends on how many leaves the current minute
  spans (at 10 cmd/s a minute holds about 600 rows - 2-3 leaves - and behaves almost like uuid7).
  **Preloaded `tbucket` rows** get past minutes, 1,000 groups per minute (group i of the preload -
  a parent with its children, or one order - gets minute `m0 - ceil(n / 1000) + floor(i / 1000)`,
  `m0` = the minute of the preload, so the last group is in the minute before the current one).
  Because the rate depends on how full the current minute is, every `tbucket` run measures **whole
  minutes**: the measured window starts on a minute boundary and lasts 60 s (open loop: 60, 120 or
  180 s); the warm-up runs in the tail of the previous minute.
- Keys are generated per attempt (a retry inserts new keys, as a rerun use case would).
- Preloaded keys of uuid7 tables are generated by the client before the run, so later keys sort
  after them. M6 preloads server-side (`uuidv7()`, `gen_random_uuid()`), see M6.

### Recording, retries, quiet host (as spike 0003, Method "Recording errors" and C)
- Every error: `statement | SQLSTATE | message | detail` (digits replaced by `N`); the statement is
  the one that raised it (in a pipeline: the first without a result).
- Retry policy of design 8.3: at most 4 attempts, the same run ID, full-jitter backoff
  `uniform(0, min(200 ms, 10 ms * 2^(attempt-1)))`; 40001 and 40P01 are retried; a command whose
  4th attempt fails is `RetryExhausted`. New: failures are also counted by attempt number, so the
  first-attempt failure rate (failed first attempts / commands) is available.
- Engine shape (design 4.6), two round trips per attempt through psycopg pipeline mode, exactly
  one Sync each: round trip 1 = `BEGIN ISOLATION LEVEL SERIALIZABLE; SET LOCAL statement_timeout =
  '2s'; INSERT INTO k5_run_claim(id) VALUES ($run_id)` + the command's loads; [gap d, M5 only];
  round trip 2 = the command's writes in FK order + `INSERT INTO k5_outbox(payload)` + `SELECT
  pg_current_xact_id()` + `COMMIT` + `SELECT pg_current_wal_insert_lsn()`. `k5_run_claim(id uuid
  pk)` and `k5_outbox(id bigint identity pk, xid xid8 default pg_current_xact_id(), payload jsonb)`
  with an index on `xid`, as in spike 0003.
- Reported per cell: 40001 per attempt, the first-attempt failure rate and the `RetryExhausted`
  share of commands as **median (min-max) over the runs**, attempts per commit, commits per
  second, where the 40001s were raised (statement, reason code), latency p50/p99 (first attempt
  to successful COMMIT), the mean number of transactions in flight, HOT statistics
  (`n_tup_upd` / `n_tup_hot_upd`), the delta of `pg_stat_slru` row `serializable` (SSI memory
  pressure), and the host load.
- **Quiet-host gate, second version of spike 0003** (unchanged: external CPU = `ps` %CPU of every
  host process outside the harness's process tree, without the Docker VM and backend, plus `docker
  stats` CPU of every container not named `platina-*`; a run counts only if external CPU is at
  most 500 % right before it starts and the mean of the samples taken while it runs is at most
  500 %; failed runs go to `results/*_discarded.jsonl` and are rerun, at most 5 tries; if the host
  is not quiet within `SPIKE_QUIET_MAX_WAIT_S`, the run stops). Other Claude sessions and the main
  checkout's test runs count as external load. New: each sample also records the number of other
  active client backends and of autovacuum workers on the server (all databases; the containers
  are shared and `pg_stat_wal` is cluster-wide); recorded, not gated.
- Long runs use `--resume` (skip a run already in the results file), as spike 0003's overnight
  run. Raw records: `results/m<k>.jsonl`; tables: `uv run python
  spikes/0005-entity-key-generators/summarize.py m<k>`.

### Schema of the foreign-key measurements (M1, M2, M4, M5)
```sql
CREATE TABLE k5_parent (id uuid PRIMARY KEY, version int NOT NULL DEFAULT 1, note text);
CREATE TABLE k5_child  (id uuid PRIMARY KEY,
                        parent_id uuid NOT NULL REFERENCES k5_parent (id), qty int NOT NULL);
CREATE INDEX k5_child_parent ON k5_child (parent_id);
```
Default fill factor (100). Preload: 100,000 parents, each followed by its 3 children (keys of
parent and children from the same generator, generated in that order; `tbucket` children get
their parent's minute), by COPY with the indexes in place; then `VACUUM ANALYZE`, and on the
durable profile `CHECKPOINT`. 100,000 parents (about 400 primary-key leaves, as A6/A7/C3) keep the
results comparable with spike 0003; uuid4's (and `tbucket`'s) rate falls with the number of
leaves, so a larger table only lowers uuid4.

**FK plan condition** (A7's results hold only while the parent is read by an index scan): after
every preload the script records `EXPLAIN (GENERIC_PLAN) SELECT 1 FROM ONLY k5_parent x WHERE id =
$1 FOR KEY SHARE OF x` (the RI query; RI keeps an SPI plan that the plan cache may switch to the
generic one after 5 executions) and the SIRead locks of one probe transaction that inserts a child
of the newest preloaded parent (then rolls back); a run whose plan is not an index scan on
`k5_parent_pkey` is reported as such and not used.

Commands:
- **create** (M2, M4, M5): no load; writes `INSERT parent`, then `INSERT child` x 3 (one statement
  each). The FK check of each child reads the parent's primary-key leaf (A7).
- **add-child** (M1, M4, M5, the #65 comment's "load a recent aggregate with its children, then
  insert a child"): loads `SELECT * FROM k5_parent WHERE id = $p` and `SELECT * FROM k5_child WHERE
  parent_id = $p ORDER BY id` (one round trip, load stage 1); writes `INSERT child (new key, $p)`
  and, as design 4.2 does for an `owned=True` child, the root's version bump `UPDATE k5_parent SET
  version = version + 1 WHERE id = $p AND version = $v` (variant `bump`; variant `nobump` omits it -
  a non-owned child). With uuid7 parents the children of recent parents sit on the rightmost leaf
  of `k5_child_parent`, which the load reads. A non-HOT bump inserts into the parent's
  primary-key leaf (a second channel); HOT statistics are recorded per run.

### M1. Load-then-insert, fixed interleavings (`interleave.py`, fast profile)
`uv run python spikes/0005-entity-key-generators/interleave.py --port 26432`
- Keys uuid7, then uuid4 (parents and children). Before each repetition two "recent" parents
  P1, P2, each with 3 children, are committed (one transaction each, just before), so they are
  the newest parents; targets `recent` = P1 for S1, P2 for S2 (different parents), or `old` = two
  random preloaded parents (uuid7 only, the control).
- Two sessions, each one command in the engine's two round trips (claim and outbox included):
  - writes `insert+bump` and `insert` (the add-child command, `bump` / `nobump`), and
    `update-child` (control: `UPDATE k5_child SET qty = qty + 1 WHERE id = <its first loaded
    child>` + the bump - "load the aggregate, change one of its children"; three children of a
    recent parent on one heap page exceed `max_pred_locks_per_page = 2` and become a heap page lock,
    a conflict path that does not depend on the key);
  - loads `full` (parent + children); and for uuid7 `recent` + `insert`, `parent-only` (only the
    parent is loaded - shows which index carries the conflict);
  - `phased` (the engine's overlap): S1 round trip 1, S2 round trip 1, S1 round trip 2 (writes ...
    COMMIT), S2 round trip 2; `serial` (control): S1's two round trips, then S2's.
- 10 pinned repetitions per cell; a repetition fails if any statement or COMMIT fails. Errors
  verbatim. In every `phased` repetition the `k5_child_parent` and `k5_parent_pkey` pages and the
  `k5_child` heap pages locked by each session after both loads are recorded (a rightmost-leaf
  split between P1's and P2's children could legitimately make one repetition commit); in the
  first, all SIReadLock rows after both loads and after S1's batch, `EXPLAIN` of both loads, the
  rightmost leaves (`pageinspect`); per cell, the HOT statistics of `k5_parent`.
- Expected (hypothesis): uuid7 recent `phased` with `insert` / `insert+bump` 10/10; uuid7 old and
  uuid4 0/10 for those writes; `serial` 0/10 everywhere; `update-child` fails with either key.

### M2. Foreign-key load (`load.py fk`, durable profile)
`uv run python spikes/0005-entity-key-generators/load.py fk --port 26433`
- Every worker runs **create** back to back (closed loop, no think time), in two shapes:
  `engine` (the two round trips above; round trip 1 has no load) and `perstmt` (A7's shape: every
  statement of the same attempt, BEGIN to COMMIT, in its own round trip).
- Generators uuid7, uuid4, `tbucket`; workers 8, 32, 64; 2 s warm-up + 15 s measured (`tbucket`:
  warm-up up to the minute boundary, then 60 s); 5 runs, run r executes every cell before run r+1;
  schema recreated and preloaded before every run.

### M3. Conflict window (`load.py window`, durable profile)
`uv run python spikes/0005-entity-key-generators/load.py window --port 26433`
- Spike 0003 C3's workload: table `k5_orders` (spike 0003's `orders`: `id uuid pk, user_id
  bigint, store_id int, status text, total numeric, version int`, index `(user_id, id)`, fill
  factor 70 as C), 100,000 preloaded rows; each attempt: round trip 1 = BEGIN, SET LOCAL, claim,
  `SELECT * FROM k5_orders WHERE id = $read`; round trip 2 = `INSERT INTO k5_orders` (new key),
  outbox, xact id, COMMIT, LSN. 32 workers, 2 s warm-up + 15 s (`tbucket`: 60 s on the minute), 5
  runs.
- **N is counted in global inserts**, not per worker: every worker publishes the key it inserted,
  after its COMMIT round trip returned, into a ring shared by all workers (a lock-protected
  `multiprocessing` array plus a counter; the ring starts with the preloaded keys in their insert
  order). A command reads the key published N publications before the newest one at the moment
  the command starts (`N = 0`: the newest committed row of the table, whichever worker inserted
  it); its retries read the same row. So N counts committed rows inserted after the row read, up
  to the difference between commit order and publication order.
- **N in index entries.** An attempt that fails after its INSERT (at the outbox, the xact-id
  query or COMMIT) leaves its index entry in the leaf (an INSERT that fails at its own conflict
  check leaves none), so where uuid7 fails often the leaf holds more entries than commits. Each run
  reports entries per commit = (commits + 40001s raised after the INSERT) / commits, and the curve
  is also given against N x entries per commit.
- **Primary curve: the first-attempt failure rate per N** (a retry rereads the same row after up to
  200 ms of backoff, when it has aged by hundreds of inserts, so the per-attempt rate mixes N);
  40001 per attempt and `RetryExhausted` are reported next to it.
- Variants: uuid7 with N = 0, 16, 32, 64, 128, 192, 256, 384, 512, 1024, 4096, and `own` (C3
  exactly: the row this worker inserted in its previous committed command, a calibration against
  C3's 69 %); uuid4 with N = 0, 256, 4096 and `own` (the reference line); `tbucket` with N = 0,
  64, 256, 1024, 4096.
- **Entries per leaf**, measured after every run with `pageinspect`
  (`bt_multi_page_stats('k5_orders_pkey', 1, -1)`, leaves only): number of leaves, `live_items` per
  leaf (median, min, max) and `live_items` of the rightmost leaf (`btpo_next = 0`); `live_items`
  includes the high key of non-rightmost leaves and aborted entries not yet marked dead. Reported
  next to the curve.

### M4. Load-then-insert rate (`load.py lti`, durable profile)
`uv run python spikes/0005-entity-key-generators/load.py lti --port 26433` (run only if M1
reproduces the uuid7 conflict; otherwise skipped and reported).
- Every worker alternates create and add-child (closed loop). Add-child targets the **newest
  committed parent not yet targeted by another add-child** (a shared ring of parents in commit
  order with a "taken" flag, seeded with the preloaded parents), so two add-child commands never
  share a parent (no true conflict on the version bump) and every target is recent; the target's
  age (publications since it was published) is recorded.
- Generators uuid7, uuid4, `tbucket`; workers 8, 32, 64 with `bump`, and 32 with `nobump`; timing
  and runs as M2. Rates reported separately for add-child and create.

### M5. Fixed request rates, open loop (`load.py open`, durable profile)
`uv run python spikes/0005-entity-key-generators/load.py open --port 26433`
- Arrivals are a Poisson process at rate λ = 10, 100 or 1,000 commands per second, computed in
  advance from a seed per run index (the same arrivals for every generator and workload of a run
  index; independent of completions). A pool of 64 worker processes takes arrivals in order from
  a shared counter, waits until the arrival's scheduled time and runs the command (retries
  included); when all 64 are busy, a command starts late. Warm-up 5 s, then the measured window -
  180 s at 10 cmd/s, 120 s at 100 cmd/s, 60 s at 1,000 cmd/s (about 1,800 / 12,000 / 60,000
  commands per run) - then a **cool-down of 10 s** in which arrivals continue but are not counted
  (so the window's last commands, and their retries, still meet the same load); every command that
  arrived in the window is waited for, retries included. `tbucket` windows start on a minute
  boundary. 3 runs per cell.
- Recorded per command: lateness (start minus scheduled time) and latency (end minus scheduled
  time); per run: the achieved rate (window commands / max(window, time until the last of them
  finished)), the maximum number in flight, late starts (> 10 ms), the mean number of
  transactions in flight. **Saturated** (reported separately, not read against the rule): late
  starts above 1 % of the window's commands, or 64 in flight at some point.
- Workloads: `fk` = create, engine shape (M2); `window` = M3's workload with N = 0 (the newest
  committed row at the command's start); `lti` = arrivals alternate create and add-child (`bump`)
  as M4, rates reported per command type.
- Generators uuid7, uuid4, `tbucket`, gap d = 0, at 10 / 100 / 1,000 cmd/s; and at 100 cmd/s also
  d = 5 ms and d = 20 ms (a `time.sleep` between round trip 1 and round trip 2, the transaction
  open), uuid7 and uuid4.

### M6. Insert cost (`insert_cost.py`, durable profile)
`uv run python spikes/0005-entity-key-generators/insert_cost.py --port 26433`
- Table `k5_ins` with the shape of `k5_orders` and only its primary key; default fill factor;
  `autovacuum_enabled = false` on this table only, so autovacuum does not add its own WAL and I/O
  in the middle of a phase (an insert-only table would be vacuumed after 20 % growth). Inserts run
  at READ COMMITTED (the default; isolation does not change an INSERT's cost here).
- **Size**: "about 1x" = 8,000,000 preloaded rows, "about 10x" = 80,000,000 rows (a uuid7 index is
  about 2.5 GB there, a uuid4 index larger). The actual index size at the start and end of every
  phase is reported. **10x is not a disk-miss case**: the index (about 2.6 GB or more at 10x) fits
  in the Docker VM's page cache (15.6 GiB), so this measures buffer replacement between
  PostgreSQL's 256 MB and the OS cache plus WAL, not disk reads. The compose settings are not
  changed.
- **Steady-state index**: the preload inserts with the primary key in place (server-side `INSERT
  ... SELECT` in transactions of 1,000,000 rows, keys from `uuidv7()` - monotonic within the
  backend, like one client process - or `gen_random_uuid()`), not COPY then CREATE INDEX: a freshly
  built index has full leaves (fill factor 90), and random inserts into it split almost every page
  first; a uuid4 index grown by random inserts from empty is in steady state. Then `VACUUM ANALYZE
  k5_ins` and `CHECKPOINT`. The preload's maximum uuid7 key is checked to sort below the first
  client key.
- **Phases**, each starting with `CHECKPOINT`, keys from the client:
  - `r1000`: a fixed rate of 1,000 single-row inserts per second (8 workers, Poisson arrivals of
    125/s each, one INSERT per transaction), 600 s - both generators at the same rate, so WAL and
    full-page images per insert are comparable;
  - `k1`: 8 workers, one row per transaction, closed loop, 600 s - inserts per second with the
    engine's commit pattern, where the commit's fsync may hide the insert cost;
  - `k100`: 4 workers, 100 rows per transaction (one multi-row INSERT), closed loop, 600 s or until
    the table has grown by half (1x) / by 10 % (10x), whichever comes first - the insert cost with
    the fsync amortised.
  A manual CHECKPOINT resets the checkpoint timer, so 600 s are two whole cycles of
  `checkpoint_timeout` and include the timed checkpoint at 300 s; requested checkpoints
  (`max_wal_size`) come on top and are counted.
- **Loads and order**: 1x - per generator and run, one load for `r1000` then `k1` (the table grows
  by `r1000`'s 600,000 rows and then by `k1`'s inserts; start and end size reported) and a fresh
  load for `k100`; 2 runs per generator, uuid7 and uuid4 alternating. 10x - one load per generator
  for all three phases in the order `r1000`, `k1`, `k100` (growth reported), uuid7 first; one run
  each (a single run, and uuid7 always first: stated with the results). All 1x before 10x.
- **Recorded**: inserts per second (whole phase, and per 30 s window: median and range); from
  `pg_stat_wal` deltas (read after the workers disconnected plus 1 s): WAL bytes, records and
  full-page images (FPI) per insert; `pg_stat_wal` and `pg_control_checkpoint()` sampled every 2 s,
  so WAL and inserts are also reported over **whole checkpoint cycles** (from the first to the last
  checkpoint start inside the phase); from `pg_stat_checkpointer` deltas: `num_timed`,
  `num_requested`, `num_done` (timed checkpoints that were skipped count in `num_timed` but not
  `num_done`); page splits = the index's new pages (`pg_relation_size` delta / 8192; exact for an
  insert-only table, which reuses no pages; includes internal-page splits); index and heap size;
  `pg_statio_user_indexes` / `_tables` blocks read (from outside `shared_buffers`) and hit; commit
  latency p50/p99. **FPI bytes and WAL without FPI**: `pg_get_wal_stats(start, end, per_record =>
  true)` of `pg_walinspect` right after the phase, over the part of the phase's WAL still on disk
  (oldest segment from `pg_ls_waldir()`; WAL is not retained for the measurement - a replication
  slot would force new segments to be zero-filled during the phase, a cost of its own); its
  coverage (share of the phase's WAL bytes) is reported with it, and the FPI share of that part is
  applied to the phase's WAL bytes to give WAL per insert without FPI. Split records
  (`Btree/SPLIT_L`, `SPLIT_R`) from the same call check the page-growth count.
- Quiet-host gate per phase; a discarded 1x phase is rerun after a reload, a discarded 10x phase on
  the same (grown) table, reported as such.
- `tbucket` is added to M6 only if uuid4's cost is large: inserts per second below 80 % of uuid7's
  (`k1` or `k100`), or WAL bytes per insert above 1.5x uuid7's (`r1000`), at either size.

### Changes to the method after the first runs (dated record)
The questions and criteria fixed above are unchanged. These changes were made after some results
were seen.
- **2026-11-26 12:10, M1 `recent-samepage` added.** The first M1 run (kept as
  `results/m1_run1.txt`) gave `update-child` 0/10 with both keys; its lock records showed that the
  two recent parents' children were on different heap pages (S1 page 2503, S2 page 2500): each
  recent parent was created on its own connection, and the free-space map handed each backend its
  own page. The heap-page channel needs both sessions' children on one page. Target
  `recent-samepage` creates both recent parents on one connection, one after the other (the
  backend keeps its target block), for all three writes and both keys; `recent` (separate
  connections) is kept. M1 was rerun in full; the cells common to both runs gave the same counts.
- **2026-11-26 12:20, precise sleep for arrivals and the gap (before any durable run).** A smoke
  test of M5 (fast profile, output discarded) showed start lateness up to 10 ms at 100 cmd/s; a
  probe showed `time.sleep` overshooting by p50 4-6 ms, p99 10 ms on this host (macOS timer
  coalescing; raising the thread's QoS did not help), which would make the Poisson arrivals bursty
  and turn d = 5 ms into 5-15 ms. Arrival waits, the gap d and M6's fixed rate now use a kqueue
  timer with `NOTE_CRITICAL` (p50 0.03 ms, p99 0.5 ms with 64 processes). The retry backoff keeps
  `time.sleep`, as in spike 0003 (so C3's calibration is comparable): its delays are effectively
  the design 8.3 jitter plus 0-10 ms.
- **2026-11-26 16:45, M4/M5 add-child with no parent left (before any M4 result).** M4's first cell
  crashed (`no untaken key in the ring`): add-child takes the newest parent no add-child has taken
  yet, and a create that ends in RetryExhausted publishes none, so after the parent ring (8,192
  keys, seeded from the preload) wrapped, the first such create left an add-child without a
  parent. The 3 s smoke cell had no RetryExhausted. Such an add-child slot now runs a create
  instead, counted as `no_parent_ran_create` and reported with M4 and M5; the add-child counts are
  the add-childs that ran. A one-cell test (uuid7, 64 workers, output kept under
  `results/smoke/m4_ringfix*.jsonl`, not used) had 278 such slots against 8,106 add-childs. M2
  and M3 do not use this path and are unaffected. The M2-M5 chain also now restarts a mode that
  gave up on a cell after five discarded runs (`run_all.sh`; the gate is unchanged): M2 stopped
  once that way, at 14:10.
- **2026-11-30 11:05, M6 worker wait (before any M6 result).** The first M6 start (2026-11-26
  23:26) stopped in its first phase: the harness copied from spike 0003 waits at most 600 s for
  each worker's result, which M6's 600 s phases reach, and the main process then hung at exit on
  the workers blocked on the queue (found on 2026-11-30, nothing recorded). The wait is now the
  warm-up plus the duration plus 300 s, and the workers are terminated on a timeout. M2-M5 ran
  60-195 s windows and are unaffected. M6 was restarted from the start. The same start also
  replaced `max(id)` (no `max(uuid)` in PostgreSQL 18) in the preload check, found by the smoke
  test (output under `results/smoke/m6_smoke.jsonl`, not used).
- **2026-11-30 14:45, `tbucket` added to M6 (the criterion above, before any `tbucket` M6 run).**
  Both 1x runs of uuid4 met it: `r1000` WAL per insert 5.0x uuid7's (1,058-1,060 vs 213 B), `k1`
  inserts per second 55-63 % of uuid7's. `tbucket` runs after the uuid7/uuid4 runs, with the same
  loads and phases (1x: 2 runs; 10x: 1 run, last). Its preload is server-side like the others:
  the key is built in SQL with `keys.py`'s layout (checked: version 8, RFC variant, all distinct),
  and rows get past minutes at `r1000`'s rate, 60,000 per minute in chronological order, the
  last ones in the minute before the preload started (8,000,000 rows = 134 minutes, 80,000,000 =
  1,334). The preload's maximum key is checked to sort below the first client key, as uuid7's.
  The closed-loop phases insert faster than 60,000 per minute, so their current minute's key
  range holds more rows than a preloaded minute; reported with the results.
- **2026-11-30 17:20, M6 10x rerun for both keys under recorded host memory (before any uuid4 10x
  result).** The uuid4 10x preload ran out of host memory: the host (24 GiB) had 21.7 of 22.5 GB
  swap in use and the Docker VM process only 1.3 GB resident, so the VM's page cache was in host
  swap and the preload read from it (38 of 80 million rows after 50 min, against 4.4 min for
  uuid7's whole 80 million at 14:55; PostgreSQL waited on `DataFileRead`). The Method's "10x is not
  a disk-miss case" did not hold, and the host memory during uuid7's 10x phases (14:54-15:33) is
  unknown. Earlier the same afternoon Claude Code had also stopped the M6 process under memory
  pressure (15:56, during the uuid4 10x preload; nothing recorded). The M6 run was stopped, the
  maintainer freed host memory, and every preload and phase now records host swap in use,
  swap-ins and swap-outs over the phase (`vm_stat`), the free share and the Docker VM's resident
  size (`host_mem`). uuid7's three 10x records were moved to `results/m6_superseded.jsonl` (not
  used) and both keys' 10x is rerun, uuid7 first, then `tbucket`. 1x (2026-11-30 11:03-14:53) is
  kept: its index (250-480 MB) is within `shared_buffers` plus a small page cache, and its two
  runs per key agree (`r1000` WAL per insert within 1 %, `k1` inserts per second within 14 %); its host memory was not recorded, which is
  stated with the results.

- **2026-12-24, M6 10x and `tbucket` dropped.** The rerun planned above was not run: it needs about 10 GiB
  of host memory that the machine did not have free. M6 is reported at 1x for uuid7 and uuid4 only.

## Observations

Database profile: per measurement (M1: fast; M2-M6: durable). Raw output under
`spikes/0005-entity-key-generators/results/` (git-ignored).

### M1. Load-then-insert, fixed interleavings (fast)
`uv run python spikes/0005-entity-key-generators/interleave.py --port 26432` (2026-11-26 12:12,
second run; the first run, `results/m1_run1.txt`, had no `recent-samepage` cells and gave the same
counts in every common cell). RI plan check after both preloads: `LockRows -> Index Scan using
k5_parent_pkey`, and the probe child INSERT took `page k5_parent_pkey` (387, the rightmost leaf,
for uuid7) + a parent heap tuple. Load plans: uuid7 children `Sort -> Index Scan using
k5_child_parent`; uuid4 children `Sort -> Bitmap Heap Scan -> Bitmap Index Scan on
k5_child_parent` (both lock the index leaf they read).

Failed repetitions out of 10 (a failure = any statement or COMMIT error):

| Key | Target | Writes | Load | `phased` | `serial` |
|---|---|---|---|---|---|
| uuid7 | recent | insert + bump | parent + children | **10/10** | 0/10 |
| uuid7 | recent | insert | parent + children | **10/10** | 0/10 |
| uuid7 | recent | update-child + bump | parent + children | 0/10 | 0/10 |
| uuid7 | recent | insert | parent only | 0/10 | 0/10 |
| uuid7 | old | insert + bump / insert / update-child | parent + children | 0/10 each | 0/10 each |
| uuid7 | recent-samepage | insert + bump / insert | parent + children | **10/10** each | 0/10 each |
| uuid7 | recent-samepage | update-child + bump | parent + children | **9/10** | 0/10 |
| uuid4 | recent | insert + bump / insert / update-child | parent + children | 0/10 each | 0/10 each |
| uuid4 | recent-samepage | insert + bump / insert | parent + children | 0/10 each | 0/10 each |
| uuid4 | recent-samepage | update-child + bump | parent + children | **10/10** | 0/10 |

- **Every insert failure is the same**: S2's `INSERT INTO k5_child` (round trip 2, after S1 had
  committed) - `40001 could not serialize access due to read/write dependencies among
  transactions | Reason code: Canceled on identification as a pivot, during write.` S1 always
  committed.
- **Locks after both loads** (uuid7, recent, first repetition): each session holds `page
  k5_child_parent page=720` (the **same** leaf, the rightmost), `page k5_parent_pkey page=387`
  (the rightmost), a parent heap tuple, and `page k5_child` (its children's heap page, a page lock:
  three tuple locks on one page exceed `max_pred_locks_per_page = 2`). After S1's batch committed,
  S1's locks stay (page 720 included), and S2's child INSERT into leaf 720 is then cancelled. In
  all 10 `phased` repetitions of every failing uuid7 insert cell both sessions held the same
  `k5_child_parent` leaf. uuid7 `old`: different leaves (e.g. 290 / 587). uuid4: different
  `k5_child_parent` and `k5_parent_pkey` leaves in every repetition.
- **The children index carries it**: loading only the parent (both sessions on `k5_parent_pkey`
  page 387, the rightmost, and inserting a child whose FK check reads the same leaf) commits
  10/10 - nothing inserts into the parent's primary-key leaf in this command. The version bump
  was HOT in every repetition but one (cell totals: 9 of 10 bumps HOT in `recent` insert + bump,
  where S2 failed before its bump; all HOT for `recent-samepage`; on old parents 0-3 of 20
  were HOT - old heap pages are full), so it did not add a second channel here.
- **`update-child` - a key-independent channel**: with each recent parent created on its own
  connection the two aggregates' children were on different heap pages (S1 2503, S2 2500 in every
  repetition, both keys) and both keys committed 10/10; with both created on one connection their children
  shared one heap page, each session's load turned its three tuple locks into a page lock on that
  page, and S2's `UPDATE k5_child` failed with the same pivot-during-write 40001 - uuid4 10/10,
  uuid7 9/10 (in the passing repetition S1's children were split over two heap pages, so S1 held
  tuple locks only). Inserting a child does not meet this lock (a heap insert checks
  relation-level predicate locks only), which is why `insert` on `recent-samepage` uuid4 commits.

**M1 against the hypothesis:** confirmed - uuid7 recent parents 10/10, uuid4 and uuid7 old 0/10,
`serial` 0/10, through the rightmost leaf of the children's foreign-key index. Not removed by
uuid4: a command that loads a recent aggregate and **updates** one of its children conflicts
when two recent aggregates' children share a heap page, with either key.

### M2. Foreign-key load, closed loop (durable, 5 runs of 15 s per cell)
40001 per attempt and `RetryExhausted` per command, median (range); every run read the parent by an
index scan.

| Shape | Workers | uuid7 40001 % | uuid7 exhausted % | uuid4 40001 % | tbucket 40001 % |
|---|---|---|---|---|---|
| engine | 8 | 15.0 (13.3-17.7) | 0.20 (0.14-0.31) | 0.00 | 0.06 (0.05-0.10) |
| engine | 32 | 52.6 (50.9-57.6) | 8.8 (7.9-11.6) | 0.01 (0.01-0.02) | 0.38 (0.37-0.69) |
| engine | 64 | 75.7 (73.7-81.1) | 32.7 (29.6-43.4) | 0.08 (0.06-0.11) | 0.98 (0.78-1.13) |
| perstmt | 8 | 2.8 (2.1-3.2) | 0.00 (1 command) | 0.00 | 0.01 (0.00-0.02) |
| perstmt | 32 | 30.1 (25.3-31.6) | 0.89 (0.43-1.18) | 0.00 (0.00-0.01) | 0.13 (0.13-0.23) |
| perstmt | 64 | 40.7 (35.9-41.8) | 2.9 (1.8-3.5) | 0.00 (0.00-0.01) | 0.29 (0.25-0.46) |

- No uuid4 command ended in `RetryExhausted` in any cell; tbucket had 0 / 145 / 588 at 8 / 32 / 64
  workers (engine; at most 0.035 % of commands).
- 91-93 % of uuid7's failures in the engine shape came at `COMMIT` (`Canceled on commit attempt with
  conflict in from prepared pivot`).
- The engine shape failed **more** often than the statement-per-round-trip shape, which the method
  had expected to be the upper bound: it also starts more commands per second (uuid4: 4,433 against
  1,871 commits/s at 8 workers).
- Commits per second, engine, uuid7 against uuid4: 2,963 / 4,433 at 8 workers, 2,049 / 6,934 at 32,
  1,129 / 7,113 at 64.

### M3. Conflict window (durable, 32 workers, 5 runs of 15 s per cell)

| N (commits since the row read) | uuid7 first attempt failed % | uuid7 40001 % | uuid7 entries per commit | uuid7 exhausted % | uuid4 40001 % | tbucket 40001 % |
|---|---|---|---|---|---|---|
| own | 64.4 (53.2-71.0) | 69.5 (61.9-74.8) | 1.62 | 24.5 | 0.09 (0.08-0.12) | - |
| 0 | 64.7 (53.5-74.9) | 70.2 (62.8-78.2) | 1.62 | 25.6 | 0.03 (0.03-0.04) | 0.78 (0.67-1.24) |
| 16 | 65.2 (54.5-67.7) | 69.4 (62.0-70.7) | 1.61 | 24.2 | - | - |
| 32 | 61.9 (53.3-63.8) | 66.9 (61.1-69.1) | 1.53 | 21.1 | - | - |
| 64 | 53.0 (46.1-55.7) | 61.7 (55.6-64.1) | 1.41 | 17.0 | - | 0.77 (0.66-0.88) |
| 128 | 34.0 (32.5-36.8) | 45.7 (43.9-49.8) | 1.20 | 7.3 | - | - |
| 192 | 20.6 (20.3-21.1) | 30.3 (29.5-31.5) | 1.10 | 1.3 | - | - |
| 256 | 7.6 (7.4-7.7) | 7.6 (7.4-7.8) | 1.01 | 0.00 (2 commands) | 0.04 (0.03-0.05) | 0.82 (0.59-0.92) |
| 384, 512, 1,024 | 0.00 | 0.00 | 1.00 | 0 | - | 0.57 (0.46-0.73) at 1,024 |
| 4,096 | 0.00 | 0.00 | 1.00 | 0 | 0.04 (0.03-0.04) | 0.37 (0.28-0.45) |

The first-attempt rate is the primary curve of the Method; 40001 is per attempt, retries included.
On both, half of the failures are gone between N = 128 and 192. Against index entries instead of
commits (N x entries per commit) the curve is steeper: 128 commits are 154 entries, 192 are 211 and
256 are 259, one full leaf.

A full uuid7 leaf held 262 entries (median). A failed attempt also leaves its index entry, so one
commit made 1.6 entries at N = 0 and 1.0 from N = 256 on. From N = 384 on uuid7 was below uuid4: an
old uuid7 row shares no leaf with new inserts at all.

### M4. Load-then-insert, closed loop (durable, 5 runs of 15 s per cell, half create, half add-child)
With the version bump; add-child and create, 40001 per attempt / `RetryExhausted` per command:

| Workers | Command | uuid7 | uuid4 | tbucket |
|---|---|---|---|---|
| 8 | add_child | 34.8 % / 2.9 % | 0.11 % / 0 | 0.78 % / 0.006 % |
| 8 | create | 7.7 % / 0.04 % | 0.00 % / 0 | 0.17 % / 0.000 % (2) |
| 32 | add_child | 66.2 % / 19.1 % | 0.42 % / 0 | 2.0 % / 0.02 % |
| 32 | create | 55.6 % / 10.2 % | 0.03 % / 0 | 1.4 % / 0.03 % |
| 64 | add_child | 71.0 % / 22.3 % | 0.77 % / 0 | 2.7 % / 0.04 % |
| 64 | create | 81.2 % / 43.5 % | 0.12 % / 0 | 2.5 % / 0.11 % |

Without the bump (32 workers) the numbers are close: uuid7 add_child 63.5 % / 15.8 %, uuid4 0.41 % /
0, tbucket 1.5 % / 0.01 %. The bump was HOT in 91-100 % of cases. At 64 workers uuid7's median target
was still the newest parent, but the 90th percentile was 5,862 commits old (failed creates publish
no parent), so its rate there is, if anything, an understatement. An add-child slot that found no published
parent ran a create instead (`no_parent_ran_create`): 335-1,210 per run at 64 workers and 143-292 at
32 with uuid7.

### M5. Fixed request rates, open loop (durable, 3 runs per cell)
**At 100 commands per second**, pooled; `d` is the gap between the two round trips. 40001 per attempt
is the median of the runs:

| Workload | d | uuid7 40001 % | uuid7 `RetryExhausted` | uuid4 40001 % | uuid4 `RetryExhausted` | In flight uuid7 / uuid4 |
|---|---|---|---|---|---|---|
| fk create | 0 | 0.11 | 0 of 36,097 | 0 | 0 of 36,097 | 0.24 / 0.24 |
| fk create | 5 ms | 0.07 | 0 of 36,097 | 0 | 0 of 36,097 | 0.76 / 0.88 |
| fk create | 20 ms | 0.09 | 0 of 36,097 | 0 | 0 of 36,097 | 2.28 / 2.31 |
| lti add_child | 0 | 0.80 | 0 of 18,049 | 0 | 0 of 18,049 | 0.24 / 0.25 |
| lti add_child | 5 ms | **19.1** | **128 of 18,049 (0.7 %)** | 0.02 | 0 of 18,049 | 0.85 / 0.78 |
| lti add_child | 20 ms | **90.3** | **11,973 of 18,049 (66 %)** | 0.15 | 0 of 18,049 | 4.98 / 2.30 |
| window | 0 | 7.6 | **3 of 24,040** in the 2 runs that did not saturate | 0 | 0 of 36,097 | 0.24 / 0.23 |
| window | 5 ms | **53.5** | **2,962 of 36,097 (8.2 %)** | 0 | 0 of 36,097 | 1.39 / 0.76 |
| window | 20 ms | **87.4** | **20,995 of 36,097 (58 %)** | 0 | 0 of 36,097 | 7.26 / 2.28 |

- One uuid7 `window` run at d = 0 **saturated** (all 64 workers busy, 2.9 % late starts) and had 343
  exhausted commands of 12,057; by the method it is reported here and not read against the rule.
  Leaving it out favours uuid7: with it the cell is 346 of 36,097 (1.0 %). No other run at 100 cmd/s
  saturated. The Question speaks of a saturated cell; at 100 cmd/s the rule is applied per run.
- **Both failing workloads are the worst case for a recent row.** Every add-child targets the newest
  published parent (median age 0 commits, 90th percentile 2-4) and every `window` command reads the
  single newest committed row. M3 has no failure from N = 384 on, which at 100 inserts per second is a
  row about 4 seconds old, and a conflict needs two such commands in flight at once. The share of a real
  application's commands that touch rows this new was not measured.
- `create` in the lti mix at 100 cmd/s: uuid7 0.27 / 1.6 / 1.8 % at d = 0 / 5 / 20 ms, uuid4 0, none
  exhausted with either.
- tbucket was run at d = 0 only: fk 0.008 %, lti add_child 0.12 %, window 0.45 %, none exhausted.
- **At 10 commands per second** nothing was exhausted: uuid7 0 (fk), 0.11 % (add_child), 1.9 %
  (window); uuid4 0 everywhere; tbucket 0, 0, 1.1 %. The tbucket windows start on a minute boundary,
  when its key range is newest. One tbucket fk run was over the late-start limit (1.06 %).
- **At 1,000 commands per second** most cells had saturated runs (a burst reaches 64 in flight), so
  they are not read against the rule: uuid7 exhausted 1.0 % (fk), 8.7 % (add_child) and 23.4 %
  (window) of commands, uuid4 none in 540,105 commands, tbucket 69 in all. The first run, on the
  busiest host, dominates the uuid7 figures: 1,705 / 166 / 2 commands in runs 1 / 2 / 3 (fk), 7,116 /
  53 / 72 (add_child), 38,415 / 2,003 / 1,750 (window).
- **Nothing was measured between d = 0 and 5 ms.** A deployment with a 1-2 ms round trip lies in that
  gap.

### M6. Insert cost, index at about 1x `shared_buffers` (durable, 2 runs per key)

| Phase | | uuid7 | uuid4 | uuid4 / uuid7 |
|---|---|---|---|---|
| `r1000` (1,000 inserts/s) | WAL bytes per insert | 213 | 1,059 | 5.0x |
| | of which full-page images | 0 | 842 | |
| `k1` (1 row per transaction, 8 workers) | inserts/s | 8,570 (8,018-9,121) | 5,165 (5,046-5,284) | 0.60x |
| | WAL bytes per insert | 212 | 494 (480-508) | 2.3x |
| `k100` (100 rows per transaction, 4 workers) | inserts/s | 156,213 (150,974-161,452) | 72,658 (71,383-73,933) | 0.47x |
| | WAL bytes per insert | 185 | 400 | 2.2x |

- Without full-page images WAL per insert is about the same with both keys in `r1000` and `k1` (207-218
  against 212 bytes): uuid4's extra WAL is the first touch of a page after each checkpoint. Its size
  per insert therefore falls as the insert rate rises, and grows with the index; at the rule's 100
  inserts per second the ratio should be above 5x (inferred, not measured). In `k100` the split is not
  reliable: `pg_walinspect` covered 30 % of uuid4's phase (98 % of uuid7's; 42-52 % in `r1000`, 53-64 %
  in `k1`), and gives 153 against 185 bytes.
- Page splits per 1,000 inserts, uuid7 against uuid4: 3.85 / 4.1-4.4 (`r1000`), 3.85 / 5.7-6.1 (`k1`),
  5.05 / 5.5-5.7 (`k100`). The index of 8 million rows is 241 MiB with uuid7 and 303-306 with uuid4.
- The `k100` phases insert 4 million rows, so they are short: 25-27 s with uuid7 and 54-56 s with uuid4,
  with one and two requested checkpoints.
- **By the criterion of the Method uuid4's cost is large** (WAL per insert above 1.5x, or inserts per
  second below 80 %): both 1x runs meet both parts.
- At 1,000 inserts per second both keys held the rate; commit p50 0.76 against 0.72 ms.
- **Not measured: the 10x size, for any key, and tbucket.** The uuid4 10x preload was stopped for
  lack of host memory (dated record, 2026-11-30 17:20) and there is no rerun. uuid7's 10x records were
  taken under unknown host memory and are not used. The host memory of the 1x runs was not recorded.

### Host load
Other processes' CPU during a run (100 % is one of 15 cores; a run above 500 % is discarded):

| | mean per run | median of the runs | discarded runs |
|---|---|---|---|
| M2 | 39-500 % | 165 % | 16 |
| M3 | 68-499 % | 260 % | 19 |
| M4 | 81-481 % | 340 % | 14 |
| M5 | 46-489 % | 109 % | 2 |
| M6 | 179-475 % | 388 % | 16 |

M5's medians by run are 294, 109 and 67 %: the saturated 100 cmd/s run and the worst 1,000 cmd/s runs
are all in run 1. The three runs agree on every reading at d = 5 and 20 ms. M6's uuid4 `k100` was
discarded eight times before a quiet run, more than the five tries the Method allows: the script stopped
and was resumed.

## Verdict

| Question | Verdict | Deciding observations |
|---|---|---|
| 1. Load-then-insert exists | **Confirmed** | M1: uuid7 recent parents 10/10, uuid4 and uuid7 old 0/10, through the rightmost leaf of the children's foreign-key index |
| 2. "Create a parent and its children" is near zero with uuid7 in the engine's shape | **Refuted** | M2: 15 / 53 / 76 % of attempts at 8 / 32 / 64 workers with exhausted commands in every engine cell, uuid4 at most 0.08 % and none. **Narrowed by M5**: at a fixed 100 cmd/s the same command failed in about 0.1 % of attempts and never exhausted, at any d |
| 3. Conflict window | **As expected, about one leaf** | M3: no fall within 16 commits and a small one at 32, half gone between 128 and 192, 7.6 % at 256, none from 384; a leaf holds 262 entries. It does not close "within a few inserts" |
| 4. Load-then-insert rate | **High with uuid7** | M4: 35-71 % of add-child attempts, 3-22 % exhausted; uuid4 0.1-0.8 %, none exhausted |
| 5. The rule at 100 cmd/s | **Failures are visible with uuid7** | M5: at d = 5 ms, 0.7 % of add-child and 8 % of read-then-insert commands exhausted; at d = 20 ms, 66 % and 58 %. At d = 0 add-child was between the thresholds (0.8 %, none exhausted) and `window` had 3 exhausted. uuid4: none in any cell |
| 6. Insert cost of uuid4 | **Large at 1x by the Method's criterion; 10x open** | M6, 1x only: 5x the WAL at 1,000 inserts/s, 60 % of the inserts per second one row at a time, 47 % in batches of 100. **10x is not measured** |

**Read against the maintainer's rule** ("practically no `RetryExhausted` at about 100 commands per
second and the load-then-insert pattern is quiet: keep uuid7; failures visible at that load: accept
the uuid4 default; the insert and WAL cost is weighed after that"): failures are visible, so the rule
points to **the uuid4 default**. Three things to weigh:
- The result depends on d. With no time between the round trips, which is a client on the database's
  own machine, uuid7 lost 3 of 24,040 read-then-insert commands at 100 cmd/s and none of the others
  (without the saturated run). 5 ms, which stands for a network round trip plus the use case's own time,
  is enough to lose commands; nothing between was measured.
- The failing workloads always touch the newest row (M5). How common that is in real use cases was not
  measured; commands that touch rows older than about one leaf do not fail.
- uuid4's insert cost is **large** by the criterion fixed before the runs, at the 1x size, and unknown
  at 10x. ADR-0007 names a large cost and a window that closes within a few inserts as the two reasons
  to keep uuid7: the first holds, the second does not. The rate cost shows at insert rates far above 100
  per second, the WAL volume at every rate.

**The time-bucketed key** removes most of the failures (at most 0.11 % exhausted in any closed-loop
cell, none at 100 cmd/s with d = 0) but not all, was not measured with d > 0, and its insert cost was
not measured. It is a custom format; nothing here favours it over uuid4 on failures.

**Not fixed by any key:** two commands that load different recent aggregates and *update* a child
conflict when the children share a heap page (M1 `update-child`), and indexes on other
ever-increasing columns keep the pattern (spike 0003, D).

## Reproduction
Everything from the worktree root after `uv sync --group spike` and `make db-up db-up-durable`:
```
uv run python spikes/0005-entity-key-generators/interleave.py --port 26432      # M1
sh spikes/0005-entity-key-generators/run_all.sh                                 # M2-M5, resumable, hours
uv run python spikes/0005-entity-key-generators/insert_cost.py --port 26433     # M6; 10x needs about 10 GiB of free host memory
uv run python spikes/0005-entity-key-generators/summarize.py m2                 # m2 ... m6
uv run python spikes/0005-entity-key-generators/load.py cleanup --port 26433
```

**Reproduced by a pg-researcher sub-agent on 2026-12-24**, without the recorded results, in a database
of its own: M1 with its own probe, M2 at 8 workers and M5 at 100 cmd/s with this harness (other
arrival seeds; 60 s windows). The load cells share this spike's harness, so they check the numbers, not
the harness. **The split between the keys held in every cell**; the machine was busy
and 10 of 12 load runs missed the quiet-host gate, so the rates are not comparable with the ones above.

| Cell | uuid7 40001 % (2 runs) | uuid7 exhausted | uuid4 40001 % | uuid4 exhausted |
|---|---|---|---|---|
| M1 phased, recent, three write shapes | 10/10 each | - | 0/10 each | - |
| M2 fk engine, 8 workers | 16.9 (quiet), 33.3 | 68 of 34,129; 133 of 7,302 | 0, 0 | 0 of 65,670 |
| M5 lti add_child, d = 5 ms | 15.5, 39.0 | 5 of 2,956; 151 of 3,031 | 0, 0.03 | 0 of 5,987 |
| M5 window, d = 0 | 10.4, 21.2 | 5 of 5,912; 115 of 6,062 | 0, 0 | 0 of 11,974 |

Its probe failed the same way with the child `INSERT` alone, so the claim, the outbox and the version
bump are not needed for the conflict. Every error was 40001; no run saturated. In the lti mix one uuid7
run also had 9 exhausted creates, where the original had none. Not reproduced: M2 at 32 and 64 workers,
M3, M4, M6, and in M5 fk at any d, lti at d = 0, `window` at d = 5 ms, d = 20 ms, and 10 and
1,000 cmd/s. Issue #65 asks for all three measurements to be reproduced; the conflict window (M3) and
the insert cost (M6) are not.
