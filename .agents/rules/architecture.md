---
description: Sans-I/O core vs shell, package layers and which external libraries each zone may import
paths:
  - "src/**"
---
# Architecture rules

Read `docs/architecture.md` once per session before touching `src/`, and the matching sections of
`docs/design/design.md` (section 10 for the internal architecture).

## Core principle
**Functional core, imperative shell** (design section 10.1). The library obeys the rule it imposes
on its users: the code that decides has no I/O, the code that does I/O decides nothing.

## Zones and layers (imports point downwards only - import-linter + `tools/guards`)
```
cli | integrations | testing          shell: entry points, framework glue, user test kit
app                                   shell: App, seal() orchestration, run/query (ADR-0001)
runners | outbox | migrate | codegen  shell: drive the engine, consume the log, schema tooling
drivers                               shell: driver contract + SQLSTATE mapping; drivers.psycopg is the only psycopg importer
sql                                   sans-I/O: compiler, dialects (PostgreSQL first)
core                                  sans-I/O: model, engine, planner, plan, changes, snapshot, schema, expr
```
- **Sans-I/O core** (`platina.core`, `platina.sql`): imports only the standard-library modules
  on the allowlist `CORE_ALLOWED` in `tools/guards/archlint.py` plus `platina` itself (A101) -
  no driver, event loop, thread, clock, randomness, logging, environment, file or network module;
  no `async`/`await` (A105); no `.now()` / `.today()` / `uuid4()` / `uuid7()` ..., `open()`,
  `print()`, `eval()` even through aliases (A106). Time arrives as the `Now` parameter, waiting
  is a `Sleep` command, the jitter's randomness is an engine argument, and new IDs come from an
  injected ID source (ADR-0002). Widening the allowlist is the maintainer's call.
- **Inside the core** a second exhaustive contract orders the subpackages (ADR-0012):
  `model | engine` > `planner | plan` > `changes` > `snapshot` > `schema` > `expr` > `errors`,
  and a `forbidden` contract keeps `model` from importing `planner`. Inside `model`, a second
  `forbidden` contract keeps the modules `fields` delegates to (`kinds`, `messages`, `checks`,
  `comparisons`, `class_access`) from importing `fields` back. The declarations and the
  engine never import each other; lower values hold references (`ColumnRef`, `RelationRef`), never declaration
  objects; `TYPE_CHECKING` imports count. `SealedRegistry` lives in `app`; packages below it
  receive the core parts (the entity map of `schema`, the sealed use-case records of `plan`).
- **Every package has a layer.** The import-linter layers contract is `exhaustive`: a new direct
  child of `platina` breaks it until it is placed (and documented here).
- **Drivers**: only `platina.drivers.psycopg` imports `psycopg` / `psycopg_pool` (A102). Everything
  above talks to the Protocols of `platina.drivers.interface`, split by capability (design section
  10.2, the Ecto lesson), and gets replies as data, never psycopg exceptions (ADR-0013). The
  contract and the SQLSTATE mapping import no psycopg; `import platina` does, through `app`, so
  the free-threaded job installs a system libpq.
- **Schema tooling**: only `platina.migrate` imports `sqlalchemy` / `alembic` (A103); the runtime
  never needs the `platina[migrate]` extra (design section 8.5).
- **Async runtime**: the shell writes against **anyio**; `asyncio` / `trio` / `uvloop` are not
  imported outside `platina.drivers.psycopg` (A104). trio is unsupported (design section 8.6).

## Engine and runners (design section 10.5)
- The engine is a generator that yields frozen Command values and receives Replies. A runner is
  a loop that turns Commands into I/O and nothing else - no retry logic, no decisions.
- `runners/async_.py` and `drivers/psycopg/async_.py` are the sources; their `sync_.py` is
  **generated** (`make sync-gen`, checked by `make check`) and never edited by hand. Sync and async must be semantically identical.
- Commit batches and rollbacks run under a cancellation shield in the runner; the engine yields
  only where cancellation is acceptable.

## Data and metadata
- AST nodes, snapshots, Commands, plans: `frozen=True, slots=True`. Structural equality and hash
  are what make the AST a cache key (design section 10.6).
- A declaration registers nothing: `app` builds an immutable `Registry` from
  `App(modules=[...])` at seal and the core's pure checks take it as an argument (ADR-0014); the
  result is an immutable `SealedRegistry`. No module-level state that a declaration or seal
  writes (free-threaded safety, design section 10.9); a `ContextVar` is per context. The one
  exception is ADR-0002's fallback ID sequence: an `itertools.count()` used only through
  `__next__` (never `n += 1`; the core has no locks).
- Dialect differences are strategies chosen from `DialectCapabilities`, never
  `if dialect == "mysql"` scattered through the core.
- Extension is only through explicitly registered plugins (`ChangesTransformer`,
  `QueryTransformer`, `Observer`); no global signals (design section 10.10).

## Errors
Every Platina exception derives from `PlatinaError` (`platina.core.errors`, re-exported from
`platina`), sits in the hierarchy of design section 10.12 and carries structured fields
(`usecase`, `entity`, `field`, `location`, `hint`, `details`) besides the message - typed,
keyword-only and read-only (ADR-0006). A subclass may add fields and take its own constructor
shape, but the message stays the only item of `args`; pickle and copy go through
`PlatinaError.__reduce__` only, so no subclass defines its own. `errors.py` imports nothing
from `platina`. Lines that restate a subclass's own typed field are built by the class, not
passed in `details`. User domain exceptions propagate unwrapped. The one internal exception
outside the hierarchy is `platina.drivers.interface.SessionUnavailable` (no connection could be
had); it never reaches users - whoever opens the driver or a session maps its fault with
`database_error` (ADR-0013).

## Decisions
The design document's decision record (section 8) and accepted ADRs in `docs/adr/` are binding.
Deviating from either needs an ADR (`write-adr` skill), and the design document is updated in the
same change. A new or changed public name or signature needs at least an entry in
`CHANGELOG.md` and an update of the design document's syntax section.
