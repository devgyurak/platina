# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- Design document (`docs/design/design.md`, Korean original `design-KO.md`).
- Phase 0 agentic workflow (Claude Code / Codex / Pi): rules, sub-agents and skills under
  `.agents/`, edit hooks, guards (sans-I/O core and library zones, test style, language),
  pyright + mypy type-test runner, package skeleton with layer contracts, CI.
- Pre-Phase-0 review fixes: type tests pin the expected error code per checker
  (`# expect-error[<pyright rule>, <mypy code>]`) and `tests/typing` left out of pyright's project
  scope; spikes type-check strict; a `spike` dependency group (psycopg, SQLAlchemy, Alembic); a
  durable PostgreSQL profile for measurements; independent reproduction before a spike verdict
  counts; the core's imports are an allowlist and clock/ID calls are caught through aliases;
  translations are pinned in both directions; a pre-push hook refusing `main` / `develop`;
  an exhaustive layer contract with a provisional `app` layer; ADR-0001 and ADR-0002 (Proposed);
  `LICENSE` (Apache-2.0) and the MIT notice of the vendored Pi extension.
- Second review: the edit hook scans every string except file-content keys (patches in argv
  lists, heredocs and other keys are found again); A106 also catches clock and ID functions that
  are referenced without a call (`default_factory=uuid.uuid7`); L204 distinguishes meaning from
  wording edits; pre-commit hooks default to the commit stage; ADR-0001/0002 revised.
- ADR-0001 (assembly package and seal) and ADR-0002 (injected ID source) accepted; design
  sections 4.2, 4.10, 10.3 and 10.9 updated accordingly; the free-threading counter check of
  ADR-0002 is a unit test.
- Spike 0001 (design 9.1, type surface under pyright and mypy): write-up
  `docs/spikes/0001-type-surface.md`, independently reproduced in two rounds; design 9.1 ticked.
  Open decisions from the spike are issues #48-#52; #9 and #12 now describe the decided surface.
- Spike 0002 (design 9.4, ten real use cases on paper, rules taken from rocket-rides-atomic,
  eShop, pretix, saleor, Solidus, django-hordak and TigerBeetle): write-up
  `docs/spikes/0002-use-cases-on-paper.md`, reviewed by the architect sub-agent and reproduced by
  type-reviewer (type checks) and pg-researcher (database observations); design 9.4 table gains a
  result column. Partly holds; open decisions for the maintainer (delete of a root,
  idempotency-key reuse, set loads, `insert_all` in the commit batch: #57-#60, and #61 for a
  lock-wait timeout) and ADR-0005 (accepted: `lock="for_update"` is not an escape hatch from
  serialization failures; design 3.1, 4.3, 4.4, 4.6, 7.3 and 8.3 distinguish the same-row and the
  read/write-dependency `40001`).
- Spike 0004 (design 9.3, entity registry -> `MetaData` -> Alembic round trip, Alembic 1.20.1,
  SQLAlchemy 2.1.9, PostgreSQL 18): write-up `docs/spikes/0004-alembic-round-trip.md`,
  independently reproduced by pg-researcher; design 9.3 ticked and the 8.5 risk paragraph states
  the result. Partly holds: column renames need a rewrite that builds its own downgrade, CHECK and
  partial-index changes are seen only with expression-derived names, the `version` trigger works
  with Alembic's own extension points, and partitions created outside migrations do not round-trip.
  No decision changed; the remaining choices are input for #25 and #63 (the internal tables'
  schema path).
- Core exception hierarchy (#8, ADR-0006): `platina.core.errors`, re-exported from `platina`,
  with `PlatinaError` and every class of design section 10.12 plus `ModuleBoundaryError` under
  `SealError`, and `SourceLocation`. Keyword-only read-only fields (`usecase`, `entity`, `field`,
  `location`, `hint`, `details`); `str(exc)` renders the headline, `Location:`, the details and
  `Fix:`; pickle and copy keep every field; `DatabaseError` requires `sqlstate` and keeps the
  driver exception as `__cause__`. Design 4.13 uses the `Location:` line throughout and splits
  the first example's `·` line in two. The first runtime code of the package.
- Spike 0003 (design 9.2, SSI false conflicts and the internal-table rule, PostgreSQL 18.6): write-up
  `docs/spikes/0003-ssi-internal-tables.md`, independently reproduced in three rounds by
  pg-researcher (existence on the fast profile, rates on the durable profile under a quiet-host
  gate, foreign-key checks on an ever-increasing parent key); design 9.2 ticked, 8.3 states the confirmed rule (no read lock from an INSERT's unique
  check; the small-table lock comes from sequential-scan plans) and 7.3 the measured cost.
  ADR-0007 (Proposed) on ever-increasing entity keys, to be decided after the measurements of
  #65; ADR-0005's "until / after 9.2" wording now states what 9.2 measured and leaves `lock=`,
  the hot-row approach and the candidate comparison to #64.
- Free-threaded CI job (#7): "unit tests, free-threaded (py3.14t)" runs all of `tests/unit` on
  CPython 3.14t on every PR, each test on 8 threads with pytest-run-parallel (new dev dependency,
  named by design section 11.10, pinned below 0.11 because the runner reads its marker).
  `make test-unit-ft` runs it locally in its own `.venv-ft`, and `make check-all` includes it; the
  `main` ruleset requires the job.
  - `tools/freethreaded.py` fails the run when the GIL is on before or after it (also when an
    import re-enables it), when a test runs on one thread without `thread_unsafe(reason=...)`, on
    any recorded warning (the plugin's worker threads swallow warnings raised as errors, so the run
    records them with `-W always`), when ADR-0002's counter test did not pass on every case, or
    when an unsafe `n += 1` control counter drawn after the tests shows no duplicates (no race on
    that machine, so the counter test would prove nothing).
  - It refuses to start on a GIL build, with `PYTHON_GIL` / `-X gil` set, with
    `--skip-thread-unsafe`, or with a `filterwarnings` other than `["error"]`.
  - The counter helper moved from `tests/support/free_threading.py` to `tools/concurrent_draws.py`
    so the runner can use it; helpers a tool also uses live in `tools/` (`testing` rule).
  - Design 11.2 now says every PR instead of nightly; ADR-0002, the workflow document, the
    `testing` rule, the `test-writer` agent and the `core-testing`, `write-tests`,
    `review-change`, `architecture-guard` and `commit` skills follow.
- GitHub organization icon in `docs/assets/` (see its README): a hallmark-style plate with a
  "Pt" ligature, platinum `#E5E4E2` on graphite `#15171B`, as SVG master and 1024 / 500 px PNGs.
- Phase 1 scope decided (#6, maintainer, 2026-11-26): design 9.6 splits Phase 1 at the first
  working `app.run` into 1a (core execution path, #9-#22, release) and 1b (events, queries and
  tooling, #23-#29); `platina pull` and migration fidelity move to Phase 2 (#71, #70); the
  cleanup-cost measurement is split (#72, #73, #32); 53200 gets its own issue (#74). Parts that
  depend on open decision issues follow those issues.
- Spike 0006 (#49, #51; the type spike that design 9.6 puts before Phase 1a's build issues):
  write-up `docs/spikes/0006-parent-fk-and-column-operands.md`, independently reproduced by
  type-reviewer; both decisions hold under pyright and mypy.
  - The key of an owned child is declared with `parent_fk(lambda: Order)` (working name, fixed in
    #9) and set by `Order.items.add(...)`; it is not a constructor parameter, so a new child
    cannot be created with another parent's key. A non-owned child keeps `fk`, a required
    parameter.
    Design 4.2 (with an `Item` declaration), 4.4, 4.7 and 8.2 "Creation syntax", ADR-0003.
  - Comparison operands: a value is exactly `T` (no numeric widening); two columns of the same
    value type, up to nullability, compare through an overload and give `Pred[O | O2]`, which
    `Order.where(...)` still rejects. Design 4.7, 8.2 "Field type surface" and 11.8 (new misuse
    lines and the `assert` form of a rejected comparison); ADR-0004's constraint now forbids only
    a `T | Column[O, T]` union parameter.
  - Left open: reading the key before `add` (#76, new), owned children of a new root and `add` on
    a non-owned relation (#60); for #9 how `owned` and `parent_fk` stay consistent, the final
    name, moving an existing child to another parent (still type-checks), and the comparison gaps
    of design 8.2 (`==` with a wrong value type is `bool`, `== None`, ordering against `None` and
    on an enum column, comparisons on an embedded value column - a row comparison or only through
    `path(...)` -, a column in a set, a numeric cast); two-owner predicates in queries (#52).
    The `type-tests` skill names the spike's stub as the reference for these two shapes.
- Phase 1a decisions recorded (maintainer, 2026-11-26), from the recommendations on the decision
  issues gated by design 9.6:
  - #54: entity equality compares the entity type and the column values only (relations and the
    load state are not); a column without a value yet is equal only when unset on both sides; the
    hash stays type plus primary key. ADR-0003 Decision 4 and design 4.2, 4.6, 8.2, 10.8, 10.12
    are no longer provisional.
  - #48: one marker, `INJECTED`, for every parameter the runner fills (injected types and dependent
    loads); seal checks it both ways, `bind` rejects such a parameter with `UsageError`, a direct
    call must pass every parameter; these parameters come last or are keyword-only (design 4.5,
    4.7, 4.13, 8.2).
  - #58: a caller key reused with different arguments raises `IdempotencyKeyReuse` (directly under
    `PlatinaError`, added with #22); the fingerprint (registry name + canonical serialization of
    the bound arguments) is stored in `run_result` and compared only on the `23505` replay path
    (design 4.5, 4.6, 8.3, 10.5, 10.12).
  - #61: ADR-0008 (accepted) - `timeout=` is one budget for the run, held by the runner; `57014`
    before `COMMIT` and the deadline raise `RunTimeout` (directly under `PlatinaError`, added with
    #17), never retried; no `lock_timeout` option; `TxDefaults(statement_timeout=)` becomes
    `TxDefaults(timeout=)`; the runner reports the deadline, the engine emits the
    `statement_timeout` statement and reads the commit outcome by statement position; an unknown
    outcome is resolved before `RunTimeout` / `RetryExhausted` (design 4.1, 4.6, 4.10, 8.3, 10.5,
    10.12, 11.4; the `engine-and-concurrency` and `design-invariants` rules). Facts from
    pg-researcher: `statement_timeout` limits each statement also inside a pipeline, `COMMIT` is
    not timed out, and a `57014` after `COMMIT` means committed.
  - #63 (direction only, the issue stays open): ADR-0009 (accepted) - the core owns versioned SQL
    for the internal tables in a dedicated schema (Alembic's defaults compare only the default
    schema - checked; a schema that is the default schema, e.g. through `"$user"`, is compared),
    no DDL at startup, a `42P01` / `42703` / `42501` on an internal table names the command or
    grant;
    partitioning and keys wait for #72 (design 8.5, 9.6).
  - #57, #59, #60: decided as hypotheses for the Phase 1a type spike (issue comments); the design
    text changes after the spike.
  - After an independent review (rebased onto spike 0006): ADR-0008's facts reproduced and
    corrected (`transaction_timeout` also ends the session during `COMMIT`'s deferred triggers;
    `set_config` takes the snapshot, needs a text parameter and replaces a smaller default; the
    `ROLLBACK` tag); design 10.5's sketch classifies failures in the engine, marks `bounded` on
    the command, continues without a second claim after `ResolveClaim` and keeps every `yield`
    out of the `except` clauses; the equality rule points at #76 for a parent key before `add`;
    seven questions recorded as open for the maintainer in ADR-0008 / ADR-0009.
  - The maintainer answered the seven questions and accepted ADR-0008 and ADR-0009 (2026-11-26):
    after a successful `ResolveClaim` the engine rolls back and starts a normal attempt (no
    `claimed` state; design 10.5 also raises non-retryable failures instead of retrying them);
    `RunTimeout` directly under `PlatinaError` with stages `load` / `backoff` / `commit`; the
    budget replaces a smaller default `statement_timeout`; Platina's Alembic integration refuses
    to autogenerate when the internal schema is the default schema; the internal-schema downgrade
    is forward-only (expand/contract stays open in #63); #22 runs on test-only DDL and does not
    wait for #72.
- Spike 0007 (#79, design 9.6: the type shapes of #48, #57, #59 and #60 under pyright and mypy):
  write-up `docs/spikes/0007-phase-1a-type-shapes.md`, reviewed by architect (two rounds) and two
  independent review sessions, reproduced by type-reviewer (five rounds). Holds on the lines it
  wrote under three conditions: the owner of a relation operation and of a `Load.after` path must
  be invariant (both checkers otherwise accept another entity's operation in `insert(...)` and
  another entity's path in `Load.after(...)`), `relation.load(...)` takes relations only (a
  covariant `LoadPath`), and a relation operation is not a column operation. Known checker
  differences remain (mypy accepts a declared type that widens a relation's owner; inline
  `Annotated` metadata; an `owned=` flag given a literal-initialised constant). Spike 0002's use
  cases 3, 6 and 8 become expressible. The maintainer decided (2026-11-26): `owns_many(...)`
  declares an owned relation (no `owned=` flag), candidate B writes the owned children of a new
  root through `insert(root, *children)`, and `Entity.where` requires a predicate. Design 9.6
  links the write-up; §4.3 / 4.4 / 4.7 / 4.8 / 8.2 change with the two follow-up ADRs (#60 point 4,
  #59 point 2), the second of which also decides whether row sets replace partial `.where`
  loads.
- ADR-0010 (accepted by the maintainer 2026-11-26; #57, #60): writes beyond `.set`. Records the
  decisions of #57 / #60 (`insert(entity, *children)` in the commit batch, `insert_all` a separate
  bulk operation; owned rows only through their root and no write operations on other relations;
  `owns_many`; candidate B; `Entity.where` needs a predicate; `order.delete()` with engine-issued
  deletes of the owned children) and decides: ownership one level deep; seal checks of
  `owns_many` / `parent_fk` / `aggregate_root`; a `UsageError` at the call for direct writes of
  owned children (the `Part` base stays a rejected alternative) and for the misuse of new, loaded
  and ref snapshots; a `SealError` for `identity`-key roots with owned relations in Phase 1a;
  delete semantics (unloaded owned relations deleted, one `WITH ... DELETE` statement per root
  table, key-only predicate, its planner edges, operations on deleted children dropped only
  across chain steps); `ForeignKeyViolation` for `23503` / `23001`; a `Write[O]` alias (a working
  name; #13 fixes it). Facts: a spike 0007 addendum - types A1-A3 (reproduced by type-reviewer)
  and PostgreSQL 18 experiments with their scripts (one statement deletes a root that references
  its own owned row, and two root tables that reference each other; a concurrent `add` with its
  root bump is `40001` under SERIALIZABLE and REPEATABLE READ; a non-owned insert committed just
  before a delete gives the delete `23503` at either level; `23503` names the referencing table; a
  cascade that matches no row adds no predicate lock). Reviewed by architect (two rounds) and an
  independent review. Design 4.2-4.4, 4.6, 4.8, 4.12, 8.2, 8.3, 9.6, 10.7, 10.8, 10.12, 11.3,
  11.8 (EN + KO), ADR-0003 and ADR-0004 amended in place, the `design-invariants` and
  `engine-and-concurrency` rules.
- ADR-0011 (accepted by the maintainer 2026-11-26, #59): row-set loads and the shape of dependent loads. A `Load.after`
  function returns one ref, a list of refs or a row set (`Entity.where(...)`); its load arguments
  go on the result, `Load.after(fn, missing=...).load(...)` (changes #59 point 3; probed and
  reproduced as spike 0007 round 6, which also drops the invariant `Path`); partial `.where` loads
  stay, with constant predicates, and seal rejects date and date-time constants (not `time`;
  `None` allowed) in any predicate of a load declaration - a partial `.where` at any depth and
  `Load.when`'s condition and `match`; seal also checks that a `Load.after` function returns one
  entity, read from its now required return annotation, and that every load argument is owned
  by it (the reproduction's W6-W8); a `Load.after` adds one stage after its inputs (the stage
  count is the plan's depth); a row chosen by a key the caller has, whose absence is an error, is
  a ref parameter, not a `Load.after`. Numbered 0011 (`0010-writes-beyond-set.md` takes 0010).
  Reviewed by architect (two rounds). Design 3.1, 4.3 (a cross-reference), 4.7, 4.13, 8.2 and 9.6
  updated; ADR-0004 Decisions 3 and 4 and its known mypy gap amended in place (load paths are
  receiver-fixed places, the variance ADR-0011 declares; the gap no longer reaches `Load.after`),
  and a cross-reference in ADR-0010;
  `docs/architecture.md` lists the ADR.
- Release pipeline (#44): `.github/workflows/release.yml` runs on `v*` tags. `vX.Y.ZrcN` is
  published to TestPyPI only, `vX.Y.Z` to PyPI only plus a GitHub Release whose notes are the
  `## [X.Y.Z]` section of `CHANGELOG.md`; any other tag shape, a tag whose commit is not on
  `main`, or a final tag without its changelog section fails before the build. The version comes
  from the tag (`uv version --frozen`, then `uv build`; `pyproject.toml` keeps a placeholder and
  `uv.lock` is untouched), the wheel and the sdist are installed into empty environments and
  their `importlib.metadata` version is compared with the tag. Publishing is `uv publish` with
  trusted publishing (no token or secret; `id-token: write` only on the publish jobs, in the
  `testpypi` / `pypi` environments) and PEP 740 attestations from `astral-sh/attest-action`
  (`uv publish` uploads attestations but does not create them). Every action in the workflow is
  pinned by commit and uv by version. Tag and changelog checks are `tools/release.py` (standard
  library only, unit-tested). The `commit` and `architecture-guard` skills, `docs/workflow.md`
  sections 2, 4 and 8 (with the maintainer's setup checklist - environments limited to `v*` tags,
  a reviewer on `pypi`, a `v*` tag ruleset, since a tag runs the workflow of its own commit -, the
  release procedure and the re-registration of the trusted publishers after the repository
  moves), `docs/architecture.md` and `AGENTS.md` describe it. The wheel and the sdist now
  carry `LICENSE` (`license-files` in `pyproject.toml`; before, neither did).
- The maintainer's decisions on #9 (2026-11-26) and spike 0008 (design 9.6, null tests and
  comparisons with `None` under pyright and mypy; write-up
  `docs/spikes/0008-null-comparison-shapes.md`, reproduced by type-reviewer):
  - Null tests are `col.is_null()` / `col.is_not_null()`, typed on nullable columns only.
  - `col == None` / `!= None` are rejected: typed as a non-predicate, so a place that needs a
    predicate rejects them, and a `UsageError` at run time.
  - Ordering against `None`, enum ordering (`IntEnum` / `StrEnum` included) and comparisons on an
    embedded value column are `UsageError`s raised by the operator; seal turns one raised inside a
    `Check` / `Index` / `@invariant` lambda into a `SealError`. Value operands of enum ordering
    and embedded comparisons are not rejected by type as well (spike 0008 V-F not taken).
  - The non-predicate type of `== None` is `UseIsNull`, not exported from `platina`.
  - A check that needs a field's type resolves that field's annotation at the operator
    (`annotationlib`, `FORWARDREF`); a value type not defined yet is a `UsageError` at once,
    never deferred to seal.
  - A nullable embedded value (`Col[Money | None] = embedded(...)`) is a `SealError` in Phase 1a.
  - A predicate has no truth value.
  - The numeric cast is deferred. How a predicate on a `bool` column is written is open
    (decided after a probe when #9 builds the comparison operators).
  - `Entity.ref` / `where` / `stub` / `set` / `delete` raise `NotImplementedError` naming the
    delivering issue until #11 / #13; a unit test pins the remaining list.
  - The residual gaps of spike 0008 are accepted; seal rejects a `Col[object]` field.
  - A child never moves to another parent: `.to()` on a `parent_fk` column is a `UsageError`,
    which replaces ADR-0010's interim planner rule.
  - `parent_fk`, `owns_many` and `Owned` are the final names.
  - The field descriptors are placed with the declarations, not in `core/snapshot` (in
    `core/model`, ADR-0012).
  - Design 4.2, 4.4, 8.2, 9.6, 10.3, 10.8, 10.12 and 11.8 (EN + KO), ADR-0003, ADR-0004 and
    ADR-0010 amended in place, and `docs/architecture.md` were updated.
- ADR-0012 (accepted, #9): layering inside `platina.core`. A second exhaustive import-linter
  contract orders the subpackages: the declarations (`model`) and `engine` as independent
  siblings, then `planner | plan`, `changes`, `snapshot`, `schema` (frozen metadata), `expr`
  (AST), `errors`; a `forbidden` contract keeps `model` from importing `planner`. The empty
  `platina.core.model` package is added, the `schema` / `snapshot` docstrings follow the ADR,
  `SealedRegistry` is placed in `app`, and the dialect port waits for #16. ADR-0001 is amended
  in place (pure checks and the mutable registry in `core/model`); design 10.3, 10.4, 10.8 and
  10.9, `docs/architecture.md` and the architecture rule describe it.
- `platina.drivers` (#18, ADR-0013 accepted): the driver contract without psycopg -
  capability-split Protocols, the statement shape, per-statement replies `Completed` /
  `Failed(at)` / `Lost` and `database_error(fault, *, usecase)` mapping 23505 / 23514 / 23503 /
  23001 / other SQLSTATEs onto the 10.12 hierarchy - and `platina.drivers.psycopg` with
  `SyncPsycopgDriver` / `AsyncPsycopgDriver`: a pool of autocommit connections with a per-pool
  adapters map, one pipeline round trip per call, COPY outside pipelines, connections returned
  idle, rolled back or closed. `UniqueViolation` and `CheckViolation` fix their SQLSTATE (ADR-0006
  amended). Runtime dependency `psycopg[pool]>=3.3` (no bundled libpq); a `binary` dependency
  group for development, left out by `make test-unit-ft`; guard A102 narrowed to
  `platina.drivers.psycopg`; the first `tests/integration` suite, one database per test.
- `platina.ForeignKeyViolation` (#18, decided by ADR-0010): the `DatabaseError` for `23503` and
  `23001`, not retried; `sqlstate: Literal["23503", "23001"]`; `database_error` adds a hint to
  delete or re-point the referencing rows. Naming the referencing entity and field waits for
  #25's constraint names; until then the `Table:` line names the table.
- The maintainer's decision on #76 (2026-11-30), the recommendation taken as written:
  - Reading a column of a new entity that has no value yet - the `identity` key before commit, a
    server default, `version`, the parent key of an owned child the caller constructed - is a plain
    `UsageError` with `entity`, `field` and a `hint` (for the parent key, the parent's id); no new
    error class. `version` too starts without a value.
  - The constructed child never shows its parent key; the receiver of `order.set(...)` /
    `insert(t, ...)` supplies it when the change is built, and the snapshots built
    from the change (`r.inserted(Item)`, a later `chain` step, a later load) have it.
  - `==` keeps #54's rule with no exception; the hash is not affected; an event or
    `returning(...)` built from the key raises at that line; `repr()` does not raise.
  - ADR-0010's "one new entity inserted twice" includes `add`: one child added twice, or to two
    roots, is `ConflictingWrites`.
  - `@invariant(fields=...)` naming a `parent_fk` column is a `SealError` (#9's seal stage). When
    an `@invariant` method runs on an instance is a new decision issue, #91.
  - Direction for stubs (#27, #50): a child inside `Order.stub(items=[...])` carries the root's
    key, `Item.stub()` alone has no value for it, a different `order_id=` is a `UsageError`.
  - Design 4.2, 4.4, 4.6, 8.2, 10.8 and 10.12 (EN + KO), ADR-0003 and ADR-0010 amended in place,
    and `docs/architecture.md` were updated.
- Field declarations (#9, first part): `Col[T]` with class access `Column[O, T]` and instance
  access `T`, the column field specifiers `column` / `pk` / `fk` / `parent_fk` / `embedded` /
  `version_column`, `server_now()`, `Id[E]` and `@value`, exported from `platina`.
  - `@value` classes are built with the keyword constructor (`Money(amount=Decimal("1000"))`),
    are immutable (`UsageError` on any write) and are equal, hashed and ordered by their fields.
  - Rejected when the class is decorated: other specifiers, server, plain and unhashable
    defaults, inherited fields, methods `@value` owns, `__post_init__` (never called), and
    string or quoted annotations; a `__repr__` the class defines is kept. A subclass of a value
    is rejected when it is defined. The entity-side specifiers (`pk`, `fk`,
    `parent_fk`, `embedded`, `version_column`) take effect with `Entity` (#9).
  - `Column`'s variance is declared (owner covariant, value invariant) because PEP 695 inference
    got it wrong (spike 0009, reproduced by type-reviewer, which also showed that spikes
    0001 / 0006 / 0007 give the same verdicts on an inline-typed module).
  - A field's type is resolved lazily (`annotationlib` `FORWARDREF`); a type not defined yet is
    an immediate `UsageError`.
  - Design 4.2, 4.12, 8.2, 10.3, 10.8 and 11.8 (+ KO), ADR-0004 (amended in place),
    `docs/architecture.md` and the `type-tests` skill describe it. Design 8.2 points the numeric
    cast at #89 and custom column types at #88.
- Entities and events (#9, second part): `Entity` and `@event`, exported from `platina`.
  - `class Order(Entity, table="orders", aggregate_root=True)`: `dataclass_transform` and the
    table keywords on the base class, no metaclass (spike 0010, reproduced by type-reviewer:
    a metaclass loses the table-keyword checks); one slot holding a frozen snapshot state.
  - The keyword constructor needs an active ID source, `identity`-key entities included; a
    `uuid7` key comes from it and is stored as a plain `UUID`. The read side of ADR-0002 is in
    `core/snapshot/ids` (the `ContextVar`, `installed()`, RFC 9562 version-8 fallback IDs, a
    layout recorded in ADR-0002 Decision 3).
  - A column without a value (an `identity` key, a server default, `version`, a `parent_fk`) is
    a `UsageError` on read and `<unset>` in `repr`. Equality follows #54 / #76, and `hash()` is
    the type plus the key (`UsageError` for an unset `identity` key). Writes, copy, deepcopy and
    pickle are `UsageError`s.
  - Rejected at class creation: a base other than `Entity`, the reserved names, not exactly one
    `pk()` or an unknown `pk(generated=...)`, a default with a server default, defining
    `__init_subclass__` or a copy / pickle hook, a generated or internal name as a field, and
    `@value`'s rules. Calling `__init__` again is a `UsageError`.
  - `ref` / `stub` (#11), `set` / `delete` (#13) and `where` (#83) have their final signatures
    and raise `NotImplementedError`; a unit test pins the list.
  - `@event`: immutable, equal and hashed by fields, unordered; in Phase 1a a field is bare (a
    default or a field specifier is rejected when the class is decorated), the other rules are
    `@value`'s; `aggregate=` stored for seal.
  - Accepted residual gaps (design 8.2), pinned as passing type tests: `Order.ref(user.id)`, a
    subclass of an entity, a field specifier on an event field; a bare `@event` is caught by
    mypy only.
  - `Op` (covariant), `RelOp`, `RowSet` (invariant), `Changes` and `Pred` (covariant) are
    declared, not exported, until #13 / #83 / #9's comparisons part build them.
  - Design 4.2, 8.2 and 10.8 (+ KO), ADR-0002 / ADR-0003 / ADR-0004 (amended in place), the
    architecture doc and spike 0010 describe it; the pytest `norecursedirs` keeps pytest's
    defaults so a `.hypothesis` directory is not collected.
- Column operations and the operand marker (#9, third part; spike 0011, reproduced by
  type-reviewer). Not exported from `platina`.
  - `Expr[O]` in `core/expr/operand`: the operand marker, one class declared covariant in
    its owner; `Column` and `Pred` derive from it. The AST base formerly named `Expr` is `Node`,
    and `column(server_default=...)` takes a `Node` (`server_now()` returns one).
  - `ColumnRef(owner, name, part)`: a path into an embedded value nests the value's field.
  - `Column.to(value)` and `Column.add(delta)` build `Op[O]`, a frozen `ref` / `kind` / `value`
    record with no public constructor (`Op()` and `Op(...)` are type errors and `TypeError`s). `.add()` has three
    self-typed overloads (`int`, `float`, `Decimal`), so any other column is a type error in
    both checkers.
  - `Column.path(field)` builds a path column (`Order.total.path(Money.amount)`), and
    `value_type()` follows it to the value's field.
  - `UsageError` at the call: `.to()` on the primary key, a parent key, `version` or through a
    path (an accepted residual gap: it type-checks); `.add()` on a primary, foreign or parent key,
    `version`, a whole embedded value, a nullable or a non-numeric column; `.to()` and `.add()`
    on a field of a `@value` or an `@event` (an accepted residual gap: it type-checks as an
    `Op` of that class); a column, path or predicate as the value; `path()` on a
    receiver that is not an embedded field, on a path, or with a field of another class.
  - Design 4.4, 8.2, 10.8 and 11.8 (+ KO), ADR-0004 and ADR-0012 (amended in place) and the
    architecture doc describe it.
- Relations (#9, fourth part; shapes measured under both checkers before the build and
  reproduced by the maintainer). Exported: `Rel`, `Owned`, `Relation`, `OwnedRelation`,
  `RelColumn`, `many_to_one`, `one_to_many`, `owns_many`.
  - `user: Rel[User] = many_to_one(via=lambda: Order.user_id)`, `comments:
    Rel[list[Comment]] = one_to_many(...)` and `items: Owned[list[Item]] = owns_many(...)` on
    entities. Class access is `RelColumn[O, T]`, a read-only `Relation[O, E]` and
    `OwnedRelation[O, E]`; on the instance a `Sequence[E]` or `T`, whose reading raises
    `NotImplementedError` naming #11 until loaded relations exist. Relations are not constructor
    parameters (a type error and a `TypeError`) and stay out of equality, hash and `repr`.
  - The specifiers are typed by their key column: `owns_many` / `one_to_many` take the child
    entity from the target column, so another entity's target or `order_by` is a type error;
    `many_to_one` has four overloads (an `Id[T]` key, nullable or not, and an `int` key whose
    target comes from the annotation; the `int` side's gaps are accepted and left to seal).
  - Declared variance: `Relation` / `RelColumn` covariant in the owner, `OwnedRelation`,
    `RelOp` / `AddOp` and the descriptors `Rel[T]` / `Owned[T]` invariant.
  - `OwnedRelation.add` / `remove` / `update` build `AddOp[O]` / `RelOp[O]` (not exported): a
    frozen record of a `RelationRef`, the kind, the child and the column operations of an
    update, equal and hashed by identity, with no public constructor. A child that is not an
    entity of the child class, and an `update` operation that is not the child's column
    operation, are `UsageError`s at the call; `update(item)` without operations is valid.
  - `UsageError` when an entity is created: a relation without a relation specifier or with a
    column one, a `Col[...]` with a relation specifier, the wrong relation specifier for
    `Rel` / `Owned`, a collection that is not exactly `list[E]` and a `many_to_one` that is not
    exactly `Rel[E]` / `Rel[E | None]` (`E` one entity name: no union, `Annotated`, alias or
    nested list), an `E` already defined that is not an entity class or is `Entity`, and quoted
    or unevaluable types inside `Rel` / `Owned`. A wider child annotation that type-checks
    (`Owned[list[object]]`, since `E` is only a lower bound) is an accepted gap; seal checks the
    child class against the target's owner.
  - The class access is immutable: `copy` and `deepcopy` of `Relation`, `OwnedRelation` and
    `RelColumn` give the same object, and pickling one is a `UsageError` at `dumps`. A shallow copy of a `RelOp` is a second op with the same
    child; `deepcopy` and `pickle` raise `UsageError` (the child entity). A value or an event
    "has no relations" (formerly "not supported yet").
  - Design 4.2, 4.4, 8.2, 10.8 and 11.8 (+ KO), ADR-0004, ADR-0011 and ADR-0012 (amended in
    place) and the architecture doc describe it.
- Comparisons (#9, fifth part; shapes measured under both checkers and the database facts
  against PostgreSQL 18, reproduced by the maintainer). `Pred` and the nodes are not exported.
  - `Column`'s six comparison operators (spike 0008's V-D6): a value of exactly `T` or a column of
    the same value type gives `Pred[O]` / `Pred[O | O2]`; `== None` / `!= None` are typed
    `UseIsNull`, so every place that requires a predicate rejects them. `is_null()` /
    `is_not_null()` exist on a nullable column only. `in_(value, *values)` takes at least one
    value by type (a list is starred); an empty unpacking at run time is always false.
  - `Pred[O]` holds an AST node (`Compare`, `IsNull`, `InValues` over `ColumnRef`s and `Param`
    values), is equal and hashed by it, has no public constructor and no truth value.
  - One run-time "value is a `T`" check for the comparisons, `in_`, `.to()` and `.add()`: `Id[E]`
    takes a `UUID`, a number column no `bool`, a `date` column exactly a `date`; a type Phase 1a
    has no column type for (`Literal`, `list[str]`, `object`, `Any`, other unions) is a
    `UsageError`. `.to(None)` on a non-null column is a `UsageError`.
  - `UsageError` at the operator: `None` (naming `is_null()` on a nullable column, "never NULL"
    on a non-null one), ordering against `None`, enum ordering, a whole embedded value, a field of
    a `@value` or an `@event`, and two columns of different value types. A column has no truth
    value (`if Order.active:`, `not Order.active`) and is unhashable (`__hash__: None`).
  - A predicate on a `bool` column is written `Order.active == True` (with `# noqa: E712` under
    ruff).
  - Design 4.3, 4.12, 8.2, 10.8 and 11.8 (+ KO), ADR-0011 point 7 (amended in place: the empty
    `in_(*[])`, `None` a `UsageError`), the architecture doc and the notes on spikes 0002 and 0008
    describe it; 4.12 indexes `r.updated(...)` by a column.
- The type mapping (#9, sixth part, E1; spike 0012, its main database facts checked
  independently by the maintainer). Not exported from `platina`.
  - `platina.core.schema.mapping`: one table that the operators' value check and seal read.
    `value_class()` gives the class a value is checked against, `column_type()` a dialect-neutral
    `ColumnType`: `int` `bigint`, `float` `double precision`, `Decimal` `numeric` without
    precision, `bool`, `str` `text` (`varchar(n)` with `length=`), `date`, `datetime`
    `timestamptz`, `UUID` / `Id[E]` `uuid`, an enum whose member values are all `str` stored as
    text (or native), and a `@value` class embedded.
  - The internal `Column` adapter `fields.value_type` is removed; `checks.declared_type` takes a
    `ColumnRef`.
  - Design 4.2 and 4.12 use aware `datetime`s; design 8.2 (+ KO) has the type mapping table and
    the `datetime`, enum and `Literal` / generic decisions; spike 0012 records the database
    facts, with notes for #103 and #25.
- `Check`, `Index` and `@invariant`, exported from `platina`, with `Column.desc()` (#9, eighth part,
  E3; maintainer 2026-12-01).
  - `platina.core.model.constraints`: `Check(lambda: <predicate>)`, `Index(lambda: (<column or
    ordering>, ...))` and `invariant(fields=lambda: (<column>, ...))`, which keeps the method's
    type; the lambdas are stored unevaluated. `@invariant` on a `staticmethod`, `classmethod` or
    `property` is a `UsageError`, and so are a non-callable `fields=`, anything but a plain
    function, a coroutine or generator function and a second `@invariant` on one function; the
    method is typed `(self) -> bool`, and an empty `fields=` or `Index` is a type error.
  - Class creation reads an entity's `Meta` for shape (a class without a base, only `indexes` /
    `checks`, tuples of `Index` / `Check` holding lambdas); an `@invariant` wrapped in a
    descriptor (`cached_property` included) is refused; a `@value` or `@event` with a `Meta` or
    an `@invariant` is a `UsageError`.
  - `Column.desc()` returns `Ordering[O]` (`platina.core.expr.ordering`, not exported): `Pred`'s
    shape, not an operand, rejected at the call where a comparison is.
  - Seal checks them after each entity's relations, in declaration order: an index is a non-empty
    tuple of the entity's columns and orderings, no whole embedded value, no column twice, at
    most 32 columns (PostgreSQL 18.6); a check is a predicate over the entity's columns; one
    `Meta` declares no index or check twice; `@invariant(fields=...)` names the entity's columns -
    a whole embedded value and a path included - none twice, and no parent key, primary key or
    version column. `EntityInfo` gains `indexes`, `checks` and `invariants` (`IndexInfo`,
    `IndexTerm`, `CheckInfo`, `InvariantInfo`).
  - Design 4.2 and 8.2 (+ KO): the `.desc()`, index / check and invariant items; "Items 8.2 leaves
    to #9" is gone, every row implemented.
- The registry and seal stage ① (#9, seventh part, E2; ADR-0014). Not exported from `platina`.
  - `platina.core.model.registry`: `Registry` (entities, `@value` and `@event` classes),
    `Registry.of(...)` and `collect(modules)`, which keeps the declarations each imported module
    defines and imports nothing.
  - `platina.core.model.seal`: `seal_entities(registry)` evaluates the annotations and the
    specifier lambdas and raises `SealError` at the first violation (each entity, each value,
    each event, then names and ownership across classes). It checks: an undefined name or a
    quote left in a type; a column with no column type, `length=` /
    `enum_as=` on the wrong type, a `length=` that is not an `int` from 1 to 10485760,
    `enum_as="native"` (until #25), `server_default=server_now()` on a column that is not
    `datetime`, a `version_column()` that is not a non-null `int`, a nullable or non-`@value`
    embedded field, a `@value` field not embedded, a value inside a value, an `Id[E]` whose `E`
    is not an entity, an event field with no column type that is not a `@value`; a NUL in a
    table or column name; key types against
    `generated=` and the `fk` / `parent_fk` target; the relation rules (child, `via`,
    nullability, key, `order_by`); an event's aggregate; table and column names (duplicates,
    63 bytes, system columns); ADR-0010's ownership rules; a class outside the registry, with a
    hint by cause. A specifier lambda's `Exception` becomes a `SealError` with the original as
    `__cause__` and the lambda's file and line.
  - Class creation: an entity with more than one `version_column()` field is a `UsageError`.
  - `platina.core.schema.entities`: the sealed entity map (`EntityMap`, `EntityInfo`,
    `ColumnInfo`, `RelationInfo`, `EventInfo`).
  - Design 8.2 (+ KO): the "Seal stage ①" items; the rows E2 implements leave "Items 8.2 leaves
    to #9"; "When the rejection fires" wraps any `Exception`.
- ADR-0014 (accepted, #9): the registry is an explicit object built at seal, not module state.
  A declaration registers nothing; at seal `app` imports `App(modules=[...])` and builds an
  immutable `Registry` of the declarations those modules define, which seal's pure checks take
  as an argument; a class outside it is a `SealError`. Design 10.3, 10.9 and 8.2 (+ KO),
  ADR-0001, ADR-0006 and ADR-0012 (amended in place), the architecture rule, the `model` and
  `migrate` docstrings and `docs/architecture.md` describe it.
- The expression AST's boolean and aggregate nodes and its compile-cache key (#10):
  `cache_key.split(node)` gives a hashable structure without bind values, and the values apart.
  A user-defined node that follows the node rules takes part without registering, and a field that
  breaks them is a `TypeError`. No public
  syntax for OR / NOT yet (#52).
- `Entity.ref(id, expected_version=...)`, `Entity.stub(...)`, `Repository[E]` with `Finder`, and
  reading a relation on an instance (#11). A ref raises `UnloadedReference` on every read, `==` and
  `hash()`; a relation that was not loaded raises `RelationNotLoaded`, and one read on a new entity
  is a `UsageError`, not an empty list. A stub invents no values: only IDs, declared defaults and
  the keys a relation fixes are filled in (the children of a collection carry their parent's), a
  key given that contradicts its relation is a `UsageError`, and so is reading another column that
  was not given. `copy.replace(entity, field=...)` is the `UsageError` of the other copies.
- Writes as data (#13): `order.set(...)`, `order.delete()`, `insert(entity, *children)` and
  `emit(event)` build a `Changes`, `+` collects those of one step, `@step` declares a step and
  `with chain(order) as (c, order):` runs steps one after the other on the latest state.
  `SetOp[O]` names what `.set` takes. Every misuse of ADR-0010's table is an error at the call: a
  write to a new entity, a ref, an owned child outside its root, one field twice
  (`ConflictingWrites`), a view after its block (`ChainClosed`), a snapshot a chain replaced
  (`MovedSnapshotAccess`), and an entity built in a step and never inserted. Nothing executes the
  changes yet (#15, #17).
- Use cases (#94, #12): `@usecase` and `@usecase(isolation=..., retry=Retry(...), timeout="2s")`;
  `pay.bind(...)` describes a run (`Bound`) and `pay(...)` calls the function directly, both with
  the function's own signature. A parameter the runner fills is declared `now: Now = INJECTED`;
  `bind` refuses it and a direct call needs it. `bind` takes refs, not loaded snapshots. Seal checks
  the parameters and builds the record the engine will run. A nested direct call draws new IDs from
  the source of the outer call. Nothing runs a `Bound` yet (#17, #21).
- `@invariant` methods run (#91, ADR-0016 Proposed): when a step returns, on each row it inserted or
  updated in a field the invariant names. `False` raises the new `InvariantViolation`. The method
  reads only the fields it names and the row's keys. A column with a `server_default` in `fields=`
  is now a `SealError`: write that rule as a `Check(...)`. Errors of a step that a use case runs carry
  the use case.
- Load declarations and the sealed load plan (#14): `Load(...)`, `Profile(...)`, `Load.when`,
  `Load.after(...).load(...)` and `Load.recursive`, with nested paths and the partial loads
  `.where(...)`, `.count()` and `.exists()`. Seal checks them against the use case and gives each
  record its stages, whose number is the depth of the declarations. A count is read with
  `len(order.items)`, an existence with `if order.items:`. Seal also checks that a Finder's column
  is the primary key or `unique=True`, and `fk(...)` takes `unique=True`. `RelationNotLoaded` says
  where the relation was read. A parameter that is a list or a union of entities, which nothing
  could load, is a `SealError`. `Load()` loads the row alone. `unique=True` in a `@value` or an
  `@event` is a `UsageError`. Nothing runs a plan yet (#16, #17).
- The commit planner (#15): `platina.core.planner` turns the changes of a use case into batched
  statements in an order that keeps every foreign key and unique column valid, a root's delete with
  its owned rows in one statement, and the root's `version` incremented with a child's write.
  `CommitCycle` names the rows and constraints that wait for each other; a stub's ID, or that of an
  entity built outside a run, is a `UsageError` ("a test-only ID reached a commit"). Internal:
  nothing executes a plan yet, and `IntraUsecaseConflict` comes with set changes (#33). Design 10.7 states the UPDATE edges and what a deleted root's
  unloaded rows mean for a cycle.
- The SQL compiler (#16): `platina.sql` compiles the stages of a load plan and the statements of a
  commit plan to PostgreSQL. One statement per parameter and relation, a relation's rows found
  through the condition on its parent, so a stage stays one round trip at any depth; one array per
  column for writes, so the text never depends on the number of rows. Text is cached under the
  statement without its values. `DialectCapabilities` and the dialect port sit in
  `platina.core.engine` (ADR-0012, amended). `Load.recursive` needs no `CYCLE` clause (design 8.2).
  A constructor value of another type than its column's is a `UsageError` at the commit, not cast.
  Integration tests run generated commits against PostgreSQL. Internal: nothing executes a plan
  yet.
- The execution engine (#17): `run_usecase()` runs one use case as a generator of commands - load
  stages turned into snapshots, the call with new IDs and a fresh `Now` per attempt, one commit
  batch - and decides retries, the `timeout=` budget and whether a lost commit took effect, without
  I/O. New exceptions `RunTimeout` (ADR-0008) and `OutcomeUnknown`, which carries the run ID when
  nobody could tell whether the run committed (ADR-0008 Decision 6 amended). A `RelationNotLoaded`
  shows what the use case declared. Caller keys come with
  #22.
- The runners (#19): `drive_async` and `drive_sync` send the engine's commands through a driver,
  keep the run's deadline and hold a cancellation back while a commit or a rollback runs. The sync
  runner and the sync psycopg driver are generated from their async sources by
  `tools/syncgen.py` (`make sync-gen`, `make sync-check`). `session()` of a driver takes
  `max_wait`, a lost connection makes the pool replace its idle ones, and a cancelled load ends on
  the server too. New runtime dependency: anyio.
- Spike 0013 (#72, reproduced): `run_claim` and `run_result` need no partitions. A batched `DELETE`
  by `ctid` removes two million expired rows in 1 to 4 s beside 400 claims a second, and 200,000
  expired caller keys with their results in 1 to 2 s.
- Every row of the type mapping is written and loaded by integration tests (#103). A loaded
  `datetime` is in UTC. The driver sets the session settings that change how values are written
  (`TimeZone`, `DateStyle`, `extra_float_digits`, `client_encoding`, ...) on each new connection, so
  a server's or a role's own do not change what is loaded. A value that could not be stored or loaded
  again is a `UsageError`: a moment outside years 1 to 9999 in UTC, a NUL or a lone surrogate in a
  text, an `int` beyond a `float`. No custom psycopg adapter is needed; native enums wait for #25.
- `App` (#21): `seal()` imports and checks the modules it lists, and `run` / `run_sync` run a bound
  use case in one transaction and give a `RunResult` with a `ConsistencyToken`. `Pool`,
  `TxDefaults` and `SealedRegistry` are exported with them. Use cases 6, 8 and 9 of spike 0002
  pass on PostgreSQL (`tests/market`). A closed app, or an event loop that ends as `asyncio.run` ends it, leaves no connection
  on the server; a forked process opens its own; a run that got no connection says why. `import
  platina` now imports psycopg, so it needs a libpq.
- Platina's own tables (#63, ADR-0009): `platina internal-schema apply` creates and upgrades them,
  `print` writes the SQL for another tool and `version` compares; `apply_internal_schema(dsn)` in
  `platina.migrate` is the same as a function. A run on a database without them is a
  `DatabaseError` that names the command, or the missing grant.
- `app.run(..., idempotency_key=...)` (#22, #58): a second run with the key changes nothing and gets
  the first one's result, with `already_done=True`; with other arguments it is the new
  `IdempotencyKeyReuse`. `platina expire-runs --days N` and `platina.migrate.expire_runs` remove old
  run IDs and stored results. An integration test runs 800 unrelated commands on 8 threads
  without one serialization failure.
- `Changes.returning(v)` gives the caller of a use case a value, such as the ID of a new row, as
  `result.value`; `result.created(Tick)` gives the keys the database made. `c.run(...)` returns the
  value of its step. A run with an idempotency key stores both, and a repeated request gets them.
- `platina migrate new / up / down / status` with the extra `platina[migrate]` (#25, ADR-0017):
  Alembic migrations from the declarations, including checks, indexes, two tables that refer to
  each other and Platina's own tables. `platina.migrate.drift.compare_schema` compares a database
  with the declarations, also one that another tool migrates.
- `ForeignKeyViolation`, `UniqueViolation` and `CheckViolation` of a run name the entity and,
  except for a check, the field, for constraints with the names `platina migrate` gives them.
- `version_column(trigger=True)`: a database trigger bumps the version for other programs' writes.
- `examples/quickstart.py`, which `make test-wheel` and CI run with the built wheel installed in an
  empty environment (#30).
- Integration tests copy their database from a template where several share one, and run in 4
  processes with pytest-xdist (#20): 42 s instead of 145 s.
- Spike 0014 (#73, reproduced): the outbox log needs no partitions, and `PRIMARY KEY (xid, seq)` is its
  only index. Deleting millions of events costs, with the `VACUUM` after it, more WAL than their inserts
  did, and slows the inserts for seconds; a missing partition would fail the user's run instead. A
  cleanup deletes in batches of 10,000, each starting after the last key of the one before: from the
  start each time, a million rows take five times as long beside an old snapshot. #31 has to keep the
  cleanup behind its consumers, and to say what happens to their positions after a restore into another
  cluster.
- The event log (#23, ADR-0018 Proposed): a run stores its events in `platina_internal.event_log` with
  its other writes. Each has the `version` its aggregate root has after the commit; a root that the
  run does not write is bumped, and one that does not exist is a `NotFound`.
  `@event(..., ordered=False)` does neither. An ordered event needs a root with a
  `version_column()`. The internal schema is at version 2: run `platina internal-schema apply`.
  `platina expire-events --days N` and `platina.migrate.expire_events` remove old events.
- Inline projections (#23, ADR-0018 Proposed): `@projection(on=, into=, key=)` writes a row of a read
  model, declared `pk(generated="projection")`, in the transaction of the event. `Ops[E]` is what
  its body returns. A key that is no entity ID needs `allow_hot_key="reason"`.
- `App(plugins=[...])` takes an `Observer` (#23): `run_ended(RunReport)` gets each run with its
  attempts, a cancelled one included, and which projections met a conflict.
- The query path (#24, ADR-0019 Proposed): `@dto` classes, `select(...)`, `raw(Dto, t"...")`, `count`
  and `@query` methods build a `Query`; `app.query(...)` / `app.query_sync(...)` run one, and
  `app.read(consistency="snapshot" | "serializable")` / `app.read_sync(...)` several at one moment.
  Queries are `READ ONLY` and not retried, and their columns are compared with the DTO at every
  run: names, types and `NULL`. `Query`, `Select`, `Reader`, `SyncReader`, `dto`, `query`, `raw`,
  `select` and `count` are exported.
- `platina gen` (#24, ADR-0019 Proposed) writes `<package>/generated/sql.py`, a typed function and a
  `@dto` for each query of `<package>/queries/*.sql`. The types come from PostgreSQL, on a
  temporary database with the project's migrations or, with `--existing`, on the database as it
  is. `platina gen --check` finds an outdated or edited module without a database.
- `platina check` (#26): seals the app, finds outdated generated queries, and compares the tables of the
  database with the declarations, in a project with `migrations` or with `--dsn`. It reports every
  problem at once and exits with 1. A foreign key with `ON DELETE RESTRICT` between rows that one
  statement may delete is one, also where another tool migrates (ADR-0010).
- Row sets as loads (#83, ADR-0011): `Entity.where(pred, *preds)` describes the rows that match, and
  a `Load.after` function declared `-> RowSet[E]` (exported) loads them in its stage, by key and
  perhaps none, with the relations of `Load.after(fn).load(...)`. The parameter is declared
  `Sequence[E]`. Use cases 3 (coupon) and 5 (seat reservation) of spike 0002 run on PostgreSQL.
- The test kit (#27). On the result of a step: `r.updated(row)[Column]`, `.inserted(cls)`,
  `.removed(row)` and `.written`. `platina.testing`: `Add`, `contents` (a row with its relations as
  a `dict`), `compiled` (SQL without a database) and `TestApp`, an app on another database with
  `freeze_now`, `expect_roundtrips`, `pause_after_load` and `stats`. `platina.testing.plugin`: the
  pytest fixtures `pg_database` and `app_with_db`, a copy of a migrated template per test.
  `platina.testing.strategies`: `snapshots` and `operations` for Hypothesis. The new extra
  `platina[testing]` brings pytest, Hypothesis and the schema tooling.
- The Python examples of the README and the design document run as tests (#29,
  `tests/integration/docs`, Sybil); one that cannot run says why in the document.
- Spike 0016 (design 9.5, #28), reproduced: one round trip per stage makes a command 3 to 5 times
  faster than a statement at a time once the server is 1 ms away; calling the use case is 5 to 9 % of
  a command on a local database; three of ten use cases need a `Load.after`; 500 use cases seal in
  about 60 ms. No decision of the design changes.
- Async projections (#31, ADR-0020, Proposed): `@projection(..., mode="async")` with any key,
  written after the commit by one consumer per projection. `platina work` or `app.work()` runs them,
  `app.catch_up()` / `catch_up_sync()` apply what is committed. An event that cannot be applied stops
  its consumer (`ConsumerStopped`), which is never skipped; plugins with `consumed(report)` get the
  lag. `platina consumers list / forget / skip`. `platina expire-events` keeps what a consumer has not
  applied. The internal schema has a third step: run `platina internal-schema apply`.
- `then(...)` and `@process` (#32, ADR-0021, Proposed): use cases that run after the commit, and async
  handlers that may talk to other services and return the use case to run next. `platina work` and
  `app.work()` do these jobs as well, any number of workers at a time; `app.catch_up()` does what is
  due. The jobs of one aggregate keep their order per handler, each commits once, and
  `ctx.idempotency_key` is the same in every attempt. `RetryLater` and the optional base
  `DomainError` say what is tried again; `app.provide(cls, factory)` makes what a handler needs. A job
  that is given up blocks its aggregate until `platina jobs retry` or `skip`; `platina jobs list` and
  `dead`, and plugins with `job_ended(report)`, tell. `platina expire-jobs` removes the done ones.
  Trouble with the database is no attempt, and `DatabaseError.connection_lost` says when no connection
  could be had. A duration also takes `h` (`"24h"`). The internal schema has a fourth step: run
  `platina internal-schema apply`.
- Spike 0017 (design 9.5, #32): about 1.6 KB of WAL per event and handler. A take looks at the first 200 due
  jobs of a handler and puts aside those that wait for an earlier one of their key, so that its cost does
  not grow with the backlog. The reproduction refuted parts of the first write-up; its second round is
  pending.
- A run is tried again when PostgreSQL has no room left to track SERIALIZABLE transactions (`53200` from
  SSI, #74, ADR-0022, Proposed), like after a serialization failure. When no attempt is left, the
  error says to look for a transaction that stays open. Any other `53200` still ends the run, and any
  in a query is the caller's: PostgreSQL can lose room for good when a read-only one fails. Spike
  0015 says what causes it; design 7.3 has the settings that avoid it.
- Spike 0017 (design 9.5, #32): about 1.6 KB of WAL per event and handler; a take that joined the jobs of
  a key with each other took minutes behind one dead job, so it probes for the first one instead and
  puts off those that wait for a dead one.

### Changed
- `requires-python` is `>=3.14.1` (ADR-0015, Proposed; #95). On 3.14.0 a class with a name that is
  not defined yet inside `Annotated` (`Col[Annotated[Later, ...]]`) was refused with an error that
  blames the wrong field or name, and 15 unit tests fail; 3.14.1 to 3.14.5 and 3.14.7 pass them all. CI and the release
  build run 3.14.1, the lowest supported release.
- The run-time value check reads the type mapping (#9, sixth part, E1): it now rejects a naive
  `datetime` (`utcoffset()` is `None`) and a column of a type with no row (`time`, `bytes`, a
  plain class, an `Enum` with no members or with a member value that is not a `str`), as it
  already rejected `Literal`, generics, `object` and `Any`; the row "any other class: its
  instances" is gone. A column of such a type takes no operation: `is_null()` /
  `is_not_null()`, `.to(None)` and a comparison with `None` reject it too. An `IntEnum` member on an `int` column is
  still a value.
- Entity syntax (ADR-0003, accepted): entities inherit `Entity` with table options as class
  keywords instead of an `@entity` decorator, are created with the keyword constructor
  `Order(...)` instead of `Entity.new(...)`, are frozen at the type level (hashable in both
  checkers). The runtime rule - value equality over columns with a type-plus-primary-key hash -
  was provisional until #54 decided it (see Added).
- Field surface (ADR-0004, accepted): class access is `Column[Owner, T]` with fixed variance;
  value-object fields are declared `Col[...]`; embedded paths are `Order.total.path(Money.amount)`
  and value-object increments go through them; owner checks apply by type where the receiver
  fixes the owner (including `SetChange.emit_each`); queries are checked when their description
  is built, profiles, loads, indexes, checks and invariant field lists by seal.
- Design sections 4, 8.2, 10.3, 10.8, 10.12 and 11.8 (with the observed error codes), ADR-0002,
  README, the `design-invariants` rule, the `type-reviewer` agent and the `type-tests` skill
  follow these decisions.
- `UniqueViolation` and `CheckViolation` no longer take `sqlstate`: they fix it to `"23505"` /
  `"23514"` (#18, ADR-0006 amended by ADR-0013). Guards A102 and A104 allow psycopg and asyncio
  only in `platina.drivers.psycopg`. The `spike` dependency group no longer carries psycopg (it
  comes with the defaults).

### Fixed
- A message naming a declared `NewType` writes its name without the module (`its type is UserNo`,
  not `__main__.UserNo`).
- The quoted-type check of #9's first part, on entities, `@value` and `@event` alike:
  - `Col[Annotated[int, "x"]]` (string metadata) and `Col[Literal["a", "b"]]` were rejected as if
    they quoted a type. The check now reads only the type of an `Annotated[...]` and nothing of a
    `Literal[...]`: metadata and literal values are not types.
  - `Col[Annotated["Later", 7]]` was declared, although a quoted name is never evaluated (`.add()`
    and `.path()` then failed with "not defined yet"). A quoted type of `Annotated` is now
    rejected like `Col["Later"]`.
- `copy.copy(Order.number)` and `copy.deepcopy(Order.number)` raised `AttributeError` (#9's third
  part): the copy machinery built an empty `Column` and its immutable `__setattr__` read the
  missing reference. A class access is immutable, so `copy` and `deepcopy` of a `Column` (a path
  column included) now give the same object, as they do for the relation class access.
- `pickle.dumps(Order.number)` succeeded and `pickle.loads` then raised `AttributeError` (#9's
  third part). Pickling a `Column` (a path column included) is now a `UsageError` at `dumps`,
  whose hint says to read it again from its class: the `Op` it builds is what is serialised, and
  it survives a pickle round trip. `copy` / `deepcopy` still give the same object.
- A `Col[models.Money]` whose module was bound but did not have `Money` yet (a partly loaded
  module) raised a raw `AttributeError` when the class was created (#9's third part). It is now
  the "could not be evaluated" `UsageError`, naming the missing attribute, as for a missing name.
  - `Col[Annotated[Later, 7] | None]` with `Later` defined after the class was rejected as "not
    `Col[...]`": Python could not evaluate it even in part, so it came back as one forward
    reference. The error now says the annotation could not be evaluated when the class was
    created, names `Later`, and suggests `Col[Annotated[Later | None, 7]]`.
- Two messages of `@event` worded for another kind (#9): `.to()` / `.add()` on an event's field
  gave the hint of a value's field ("to change an entity's embedded value, write the whole
  value"), and an event is never embedded; the hint is now only "build a new <Event> with its
  constructor". Calling `__init__` again on a built event said "called on a event"; it now says
  "an event", as do the other messages that name the declaring kind.
- `python -m tools.guards tests/` checked no file and reported "0 violation(s)" (#92). A directory
  now stands for the tracked and untracked files under it, and a path that names no file (a typo,
  a deleted file, a path outside the repository) exits with code 2 and is named. The last line says
  how many of the files a checker applied to, `--changed` without a changed file says that nothing
  was checked, and a file named in another letter case (macOS) is checked under its real name.
