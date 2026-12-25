# ADR-0009: The core owns the versioned SQL of the internal tables, in a dedicated schema

- Status: Accepted (maintainer, 2026-11-26)
- Date: 2026-11-26
- Related: design sections 4.6 (internal append-only table rule), 7.7, 8.3, 8.5 ("Schema tooling"),
  9.3, 9.5, 9.6; issue #63 (direction decided 2026-11-26), #72 (run-ID table cleanup cost), #73,
  #32, #25; spike 0004 (`docs/spikes/0004-alembic-round-trip.md`, item 5, probe P3)

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- Every `app.run` INSERTs into `run_claim` as its first table statement (4.6), so the internal tables
  (`run_claim`, `run_result`, the outbox log, the job tables, the consumer and batch checkpoints)
  must exist before the first command, also in a core-only install without `platina[migrate]`.
- Design 8.5 hands DDL to SQLAlchemy Core and Alembic in the optional extra. Spike 0004 item 5:
  for these tables that does not round-trip - partitions created outside migrations are proposed
  for `drop_table`, the downgrade cannot re-create them, and the partition scheme and `xid8`
  columns are not compared. Whether the tables are partitioned was not known then: it waited for the
  cleanup-cost measurements (#72 for the run-ID tables, #73 for the outbox log, #32 for the jobs).
- The maintainer chose option 3b of #63 on 2026-11-26 (direction only; the issue stays open): the
  core owns versioned SQL for these tables, there is no DDL at startup, and `platina[migrate]`
  users call it from their own Alembic history (the model of Oban's `Oban.Migrations.up(version:
  N)` and Procrastinate's SQL migrations shipped in the package).
- Fact checked for this ADR (Alembic 1.20.1, SQLAlchemy 2.1.9, PostgreSQL 18; a throwaway
  database, a schema `platina_internal` holding one table, an empty target `MetaData` for it):
  - With Alembic's defaults (`include_schemas=False`) autogenerate compares only the
    connection's default schema (`connection.dialect.default_schema_name`, PostgreSQL's
    `current_schema()`; `alembic/autogenerate/compare/schema.py`, `_produce_net_changes`). The
    table in `platina_internal` was not proposed for anything: `compare_metadata` returned `[]`.
  - With `include_schemas=True` the same table was proposed as `remove_table`; an `include_name`
    hook returning `False` for `type_ == "schema"` and that schema name made the result `[]`
    again.
  - **Condition:** when the dedicated schema *is* the default schema, it is compared even with
    the defaults, and a schema filter does not help (the default schema reaches the hook as
    `None`). This happened twice: with `search_path=platina_internal,public`, and - without
    touching `search_path` - with a schema named `platina` while connected as the role
    `platina`, because PostgreSQL's default `search_path` is `"$user", public`. Both proposed
    `remove_table` for the internal table. The repository's own docker-compose databases connect
    as the role `platina`, so this is the case the test setup would hit with that schema name.
  - The claim INSERT into a schema that does not exist fails with `42P01`, the same code as a
    missing table (independent review, rerun by the author).

## Decision
1. **The sans-I/O core ships the DDL of the internal tables as versioned SQL** (numbered,
   forward-only steps, each idempotent) plus a one-row version table, all in **one dedicated
   schema** rather than a reserved table-name prefix in the user's schema. The steps are Python
   string constants in `platina.sql.dialects.postgresql` (dialect-specific; reading `.sql` package
   files would be file I/O, which the core may not do), so no SQLAlchemy is needed to read or
   apply them. Every internal-table statement is schema-qualified. The schema name is open, with
   one constraint from the fact above: it must not be a likely role name (so not `platina`).
   - Each step and its version bump run in one transaction under an advisory lock, so two
     deploys applying at once are safe. The version table is updated only there; `app.run` never
     touches it, so it is outside the internal-table rule's SERIALIZABLE transactions.
   - **Forward-only**: the Alembic operation's downgrade does nothing to the internal schema, and
     says so in the generated revision (decided by the maintainer, 2026-11-26). Whether steps are
     expand/contract is open (below).
2. **Nothing runs DDL at `app.seal()` or startup.** It is applied by a command (core-only
   installs; a `platina` CLI command and the same as a function for tests - names open) or, for
   `platina[migrate]` users, by an Alembic operation the user's own revision calls ("internal
   schema to version N"), so there is one migration history. Platina's Alembic integration adds
   an `include_name` filter that excludes the dedicated schema, for projects that turn on
   `include_schemas`, and **refuses to autogenerate with an error when the connection's default
   schema is the internal schema** (the `"$user"` / `search_path` trap above); the error says how
   to fix it (rename the role or the schema, or set `search_path`). `platina check` reports the
   same condition as a second line of defence (decided by the maintainer, 2026-11-26).
3. **No separate startup check.** The first table statement of every run, the claim INSERT,
   already touches an internal table. A `42P01` (undefined table), `42703` (undefined column) or
   `42501` (insufficient privilege, e.g. no `USAGE` on the schema) on **any** internal-table
   statement of an attempt - the engine knows which statements those are, by position in the round trip - is
   mapped to a `DatabaseError` (SQLSTATE kept) whose message says the internal schema is missing,
   old or not granted, and whose `hint` names the command to run or the grant needed. The
   application role needs `USAGE` on the schema, `INSERT` on the tables a run writes and `SELECT`
   on `run_result` for the replay path (Decision 5 says how it gets them). The version comparison
   (shipped version against the version table) is part of `platina check`, which also reports a
   dedicated schema that is the connection's default schema. Whether a database ahead of the
   shipped version is accepted (a rolling deploy) is open (below).
4. **Partitioning and the key shapes are not decided here: they wait for #72** (and #73 / #32
   for their tables). No internal-table DDL is shipped before #72 has measured the cleanup cost,
   because the partition key must be part of every unique key (PostgreSQL 18, "Partitioning";
   spike 0004 H6) and changing it later is a table rewrite.
   **Answered for the run-ID tables (Proposed, 2026-12-25):** no partitions
   ([spike 0013](../spikes/0013-run-id-table-cleanup.md)). The keys are #63's.
   **Answered for the outbox log (Proposed, 2026-12-25):** no partitions either, and
   `PRIMARY KEY (xid, seq)` is its only index
   ([spike 0014](../spikes/0014-outbox-log-cleanup.md)). Partitions would spare the inserts the
   `VACUUM` after a large cleanup and its WAL. But with one partition per day an event without a
   partition fails the user's run, and nobody but the user could create the partitions in time
   (Decision 2). A ring of fixed partitions has no such gap, but its DDL fixes how long events stay,
   and a cleanup that comes too late needs the `DELETE` all the same. To be measured again for a log
   of tens of millions of events a day; the ring is the candidate then.

**Amended with #63 (Proposed, 2026-12-24)** - what was open, after spike 0013:
5. **Names.** The schema is `platina_internal`. The command is `platina internal-schema` with
   `print`, `apply` and `version`; the function is `platina.migrate.apply_internal_schema(dsn)`.
   Without `--dsn` the command reads libpq's environment variables, so that no password has to be
   an argument. `--grant-to ROLE` adds the grants of the role the application connects as:
   `apply` executes them and `print` writes them with the rest. They are `USAGE` on the schema,
   `SELECT`, `INSERT` and `DELETE` on the tables of runs (`DELETE` for the cleanup) and `SELECT`
   on the version. A schema of this name that is already there is used as it is, whoever owns it:
   a role that may create schemas in the database is trusted.
6. **No partitions** (spike 0013). A batched `DELETE` of 2,000,000 expired claims took 2 to 4 s
   beside 400 claims a second, and delayed them by nothing that could be told from noise. `DROP TABLE` of a partition is quicker, but it
   waits for every open run and every new run waits behind it; `DETACH ... CONCURRENTLY` avoids
   that and allows no default partition, and then a run whose ID has no partition fails.
7. **Keys.** `run_claim` is one column, `id text COLLATE "C"`. An automatic run ID is its uuid7,
   whose order is that of time, so a cleanup deletes a range of the key and needs no column or
   index for the age. A caller's key is stored as `key:<key>` and a job's ID as `job:<id>`: both
   sort after every uuid7, and neither can be taken for an ID of another kind. A job's ID
   is a random uuid and says nothing about time, so its claim is removed with the job
   (ADR-0021) and not by age. The age of a caller's claim is that of its row in
   `run_result` (`stored_at`, indexed). `run_result` holds the fingerprint, the result as `jsonb`
   and the `xid` of the commit, which a replayed token needs.
8. **Steps.** Each is one `DO` block that looks at the version and raises it, all in one
   transaction under an advisory lock, so `psql`, another migration tool and `apply` run the same
   text, any number of times. The text is a `READ COMMITTED` transaction of its own (`BEGIN` to
   `COMMIT`); a tool that wraps a migration in its transaction takes the steps without these two
   lines. The version table has one row (`only_row boolean PRIMARY KEY`).
   A released step is never changed. A later step keeps the release before it working, and what no
   supported release uses goes in a step after that; so a database ahead of the library is
   accepted and `apply` leaves it alone.

## Consequences
- A core-only install can create and upgrade what `app.run` needs; `platina[migrate]` users keep
  one Alembic history. Unless the dedicated schema is the connection's default schema,
  autogenerate with Alembic's defaults never proposes dropping an internal table, whatever the
  partitions are, because it does not look at the schema at all; when it is, Platina's
  integration refuses. An Alembic setup that does not use Platina's integration is not
  protected: there only `platina check` reports the condition.
- This is an exception to 8.5 ("DDL generation ... handed to SQLAlchemy Core and Alembic") for
  the internal tables only; entity tables are unchanged.
- The core holds SQL text for one dialect; a MySQL dialect will need its own versions.
- A missing schema is reported on the first run, not at startup - the price of keeping `seal()`
  free of database I/O. `platina check` in CI and deployment closes that gap for version skew.
- #22 (run IDs) does not wait for #72: its integration tests run against test-only DDL in
  `tests/support` (created by the test setup, never shipped). Only the shipped DDL waits for #72
  (Decision 4), and replaces the test-only DDL when it lands (decided by the maintainer,
  2026-11-26).
- `platina pull` and the drift check (8.5) skip the dedicated schema by name; no prefix rule.
- Open, tracked in #63: the schema name, the command names, the version-table shape, everything
  #72 decides (partitioning, keys, retention), and whether steps are expand/contract with a
  database one release ahead accepted - decided with the first DDL step.

## Alternatives considered
- **3a - Alembic only, with an `include_name` filter** (spike 0004 P3): a core-only install has
  no way to create `run_claim`, and `xid8` columns and partitions stay outside what Alembic
  compares.
- **A reserved table-name prefix** (`platina_*`) in the user's schema: autogenerate sees the tables
  unless every project adds a name filter, and `pull` / drift need the same filter; a schema is
  excluded by Alembic's defaults.
- **DDL at startup** (pg-boss, Hangfire): application roles often lack DDL rights, and an implicit
  schema change is implicit I/O the design avoids.
- **3c - never partition / 3d - declare partitions in `MetaData`**: 3c decides #72 before it is
  measured; 3d needs a `PARTITION OF` construct SQLAlchemy does not have, and time partitions
  are created by a job, not a declaration.

## History
- 2026-11-26 - created (Proposed) from the maintainer's #63 direction (3b, dedicated schema
  preferred, no startup check, partitioning waits for #72) and the Alembic default-schema check.
- 2026-11-26 - amended after the architect review: steps are string constants in
  `platina.sql.dialects.postgresql`, schema-qualified; the version table, advisory lock,
  expand/contract steps and a no-op downgrade; `42P01` / `42703` / `42501` on any internal-table
  statement, with the grants the role needs; #22 waits for #72.
- 2026-11-26 - amended after an independent review: the docker-compose role `platina`; `42P01` for
  a missing schema; "#22 waits for #72" is open (question 6); open questions 4-6.
- 2026-11-26 - the maintainer's decisions: Platina's Alembic integration refuses to autogenerate
  when the internal schema is the default schema (`platina check` stays a second line); downgrade
  is forward-only; expand/contract and "one release ahead" move to the items open in #63; #22
  does not wait for #72 (test-only DDL in `tests/support`). The open questions are answered and
  removed.
- 2026-11-26 - accepted by the maintainer, on the condition that the decisions above (Decisions 1-3,
  Consequences) are in the text; #63 stays open for the items listed there.
- 2026-12-25 - spike 0013 (#72) answers Decision 4 for `run_claim` and `run_result`: no partitions. For
  the maintainer to accept.
- 2026-12-24 - amended in place with #63 and spike 0013 (Proposed): Decisions 5-8 settle the names,
  partitioning, the keys, the steps and "one release ahead". The Alembic operation and the refusal
  to autogenerate are #25's, `platina check` is #26's.
- 2026-12-25 - spike 0014 (#73) answers Decision 4 for the outbox log: no partitions, the key
  `(xid, seq)`. For the maintainer to accept.
- 2026-12-25 - amended in place with #32 (Proposed): step 4 is one table for all jobs, and a job's ID is
  random (ADR-0021).
