# Architecture (current state)

This document describes what exists **now**. The target architecture is
[`design/design.md`](design/design.md) section 10; this file catches up with it package by
package as code lands. Decisions taken after the design document: [`adr/`](adr/).

## Status

The runtime code so far is the exception hierarchy, `platina.core.errors` (design section 10.12,
ADR-0006), the psycopg driver, `platina.drivers` (ADR-0013), and the first declarations of #9:
the field descriptors, the column field specifiers, `@value`, `Entity` and `@event` (design
section 4.2, ADR-0003, ADR-0004), with the snapshot storage of new entities and the read side of
the ID source (ADR-0002).
Everything else is still the
package skeleton below, with one docstring per package that states its contract, so the layer
contracts and guards are enforced from the first line of code.

## Zones and layers

```
cli | integrations | testing          shell   entry points, FastAPI glue, user test kit
app                                   shell   App, seal() orchestration, run/query (ADR-0001)
runners | outbox | migrate | codegen  shell   drive the engine; event log consumers; schema tooling (extra); TypedSQL
drivers                               shell   psycopg 3.3+ (pool, pipeline, COPY, SQLSTATE mapping)
sql                                   sans-I/O  compiler, dialects (PostgreSQL)
core                                  sans-I/O  model, engine, planner, plan, changes, snapshot, schema, expr
```

Imports point downwards only (`|` separates independent siblings). The contract is exhaustive:
every direct child of `platina` must appear in it.

Inside the core a second exhaustive contract orders the subpackages (ADR-0012):

```
model | engine        declarations (fields, specifiers, @value, Entity, @event so far) | the engine
planner | plan        commit planner | load plans, run options
changes               operations, Changes, RowSet, chain; Op built by Column.to / add, the rest declared only so far
snapshot              storage and states, move marks, invocation context; NewRow / LoadedRow and the ID source so far
schema                frozen entity metadata, type mapping; Id so far
expr                  AST, Pred, ColumnRef; the Expr[O] operand marker, the Node base, ColumnRef and Pred (declared) so far
errors                exception hierarchy
```

`engine`, `planner` and `plan` are still empty, so the order binds the code that comes next. A `forbidden`
contract keeps `model` from importing `planner`. `TYPE_CHECKING` imports count. The
`SealedRegistry` lives in `app`; the shell packages below it receive the core parts (the entity
map of `schema`, the sealed use-case records of `plan`). The dialect port's package waits for
#16 (`changes` or lower). Public re-exports live in
`platina/__init__.py`, which belongs to no layer and re-exports only from `core`, `sql` and
`app` (ADR-0001). It re-exports so far the exception hierarchy and `SourceLocation` from
`platina.core.errors`, and `Entity`, `event`, `Col`, `Column`, `Id`, `value`, `column`, `pk`,
`fk`, `parent_fk`, `embedded`, `version_column`, `server_now`, the relations `Rel`, `Owned`,
`Relation`, `OwnedRelation`, `RelColumn` and their specifiers `many_to_one`, `one_to_many`,
`owns_many` from `core` (`__all__`). The change and predicate types (`Op`, `RelOp`, `AddOp`,
`RowSet`, `Changes`, `Pred`) are not exported until they work.

| Package | Zone | Contract |
|---|---|---|
| `platina.core.*` | sans-I/O | Pure and immutable: imports only the standard-library allowlist; no I/O, event loop, clock, randomness or `async`. The engine yields Commands. Time arrives as the `Now` parameter, the jitter's randomness as an engine argument, new IDs from an injected ID source (ADR-0002). |
| `platina.core.errors` | sans-I/O | The exception hierarchy of design section 10.12 (`PlatinaError` and its subclasses, `ModuleBoundaryError` under `SealError`) and `SourceLocation`. The bottom of the core: imports nothing from `platina`. Keyword-only read-only fields, one rendering layout for `str(exc)`, pickle/copy through one `__reduce__` (ADR-0006). `UniqueViolation` and `CheckViolation` fix their SQLSTATE (23505 / 23514, ADR-0013); `ForeignKeyViolation` (ADR-0010) takes 23503 or 23001. The SQLSTATE mapping is `platina.drivers.errors`; raise sites come with later issues. |
| `platina.core.model` | sans-I/O | The declarations (ADR-0012), so far the field, entity and relation side of #9. `entity`: `Entity`, with `dataclass_transform` and the table keywords on the base class and no metaclass (spike 0010); one slot holding a `snapshot` state; class-creation rejections (bases other than `Entity`, reserved names, not exactly one `pk()` or an unknown `generated=`, `__init_subclass__` or copy / pickle hooks defined, generated or internal names as fields, and `declare`'s rules); the keyword constructor, which needs an active ID source; equality and hash (ADR-0003 Decision 4, #76); `UsageError` on reading a column without a value, on any write and on copy / pickle; `ref` / `where` / `stub` / `set` / `delete` and reading a relation on an instance raising `NotImplementedError` (#11 / #83 / #13); relations kept out of the state, so out of equality, hash, `repr` and the constructor. `event`: `@event`, immutable, equal and hashed by fields, unordered; in Phase 1a a field is bare (a default or a field specifier is rejected when the class is decorated), the other rules are `@value`'s; `aggregate=` stored. `declare`: the checks and generated members `@value`, `@event` and `Entity` share. `fields`: `Col[T]`, the descriptor (owner and name from `__set_name__`; class access `Column[O, T]`, instance access through the reader the claiming class installs; writes and deletes raise `UsageError`), `Column` (an `Expr[O]` operand; declared variance, owner covariant and value invariant, spike 0009; immutable and its own `copy` / `deepcopy`, exposes no data, its `ColumnRef` read through `column_ref()`; `.to()`, `.add()` (three self-typed overloads, spike 0011) and `.path()` build `Op`s and path columns and reject at the call what the types cannot see: the primary key, a parent key or `version` written, a field of a `@value` or an `@event` written or incremented (only an entity's row is written), an increment of a key, `version`, a whole embedded value or a nullable or non-numeric column (a `NewType` of `int` included), a path whose receiver is not embedded, is nullable or is itself a path, or whose argument is not a field of its value, a write through a path, an operand as a value), `FieldSpec` and `value_type()`, which resolves a field's type lazily (`annotationlib` `FORWARDREF`, nothing cached), follows a path to the value's field, and raises `UsageError` while the type itself is undefined. `specifiers`: `column`, `pk`, `fk`, `parent_fk`, `embedded`, `version_column` (six per-line pyright suppressions for spike 0001's L1: `T` comes from the annotation), and the relation specifiers typed by their key column, `owns_many` / `one_to_many` (the child entity from the target column) and `many_to_one` (four overloads on `via`: an `Id[T]` key, nullable or not, and an `int` key whose `T` comes from the annotation, two more L1 suppressions). `relations`: `Rel[T]` / `Owned[T]` (declared invariant), the descriptors of relations (owner and name from `__set_name__`; `Entity` claims them; instance reads pending #11; writes and deletes raise `UsageError`), their class access `Relation[O, E]` / `RelColumn[O, T]` (owner covariant, second parameter invariant, declared) and `OwnedRelation[O, E]` (invariant), each holding a `RelationRef` read through `relation_ref()`; `OwnedRelation.add` / `remove` / `update` build `AddOp` / `RelOp` and reject at the call a child that is not an entity of the child class and an `update` operation that is not the child's column operation; `RelationSpec`, the specifier call with its lambdas unevaluated for seal. `declare` also checks each relation against its annotation (the specifier; exactly `list[E]` for a collection and `E` / `E | None` for `many_to_one`, `E` one entity name; an `E` already defined that is not an entity or is `Entity`), and a value or an event declares none. A class access returns itself from `copy` / `deepcopy`. `@value`, `@event` and `Entity` claim fields; `Entity` accepts every specifier and `@value` only `column`; `@event` lists `column` at the type level (so both checkers see the same constructor) and accepts none at run time. `value`: `@value`, with keyword-only construction, equality, hash, ordering, `repr` and immutability generated as closures (no `dataclasses`, no generated code); when the class is decorated it rejects other specifiers, server, plain and unhashable defaults, inherited fields, methods it owns, `__post_init__` and string or quoted annotations (a class's own `__repr__` is kept), and a subclass is rejected when it is defined. |
| `platina.core.schema` | sans-I/O | So far `types`: `Id[E]` (a `UUID`, declared invariant), the `Generated` / `EnumAs` vocabulary of the specifiers, the value-class marker with `is_value_class()` and the entity marker with `is_entity_class()` (which `Column.to()` / `.add()` read). |
| `platina.core.expr` | sans-I/O | So far `operand`: the operand marker `Expr[O]` (declared covariant, no members, not exported; `is_operand()` narrows to `Expr[object]`); `refs.ColumnRef(owner, name, part)`, the form below `model` that names a field, nested for a path into an embedded value, and `refs.RelationRef(owner, name)`, which names a relation; `nodes`: the AST base `Node` and `server_now()` (a node; the database reads the clock); `pred.Pred[O]`, an `Expr[O]`, declared covariant, not yet built. |
| `platina.core.changes` | sans-I/O | So far `types`: `Op[O]` (covariant; a frozen `ref` / `kind` / `value` record with no public constructor, built by `build_op()` for `Column.to()` / `.add()`), `RelOp[O]` / `AddOp[O]` (invariant; a frozen `ref` / `kind` / `item` / `ops` record equal and hashed by identity, with no public constructor, built by `build_rel_op()` for `OwnedRelation`), `RowSet[E]` (invariant) and `Changes`, declared for `Entity`'s signatures and not yet built (#13, #83). |
| `platina.core.snapshot` | sans-I/O | So far `storage` (`UNSET`, the frozen `NewRow` / `LoadedRow` states, `read`) and `ids` (ADR-0002's read side: the active-source `ContextVar`, `installed()`, and the version-8 fallback sequence with `is_fallback_id`). |
| `platina.sql.*` | sans-I/O | Renders SQL from the immutable AST; never connects. |
| `platina.app` | shell | App (configuration, registry), seal orchestration (core checks, then load-plan compilation via `sql`), `run` / `query` (ADR-0001). |
| `platina.drivers` | shell | The driver contract without psycopg (ADR-0013): `interface` - capability-split Protocols (`Session` = pipeline + COPY, `SessionSource`, async twins), the statement shape (`sql` with `%s` / `%%`, `params` always passed), replies `Completed` / `Failed(at)` / `Lost` with `DatabaseFault` (rows that cannot be loaded: `UnreadableRows`, the status kept), `SessionUnavailable`; `errors.database_error(fault, *, usecase)` - the SQLSTATE mapping (23505 `UniqueViolation`, 23514 `CheckViolation`, 23503 / 23001 `ForeignKeyViolation` with a hint, else `DatabaseError`; `Constraint:` / `Table:` lines; the driver exception as `__cause__`). Classifies nothing (retry, commit outcome: the engine). |
| `platina.drivers.psycopg` | shell | The only importer of psycopg / psycopg_pool (A102). `SyncPsycopgDriver` / `AsyncPsycopgDriver`: a pool of autocommit connections without server-side prepared statements (the engine's statements carry `BEGIN` / `COMMIT`) with a per-pool adapters map fixed at construction; `session()` lends a connection with `getconn` / `putconn` and returns it idle, rolled back or closed (an unclean connection - a round trip still active, pipeline mode on - is closed and reported `Lost`); one pipeline round trip per `pipeline()`, COPY outside pipelines. The sync module mirrors the async one by hand until #19 generates it. |
| `platina.runners` | shell | Executes engine Commands. Async runner (anyio) is the source; the sync runner is generated from it. |
| `platina.outbox` | shell | Event log readers, job workers and dispatchers, projection consumers. |
| `platina.migrate` | shell, extra | The only importer of SQLAlchemy / Alembic (`platina[migrate]`). |
| `platina.codegen` | shell | TypedSQL inference, `platina pull`, contract generation. |
| `platina.testing` | shell | User test kit and the dialect compliance suite. |
| `platina.integrations` | shell | Web framework integrations. |
| `platina.cli` | shell | The `platina` command. |

## Enforcement

| What | Where |
|---|---|
| Layer order between packages, and between the core's subpackages (ADR-0012, plus a `forbidden` contract `model -> planner`) | import-linter, `[tool.importlinter]` in `pyproject.toml` |
| External modules and calls per zone (A101-A106; the core imports only `CORE_ALLOWED`) | `tools/guards/archlint.py` |
| Public type surface under pyright and mypy | `tools/typetests.py` over `tests/typing/` |
| Unit tests on free-threaded CPython with the GIL off, each test on several threads (ADR-0002's counter included, with an unsafe control counter that must race; no silent single-thread fallback, no warnings) | `tools/freethreaded.py` (`make test-unit-ft`, CI) |
| A release matches its tag: `vX.Y.Z` / `vX.Y.ZrcN` only and a final release's `CHANGELOG.md` section present (`tools/release.py`); the tagged commit on `main` and the built version equal to the tag (workflow steps) | `.github/workflows/release.yml` (on `v*` tags) |
| Everything else in the design invariants | review (`arch-guardian`, `code-reviewer`, `type-reviewer`) |

## ADRs

| ADR | Status | Shapes |
|---|---|---|
| [0001](adr/0001-assembly-package-and-seal.md) assembly package and seal | Accepted | `platina.app`, the layer contract, where seal's steps live (pure checks in `core/model`, ADR-0012), the executor `outbox` receives, root re-exports (`core`, `sql`, `app` only) |
| [0002](adr/0002-injected-id-source.md) new IDs from an injected source | Accepted | the ID source of entity creation (`Order(...)`) (installed by the engine, never replaced by a nested direct call), the version-8 fallback sequence for direct calls and stubs, guard A106 |
| [0003](adr/0003-entity-base-class.md) entities declared with an `Entity` base class and created with `Order(...)` | Accepted | entity declaration (`class Order(Entity, table=...)`), creation by the keyword constructor (no `new`), `frozen_default=True` (type level); runtime value equality over columns only with a type-plus-primary-key hash (#54); the parent key of an owned child (`parent_fk`, the final name) is not a constructor parameter (#49) and is never re-pointed (`.to()` on it is a `UsageError`, #9); reading a column of a new entity that has no value yet (the `identity` key, a server default, `version`, the parent key of a constructed child) is a plain `UsageError` (#76) |
| [0004](adr/0004-owner-typed-columns-and-embedded-paths.md) columns carry their owner; embedded paths are `Order.total.path(Money.amount)` | Accepted | `Column[Owner, T]` with fixed variance, owner checks by type where the receiver fixes the owner (queries when built, the rest at seal), value-object fields declared `Col[...]`, increments through paths; comparison operands (a value of exactly `T`, a column of the same value type through a separate overload, `Pred[O | O2]`; no `T | Column[O, T]` parameter, #51); null tests `is_null()` / `is_not_null()` on nullable columns only, `== None` typed as a non-predicate, and runtime `UsageError`s for ordering against `None`, enum ordering and embedded comparisons (#9, spike 0008) |
| [0005](adr/0005-hot-rows-under-serializable.md) `lock="for_update"` is not an escape hatch from serialization failures | Accepted | the hot-row text of the design (two kinds of `40001`; REPEATABLE READ + `version` escapes only the read/write-dependency kind; `lock=` counts as "fail early"; 9.2 measured that it does not reduce the failures; `lock=` and the hot-row approach are decided in #64) |
| [0006](adr/0006-exception-fields-and-rendering.md) exception fields are typed keyword-only values; `str(exc)` renders them in a fixed layout | Accepted | `platina.core.errors`: field types (`entity: type[object]`, `usecase`/`field: str`, `SourceLocation`), `details` for extra lines, the rendering order (`Location:`, details, `Fix:`), the pickle/copy guarantee, required `DatabaseError.sqlstate` with the driver exception as `__cause__` |
| [0007](adr/0007-ever-increasing-entity-keys.md) ever-increasing entity keys and SSI false conflicts | Proposed | the default entity key (`pk(generated=...)`, design 4.2) - proposes a random UUID default, to be decided after the measurements of #65, because uuid7 / sequence keys make reads of recent rows and inserts into the same index conflict under SERIALIZABLE (spike 0003) |
| [0008](adr/0008-run-timeout-budget.md) `timeout=` is one budget for the run; `57014` and the deadline raise `RunTimeout` | Accepted | the engine and the runners (#17, #22): the runner holds the deadline and sends the remaining time as `statement_timeout` per round trip before `COMMIT`; the engine turns an expired deadline or a pre-`COMMIT` `57014` into `RunTimeout` (never retried); `Begin` has no timeout; the commit outcome is decided by the failing statement's position; `RunTimeout` directly under `PlatinaError` (#61) |
| [0009](adr/0009-internal-tables-owned-by-the-core.md) the core owns the versioned SQL of the internal tables, in a dedicated schema | Accepted | where the DDL of `run_claim`, `run_result`, the outbox and job tables lives (sans-I/O core, not `platina.migrate`), no DDL at startup, the Alembic operation for `platina[migrate]`, `42P01` / `42703` / `42501` on any internal-table statement mapped to a `DatabaseError` naming the command or the grant; versioned steps as string constants in `platina.sql.dialects.postgresql`; partitioning and keys wait for #72 (#63) |
| [0010](adr/0010-writes-beyond-set.md) writes beyond `.set`: `insert`, `delete`, and owned rows only through their root | Accepted | the write verbs of `platina.core` (#13): `insert(entity, *children)` in the commit batch, `entity.delete()` with engine-issued cascade DELETEs of owned relations, `owns_many` / `Owned[...]` with no `owned=` flag, no write operations on relations that are not owned, the runtime rules for new / loaded / ref snapshots and for direct writes of owned children; seal's ownership checks, one-level ownership and the final names `parent_fk` / `owns_many` / `Owned` (#9); no child moves (`.to()` on a `parent_fk` column is a `UsageError`, #9); the cascade node and its edges in the planner (#15); `ForeignKeyViolation` (#18) |
| [0011](adr/0011-row-set-loads.md) row-set loads and the shape of dependent loads | Accepted | the load plan and seal (#14; the row-set form in #83, Phase 1b): a `Load.after` function returns one ref, a list of refs or a row set (`Entity.where(...)`, `RowSet[E]`); load arguments on the result, `Load.after(fn, missing=...).load(...)` (`LoadAfter[E]`, receiver-fixed like `relation.load`); partial `.where` loads keep constant predicates; seal rejects date / date-time constants in load-declaration predicates and the flat path under `Profile` / `Load` (#59) |
| [0012](adr/0012-layering-inside-the-core.md) layering inside `platina.core` | Accepted | the order of the core's subpackages (second import-linter contract, a `forbidden` one for `model -> planner`): declarations (`platina.core.model`) and `engine` as independent siblings, values in the middle, frozen metadata (`schema`) and the AST (`expr`) below; the registry split (mutable in `model`, entity map in `schema`, `SealedRegistry` in `app`); the dialect port in `changes` or lower, its package fixed by #16 (#9) |
| [0013](adr/0013-psycopg-driver-replies.md) the psycopg driver returns per-statement replies from autocommit sessions | Accepted | `platina.drivers`: the contract without psycopg (A102 narrowed to `platina.drivers.psycopg`), replies `Completed` / `Failed` / `Lost` read by position and `COMMIT` tag, autocommit connections lent with `getconn` / `putconn`, COPY from a compiled statement, `database_error` with the caller's use case and no server `DETAIL`, fixed SQLSTATE on `UniqueViolation` / `CheckViolation`, per-pool adapters, `psycopg[pool]` without libpq and the `binary` dependency group |
