# Platina design document
Translations: [Korean](design-KO.md)

> **Platina**: the old Spanish name for platinum. Just as platinum does not dissolve in acid and does not react, domain code does not react with the DB.
> A document written from the perspective of a backend developer coming from Spring + JPA. It starts from the pain points of existing Python ORMs, sets out a design philosophy, researches the open questions, and reaches decisions.
>
> Written: 2026-11-24 · Status: design finalized (pre-prototype) · Revisions: added composition semantics, internal architecture, test strategy → incorporated 5 external reviews (call and write syntax, dependent loads, identity model, run ID, internal table rule, job pipeline, schema tooling hybrid)

---

## Decision summary

| Area | Decision |
|---|---|
| Form | **Standalone ORM** (query compiler and execution engine implemented in-house). Only DDL, reflection and migrations use SQLAlchemy Core + Alembic, as the optional extra `platina[migrate]` |
| Name | **Platina** (package `platina`, CLI `platina`). Free on PyPI, no library of the same name on GitHub |
| License | **Apache-2.0** |
| Python | **3.14.1 or later** |
| DB | **PostgreSQL first**. MySQL and MariaDB support is planned, timing undecided (some features in reduced mode) |
| Driver | **psycopg 3.3 or later**, the only driver (sync, async, pipeline, COPY, t-string) |
| Load declaration | `Annotated[Order, Load(...)]` + `type` aliases. Dependent loads are also declared (`Load.when` expression / `Load.after` function). No generators → the number of round-trip stages is fixed at seal |
| Validation time | Not at import time but at **seal time** (`app.seal()` at app startup) + CLI `platina check` |
| Default isolation level | Command: **SERIALIZABLE + automatic retry** (escape hatch from SSI's read/write-dependency failures is REPEATABLE READ + version). Query: READ COMMITTED |
| External IO | Forbidden inside use cases. External IO happens only in **process handlers** |
| Composition | Steps only via **`with chain(a, b) as (c, a, b)`**. Rebinding the same names to latest-state views; aliases blocked by move marks. `+` only within a single step |
| Call and write | `app.run(uc.bind(...), options)`. A ref is a placeholder that is an entity at the type level (JPA `getReference`, `.set` not allowed). Entities inherit `Entity`; fields are `Col[T]`, read on the class as `Column[Owner, T]`. Creation via the keyword constructor `Order(...)`; a loaded row is modified with `.set(Order.status.to(...))` and deleted with `.delete()`, a new row is written with `insert(order, *children)`; owned rows only through their root ([ADR-0010](../adr/0010-writes-beyond-set.md)); embedded paths `Order.total.path(Money.amount)` |
| Commit order | Topological sort of the FK and unique key dependency graph + batching |
| Round trips | 1 load batch + 1 commit batch (including writes, COMMIT and the LSN query) |
| Run ID | Every `app.run` has a run ID (caller idempotency key or automatic uuid7). Claimed by INSERT without a lookup → idempotency and commit-outcome resolution (rerun) unified |
| Internal table rule | Internal append-only tables (run ID, outbox, jobs, completion records) are not read inside SERIALIZABLE. INSERT only |
| Projections | **inline** by default. Declare `into` and `key`; the body is field operations only. Inline keys are entity IDs only (date or constant keys need async or an opt-in with a reason); retry-rate metric |
| Identity | Committed? = **run ID**, consumer progress = **xid**, replication = **LSN**, order = **version**. Token = (xid, LSN) |
| Outbox and consumption | **Append-only event log** (xid watermark). Projections are serial consumers (checkpoint and effect in one transaction); `then` and `@process` use a two-tier job pipeline (short lease, unique INSERT fencing, per-aggregate ordering, dead-letter). `@process` returns a description |
| Migrations | Entity registry → SQLAlchemy `MetaData` → Alembic autogenerate (optional extra). Fidelity: partly ([spike 0004](../spikes/0004-alembic-round-trip.md)); Platina adds a rename rewrite (#70) and trigger operations; names and drift check: [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md) |
| Codegen | Type inference against a temporary DB; **generated output is committed** (no DB needed in CI or deployment) |
| Async | Written against the anyio API; backend is asyncio (+uvloop). trio not supported |
| free-threaded | Core is a CI target on 3.14t; official driver support after psycopg ships wheels |
| Codebase | sans-IO core (an engine that yields commands) + thin sync/async runners; boundaries enforced by import-linter |
| Testing | Core without a DB (property-based, exhaustive error injection); DB semantics against real PostgreSQL. No in-memory fake DB |

---

## 0. Background: why build a new one

### Common problems of existing Python ORMs
- **No standard**: there is no spec like JPA, so semantics differ from ORM to ORM (a mix of ORMs with a persistence context and ORMs without one)
- **No transaction or DI integration**: no declarative boundary like `@Transactional`, no propagation attributes
- **Thin surrounding ecosystem** compared to Java: caching, observability, connection pooling, auditing, multi-tenancy
- **Fragmented async ecosystem**: SQLAlchemy (greenlet bridge), Django (delegation to a thread pool), Tortoise (shallow features)
- **Maintenance risk**: many depend on a single core maintainer

### Assessment of SQLAlchemy
The engine (unit of work, identity map, loading strategies) is on par with Hibernate. However:
- Dangerous defaults (`lazy="select"`, `expire_on_commit=True`, autoflush)
- A wide API surface (Core/ORM, 1.x/2.0 coexisting)
- Session and transaction boundaries are pushed onto the user
- async is a sync core + greenlet wrapping
- Type support is half-done; relationship configuration uses many strings
- No batteries for Repository, pagination, auditing, soft delete, etc.
- Error messages are far from where the cause is

### The common root of the problems
N+1, `MissingGreenlet`, expire accidents, blurry layer boundaries, and domain logic that is hard to test without a DB all come down to one thing.

> **Domain code does IO through objects, at unpredictable times.**

---

## 1. Philosophy

> **Domain code must not know that a DB exists.**
> **An ORM does not manage objects. It manages boundaries.**

- Where JPA and SQLAlchemy focused on making IO "transparent", Platina **gathers the places where IO can happen into one place.**
- The goal is not "an ORM where mistakes are hard to make" but **"an ORM where there is no place to make mistakes"**.
- As a result it becomes **an ORM whose default structure is CQRS**. Reads and writes are separate paths from the start, and ChangeSets and events connect them.
- The philosophy is not compromised, but we build a **stairway to the philosophy**.

### Priorities
**Correctness > Explicitness > Progressive convenience > Performance**

These priorities are used in real decisions. Example: making SERIALIZABLE the default isolation level (§8.3) is the result of putting correctness ahead of performance.

---

## 2. Principles

### Three pillars
1. **Declared reads**: a use case declares the data it needs in its signature, and the ORM loads all of it before entering the function. The load plan is fixed and validated at seal time.
2. **Pure domain**: entities are immutable snapshots. Domain functions take snapshots and return a record of changes. Inside the function there is no session and no `await`.
3. **Changes are data**: instead of dirty checking, the ChangeSet is a first-class value. It can be inspected, merged and serialized.

### Detailed principles
- **No implicit IO**: attribute access never hits the DB. Accessing an unloaded relation is an immediate error.
- **Safe defaults**: `lazy="raise"`, no expire, no autoflush, SERIALIZABLE. Anything dangerous is opt-in.
- **The library owns the boundaries**: no session passed around as an argument. Use case = transaction.
- **Only two kinds exist, pure and impure**: use cases (pure) and process handlers (external IO allowed). Nothing in between.
- **Configuration does not change meaning**: no feature where the same code behaves differently depending on an option. If the meaning differs, the name (syntax) differs.
- **Only one way to do it**: per operation - a loaded row is modified with `.set(...)` and deleted with `.delete()`, a new row is written with `insert(...)` ([ADR-0010](../adr/0010-writes-beyond-set.md)), step composition is `chain`, execution is `app.run`/`app.query`. No second syntax for the same thing.
- **Removal over detection**: rather than adding mechanisms that detect mistakes after the fact, remove the structures where mistakes can happen or turn them into type errors.
- **SQL is a first-class citizen**: the ORM does not hide SQL; it makes SQL convenient to write.
- **References instead of strings, codegen instead of runtime**.
- **Built-in observability**: query counts, N+1 suspicion and OpenTelemetry spans by default.
- **Errors point to where the cause is**.
- **Small core, batteries as official plugins**.
- **Progressive adoption**: each step delivers value on its own.
- **Distinguish row changes from domain events**: audit logs from diffs, read models from domain events.

### What we take from other ORMs / what we do not

| Source | Taken | Cautionary example |
|---|---|---|
| JPA / Hibernate | Declarative transactions, `@Version`, value objects, DTO projections, Statistics, schema validation at startup, `getReference` (placeholder ref) | Implicit lazy proxies, OSIV, detached/merge state machine, method-name-based queries |
| EF Core | `AsNoTracking` (read-only mode), Owned types | |
| Prisma | No lazy loading, TypedSQL, shadow DB drift detection | Sidecar query engine, mandatory DB connection during generation |
| TypeORM | Active Record / Data Mapper side by side | String-based relations and QueryBuilder |
| Ecto | Schema is pure data / DB access only through Repo, Changeset, `Ecto.Multi` | |
| jOOQ / Drizzle / sqlc | SQL-friendly DSL, `.sql` → typed function codegen | |
| Rust | Move: an original reference passed to `chain` can no longer be used | |
| SQLAlchemy | `Mapped[T]`-style descriptor annotations (`Col[T]`), Core's DDL and reflection and Alembic (optional extra) | Defaults, session boundaries |
| Spring Modulith | Module boundary verification, inter-module events | |

---

## 3. Features

### 3.1 Command (write) path
- `@usecase`: begin transaction → execute load plan → pure function → commit ChangeSet. From load to commit is one transaction, and there is no external IO in between, so the transaction is short.
- **Load plan**: based on `Annotated` signature declarations, fixed and validated at seal time. Warning for relations that are declared but not used
- **Dependent loads**: `Load.when` (column expression, folded into a subquery, no extra round trip) / `Load.after` (typed pure function, adds one load stage). The function returns one ref, a list of refs (batch-loaded at once) or a row set (`Entity.where(...)`, the rows that match); what is known when the declaration is written (a partial load with a constant predicate, `Load.when`) folds into the stage of the row it continues instead (stage 1 under a parameter's own declaration) ([ADR-0011](../adr/0011-row-set-loads.md)). No generators; the number of round-trip stages is fixed at seal
- **Call**: `app.run(uc.bind(...))`. `bind` has the same signature as the use case, so it is type-checked with ParamSpec alone
- **Recursive loads**: `Load.recursive(...)` → `WITH RECURSIVE` (depth limit required, ends on cycles)
- **ChangeSet**: row-level changes / condition-based changes / chunk streams are all the same type
- **Concurrency control**: SERIALIZABLE by default + automatic retry. `version` is used for optimistic locking across requests (`expected_version`), event ordering, overlap detection within a use case, and coexistence with other ORMs. Changes to owned children bump the root version
- **Run ID**: every run gets an ID, claimed by INSERT without a lookup. A repeated request with the same key gets the stored result; connection loss or failover during COMMIT is handled by rerunning with the same ID
- **2 round trips**: 1 load batch + 1 commit batch (an extra load stage only when there is a `Load.after`)
- **Pessimistic locking**: `Load(..., lock=FOR_UPDATE)` takes the row lock at the load stage. On a hot row it does not avoid the same-row 40001 under SERIALIZABLE; it makes the conflict surface early ("fail early"); spike 0003 (§9.2) measured that it does not reduce the failures, it only moves them to the load statement. Whether `lock=` stays is decided in #64 ([ADR-0005](../adr/0005-hot-rows-under-serializable.md))
- **outbox**: domain events passed to `emit()` are INSERTed in the same transaction. An event only declares `@event(aggregate=...)`; the engine fills in the sequence numbers
- **Retry**: because it is a pure function, rerunning everything is safe. Events are recorded only at commit, so there is no duplicate publishing

### 3.2 Bulk writes

| Kind | Load | Domain rules | Compiled result |
|---|---|---|---|
| Bulk insert | None | Validation at creation | `COPY` / multi-row `INSERT`, automatic FK ordering, chunk streaming |
| Set-based update | None | SQL condition expression | `UPDATE … RETURNING` + outbox CTE, `version` increment |
| Chunked update | Per chunk | Python pure function | `unnest`-based `UPDATE`, per-chunk commit, identification of conflicting rows |

- `COPY` cannot be used in pipeline mode, so the bulk insert path runs outside the pipeline.
- If a set-based update touches a field protected by `@invariant`, it is rejected at seal time (§8.2).

### 3.3 Query (read) path
- TypedSQL: `.sql` file → codegen → typed function
- Ad hoc t-string queries: `t"SELECT … WHERE id = {x}"` → DTO mapping (columns validated at runtime)
- `READ ONLY` transactions without tracking, READ COMMITTED (replica routing possible), not retried ([ADR-0019](../adr/0019-query-path-and-generated-queries.md))
- Results are read-only Rows / DTOs. A `Snapshot` that supports `.set()` can only be obtained through a use case load → **CQRS enforced by types**

### 3.4 CQRS / projections
- `@projection(on=Event, into=Target, key=Event.field, mode="inline" | "async")`, **default inline**. The body only returns field operations on the target row
- The key of an inline projection must be an entity ID field of the event. Derived keys such as dates or constants create hot rows, so run them async or state it explicitly with `allow_hot_key="reason"`. Entity IDs can also be hot, so every run reports which projections it wrote and which of them met a conflict (`Observer`, §10.10)
- **Consistency token**: the commit result returns an opaque token (WAL insert position right after commit + transaction xid). If the read side passes it as `after=token`, a replica is used only if it has caught up to that position; otherwise the primary is used. When reading an async projection, the decision is whether that consumer's watermark has passed the xid
- **Idempotency of async projections**: the consumer checkpoint is written in the same REPEATABLE READ transaction as the projection change, so even non-idempotent updates such as `total = total + amount` are applied exactly once. A poison message is not skipped; the consumer stops and alerts
- Start with logical CQRS reading the same tables, and add separate read models only for the screens that need them

### 3.5 process handlers (the boundary with the outside world)
- `@process(on=PaymentRequested)`: the only place where external IO is allowed. Depending on the result, it **returns the description** of the use case to run, and the dispatcher commits it in one transaction with the job completion record. External calls use an event-based idempotency key provided by the framework
- `then` and `@process` are handled by a two-tier job pipeline: short lease, unique INSERT fencing, per-aggregate ordering, handling by failure kind, and dead-letter (§4.10)
- Flows where "an external result decides the write", such as payment approval, are expressed as `usecase → event → process → usecase`
- Timeout and compensating transaction helpers go into an official plugin (`platina-saga`)

### 3.6 Modular monolith support
- Per-package `Module("billing", exposes=[...])` declaration
- **Entities of other modules cannot be put into load declarations** (validated at seal time)
- `platina contracts` generates import-linter independence contract configuration, enforcing boundaries at the import level too
- Communication between modules only through events or public query paths

### 3.7 Operations and development tools
- Query and round-trip counts measured per unit of work; repeated queries of the same shape give a warning in development / an exception in tests
- OpenTelemetry spans and metrics provided by default
- Development mode: records where entities were loaded and where the unit of work ended
- CLI: `platina check` / `platina gen` / `platina migrate` / `platina pull` / `platina contracts`
  - **`platina check`** (#26) is for CI: it seals the app, looks for generated queries that are out of date (§8.5), and compares the tables of the database with the declarations (§10.9, stage ⑥). A project with `migrations` compares the database of `--dsn` or of libpq's environment variables, which has the migrations applied; any other project only one it is given with `--dsn`, and then accepts what another tool added. `--offline` leaves the database out. Apart from a `SealError`, everything found is reported at once, and the exit status is 1. The role needs `CREATE` on the database, because the declared tables are created in a schema that is rolled back, and the rights on Platina's own tables that `platina internal-schema apply --grant-to` gives.

### 3.8 Official plugins (outside the core)
soft delete, auditing, multi-tenancy, pagination, Pydantic DTO generation, saga helpers

---

## 4. Syntax

> The code below is a design proposal. Names and signatures may change in the prototype. The type surface of §4.2-§4.6 and the misuse list of §11.8 were confirmed under pyright and mypy by the type stub spike ([spike 0001](../spikes/0001-type-surface.md), ADR-0003, ADR-0004), and the parent key of owned children and the comparison operands of §4.2 and §4.7 by [spike 0006](../spikes/0006-parent-fk-and-column-operands.md); the other sections are not yet checked by a type spike.
> Example domain: the `billing` module of an online store (orders, order items, wallets).

### 4.0 Concepts at a glance

| Concept | What it is | Who executes it |
|---|---|---|
| Entity snapshot | Immutable object holding a row at one point in time | — |
| ref (`Order.ref(id)`, `orders.by_number(n)`) | A **placeholder** that looks like an entity at the type level. Means "please load this" (corresponds to JPA `getReference`) | The runner loads it and turns it into a snapshot |
| `Changes` | Description of changes (a value) | The runner commits it |
| `@usecase` | Pure function that takes snapshots and returns `Changes` + load declarations | `app.run(uc.bind(...))` |
| `@step` | Composition-only pure function without load declarations | Only inside `chain` |
| Repository | Holds only **descriptions**: how to find, load profiles, queries, set changes | `app` executes |
| Run ID | ID attached to every `app.run`. The idempotency key given by the caller, or an automatic uuid7 if none | Used by the runner for idempotency and commit-outcome resolution |
| Job | Unit of processing obtained by splitting an event per `then` / `@process` handler | Worker + dispatcher |

Everything is a "description", and execution happens in only one place, `app`. Even `@process` handlers do not run use cases directly; they return a description (§4.10).

### 4.1 App configuration

<!-- skip: next "`replicas=` comes with #34" -->
```python
# shop/app.py
from platina import App, Pool, TxDefaults, Retry, SERIALIZABLE

app = App(
    dsn="postgresql://app@primary/shop",
    replicas=["postgresql://app@replica-1/shop"],   # Query path + consistency token routing
    pool=Pool(min_size=2, max_size=20),
    modules=["shop.billing", "shop.catalog"],       # collect entities, Repositories and usecases per module
    defaults=TxDefaults(
        isolation=SERIALIZABLE,
        retry=Retry(max_attempts=4, base_ms=10, cap_ms=200),
        timeout="5s",                                 # budget for the whole run (ADR-0008)
    ),
)

app.seal()   # validates load plans, module boundaries, invariants, projection keys, DTO mappings and aggregate declarations. Startup aborts on failure
```

- `App` is only configuration and a registry; connections are acquired only inside `run`/`query` calls.
- The same `App` provides both the async (`await app.run(...)`) and sync (`app.run_sync(...)`) APIs. They are separate runners driving the same engine.
- **What a listed name stands for** (#21): a module stands for itself; a package for itself and every module under it, in the order of their names, except `__main__`. `seal()` imports them all. One that cannot be imported is a `SealError` naming it, and a package that holds modules the app should not import (tests) is listed module by module: there is no option to leave some out. A directory without an `__init__.py` is not a module under the package. An entity, a value or a use case of a module nobody listed is not part of the app: a declaration that names it is a `SealError`, running such a use case or writing such an entity a `UsageError`.
- **`seal()` is called once, at startup** (#21): `run` on an app that is not sealed is a `UsageError`, so that a mistake is found when the app starts and not by its first request. A second call gives the same `SealedRegistry`. One from a module that `seal()` is importing is a `SealError`. One from another thread waits at most 60 seconds for the first and is then a `SealError` that names the module being imported.
- **Connections** (#21): `run` and `run_sync` have a pool each, opened by the first run, whose wait for a connection is part of its own budget. `await app.aclose()` closes both and `app.close()` that of `run_sync`; `async with app:` and `with app:` do the same at the end of the block, also when a cancellation ends it. The pool of `run` belongs to the event loop that opened it, and is closed when that loop ends, so the next loop may run the app again. (A loop that is closed without cancelling its tasks, unlike `asyncio.run`, leaves the connections to the garbage collector.) A run in another loop at the same time is a `UsageError`. A run waits at most 30 seconds for a connection, or as long as its budget lasts if that is shorter; the error says why the last attempt to connect failed. A process that was forked opens connections of its own: an app can be sealed, and even used, before a server such as gunicorn forks its workers. A `timeout=` given to `run` goes before the use case's own, and that before `TxDefaults`.
- `replicas=` arrives with the replicas (#34), as does `after=` of a query. Until then every query runs on `dsn`.

### 4.2 Entities, value objects, events

```python
# shop/billing/entities.py
from decimal import Decimal
from datetime import UTC, datetime
from platina import (
    Entity, value, event, Col, Id, Rel, Owned, pk, column, embedded, fk, parent_fk,
    many_to_one, owns_many, version_column, invariant, Check, Index, server_now,
)

@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")

class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk(generated="uuid7")          # default: client-side UUIDv7
    number: Col[str] = column(unique=True, length=20)
    status: Col[OrderStatus] = column(default=OrderStatus.PENDING, enum_as="text")
    paid_with: Col[PaymentMethod | None] = column(default=None)
    paid_at: Col[datetime | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")        # total_amount, total_currency columns
    user_id: Col[Id[User]] = fk(lambda: User)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id,       # owned children (ADR-0010)
                                         order_by=lambda: Item.position)
    version: Col[int] = version_column()
    created_at: Col[datetime] = column(server_default=server_now())

    class Meta:
        indexes = (Index(lambda: (Order.user_id, Order.created_at.desc())),)
        checks = (Check(lambda: Order.total.path(Money.amount) >= Decimal(0)),)   # generated as a DB CHECK constraint

    @invariant(fields=lambda: (Order.status, Order.total))  # invariant checked only in Python
    def paid_requires_total(self) -> bool:
        return self.status is not OrderStatus.PAID or self.total.amount > 0

class Item(Entity, table="items"):                         # an owned child of Order
    id: Col[Id[Item]] = pk(generated="uuid7")
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)   # set by Order.items.add(...), not a constructor parameter
    sku: Col[str] = column(length=40)
    price: Col[Money] = embedded(prefix="price_")
    position: Col[int] = column()

@event(aggregate=lambda: OrderPaid.order_id)               # declares only which aggregate the event belongs to
class OrderPaid:
    order_id: Col[Id[Order]]
    user_id: Col[Id[User]]
    total: Col[Money]
    paid_at: Col[datetime]
    # Sequence numbers (aggregate version, position within the transaction) are filled in by the engine at commit. Never written by hand.
```

- **Entities inherit `Entity`** and pass their table options as class keywords (ADR-0003). A class decorator can make a type checker synthesise a constructor but cannot add members, so `Order.ref`, `Order.where`, `Order.stub`, `order.set` and `order.delete` need the base class (spike 0001). `table=` is required and a non-empty string, `aggregate_root=` a bool, and an entity derives from `Entity` only. A missing or unknown class keyword is Python's `TypeError` and a type error in both checkers; a wrong value, and the cases below, are `UsageError`s when the class is created (maintainer, 2026-11-30):
  - a field or method named `ref`, `where`, `stub`, `set` or `delete`;
  - anything but exactly one `pk()` field, and a `pk(generated=...)` other than `"uuid7"`, `"identity"` or `"projection"` (a read model, §4.10); more than one `version_column()` field (maintainer, 2026-12-01);
  - `column(default=..., server_default=...)` together;
  - a relation whose specifier does not match its annotation (maintainer, 2026-11-30): `Rel[...]` / `Owned[...]` without a relation specifier or with a column specifier, `Col[...]` with a relation specifier, `owns_many` under `Rel[...]` or `one_to_many` / `many_to_one` under `Owned[...]`, a collection relation that is not exactly `Rel[list[E]]` / `Owned[list[E]]` and a `many_to_one` that is not exactly `Rel[E]` / `Rel[E | None]`, where `E` names one entity class (no union, `Annotated`, alias or nested list around it), and an `E` already defined that is not an entity class (`int`, `object`, a value) or is `Entity` itself - only a name defined after the class is left to seal; a quoted or unevaluable type inside `Rel` / `Owned` is rejected as inside `Col` (below);
  - what `@value` also rejects: an annotation that is neither `Col[...]` nor a relation (a `ClassVar` included), string or quoted annotations, a `Col` without an annotation, a plain or unhashable default, `__post_init__` (own or inherited), and a class that defines `__init__`, `__eq__`, `__hash__`, `__setattr__`, `__delattr__`, `__init_subclass__` or `__slots__` (a `__repr__` is kept);
  - a class that defines `__copy__`, `__deepcopy__`, `__reduce__`, `__reduce_ex__`, `__replace__` or `__signature__`, which would bring back what `Entity` refuses (copy and pickle, below), and a field named after a member `Entity` generates or an internal name (`__eq__: Col[int]`, `__platina_state__: Col[int]`);
  - `@value` or `@event` on an entity, and calling `Entity(...)` itself;
  - a `Meta` that is not a class without a base whose attributes, dunder names aside, are `indexes` (a tuple of `Index(lambda: ...)`) and `checks` (a tuple of `Check(lambda: ...)`), and an `@invariant` wrapped in a `staticmethod`, `classmethod`, `property` or `cached_property` (#9 part E3, maintainer 2026-12-01). A `@value` or `@event` class with a `Meta` or an `@invariant` is a `UsageError` when decorated: constraints belong to entities.

  A mixin before `Entity` that does not call `super().__init_subclass__()` skips these checks; the class is then rejected with the "derives from `Entity` only" error when it is first used. Calling `__init__` again on a built entity is a `UsageError`, as for values.
- **Events** (`@event`, #9) are built with the keyword constructor, are immutable, and are equal and hashed by their fields; they have no order. In Phase 1a an event field is bare (`order_id: Col[Id[Order]]`): a default or a field specifier, `column()` included, is a `UsageError` when the class is decorated. The other declaration rules are `@value`'s: `@event` on an entity or applied twice, string or quoted annotations, an annotation that is not `Col[...]` (a relation included: an event has no relations), a generated member, `__post_init__` and an inherited field are rejected when the class is decorated, and a subclass of an event when it is defined. `aggregate=` (`lambda: OrderPaid.order_id`, typed `Callable[[], Column[Any, Any]]`) is stored unevaluated; seal checks it (maintainer, 2026-11-30).
- **Every field is declared as `Col[T]`.** With a plain annotation (`status: OrderStatus = column(...)`), the type checker also sees class access (`Order.status`) as `OrderStatus`. For it to appear as `Column[Order, OrderStatus]` on the class (the column knows the class that declares it) and `OrderStatus` on the instance, the annotation itself must be a descriptor type. This is the same reason SQLAlchemy 2.0 uses `Mapped[T]`. Event fields and value-object fields are the same (`OrderPaid.user_id` in projection keys, `Money.amount` in embedded paths, ADR-0004).
- **Value objects** (`@value`, #9) are built with the keyword constructor (`Money(amount=Decimal("1000"))`), are immutable, and are equal and ordered by their fields in declaration order (ADR-0003 Decision 5). A field without a specifier is a plain column, and `column(default=...)` gives a default. These are `UsageError`s when the class is decorated: an annotation that is not `Col[...]` (a `ClassVar` included, and a relation: a value has no relations), the other specifiers, a server default, `unique=True` (which rows may not share a value is a rule of a table), a plain `= default`, an unhashable default (every value would share it), a field inherited from a base, a quoted type inside `Col` (`Col["Later"]`, `Col[Annotated["Later", 7]]`: a quoted name is never evaluated; the metadata of `Annotated` and the values of `Literal` are not types, so `Col[Annotated[int, "x"]]` and `Col[Literal["a", "b"]]` are declared; the check sees only what Python evaluated when the class was created, so a quote inside the arguments of a generic defined later or inside a `type` alias is a residual gap, §8.2), a `Col[...]` Python could not evaluate even in part when the class was created (`Col[Annotated[Later, 7] | None]` with `Later` defined later comes back as one forward reference; the error names `Later`, and `Col[Annotated[Later | None, 7]]` is declared), a member that `@value` generates (`__init__`, `__eq__`, ordering, `__setattr__`, `__slots__`, ...), and `__post_init__`, its own or inherited, which `@value` never calls (a value has no validation hook, [ADR-0016](../adr/0016-when-an-invariant-runs.md)). A `__repr__` the class defines is kept. In Phase 1a a value class cannot be subclassed, and a module with `from __future__ import annotations` is rejected: its annotations are strings the core cannot evaluate (maintainer, 2026-11-30).
- **Snapshots are immutable.** `order.status = PAID` is an error; writes happen only through `.set(...)`, `insert(...)` and `.delete()` (§4.4). Collection fields are a read-only `Sequence[Item]` on the instance.
- **Creation is the keyword constructor**: `Order(number="A-1", total=..., user_id=...)`, the same as events and values. A missing required field is a type error in both checkers; generated keys, `version_column()`, server defaults, relations and the parent key of an owned child are not parameters (§8.2 "Creation syntax", ADR-0003).
- **The parent sets the key of an owned child.** The child declares it with `parent_fk(lambda: Order)`, so `Item(sku=..., price=..., position=...)` takes no `order_id` and the parent supplies it through `Order.items.add(item)`; passing it is a type error in both checkers, so a new child cannot be created with another parent's key. A child of a relation that is not owned declares its key with `fk` and passes it to the constructor like any other column (#49, [spike 0006](../spikes/0006-parent-fk-and-column-operands.md)). Owned children of a new root are added in `insert(t, Transfer.legs.add(...))`, and a relation that is not owned has no `add` (§4.4, [ADR-0010](../adr/0010-writes-beyond-set.md)). Seal checks `owns_many`, `parent_fk` and `aggregate_root=True` against each other ([ADR-0010](../adr/0010-writes-beyond-set.md)): both declarations stay, because the child's constructor needs its own field specifier and the root's operations need the `Owned[...]` annotation. `parent_fk`, `owns_many` and `Owned` are the final names (#9). **A child never moves to another parent** (#9): `.to()` on a `parent_fk` column is a `UsageError` at the call, which covers every path that would re-point it - a child update (`Order.items.update(item, Item.order_id.to(...))`), a set change and `item.set(...)` (spike 0006 O9) - and `add` of a loaded child is a `UsageError` too ([ADR-0010](../adr/0010-writes-beyond-set.md)); a child that belongs elsewhere is removed and a new one added. **The constructed child never shows the key** (#76): `Order.items.add(item)` holds the child, and the receiver of `order.set(...)` or `insert(t, ...)` supplies the key when the change is built, so the key is on the snapshots built from the change (`r.inserted(Item)`, the view of a later `chain` step, a later load), never on `item` (`add` does not change the object either). Reading `item.order_id` on the constructed child is a `UsageError` whose hint names the parent's id (`order.id`), which is always in scope.
- **Equality** (#54): two snapshots are equal when they are of the same entity type and all their column values are equal (embedded values included); relations and what is loaded are not compared. A column that has no value yet (a server default, `version` or an `identity` key of a new entity, the parent key of a constructed owned child) is equal only when it has no value on both sides. The hash is the entity type plus the primary key. `==` and `hash()` on a ref raise `UnloadedReference` (ADR-0003 Decision 4). The parent key of an owned child the caller constructed is such a column too, with no exception (#76): a constructed child and the snapshot later built for its row are not equal, so same-row checks compare ids. The parent key is never part of the primary key, so the hash is not affected.
- **A column without a value cannot be read** (#76): reading a column of a new entity that has no value yet - its `identity` key before commit, a server default, `version`, the parent key of an owned child the caller constructed - is a plain `UsageError` naming the entity and the field. `version` too starts without a value. `==` does not raise (the rule above), `repr()` shows the column as unset, and an event or `returning(...)` built from such a column is an explicit read that raises at that line.
- **`owns_many(...)`** (annotation `Owned[list[Item]]`) declares children that belong to the aggregate. When a child changes, the root's `version` is bumped as well (JPA `OPTIMISTIC_FORCE_INCREMENT`). So when an edit screen handles an order and its items together, a change to only the items is still caught by the optimistic lock across requests (§4.6). The rows of an owned relation are written only through the root, and deleting the root deletes them (§4.4). Ordinary FK children (e.g. comments on a post) are declared `Rel[list[...]]` with `one_to_many(...)`: they do not touch the root, have no write operations on the relation and are written directly (`insert(Comment(post_id=...))`). There is no `owned=` flag: the behaviour differs, so the name differs ([ADR-0010](../adr/0010-writes-beyond-set.md)). Decided in [ADR-0010](../adr/0010-writes-beyond-set.md): ownership is one level deep - only an `aggregate_root=True` class declares `owns_many`, so an owned child owns nothing itself.
- **Relations on the class and on the instance** (#9): `Order.items` is an `OwnedRelation[Order, Item]`, `Post.comments` a read-only `Relation[Post, Comment]` and `Order.user` a `RelColumn[Order, User]`; on the instance a collection is a read-only `Sequence[E]` and a single relation its `T`. The relation specifiers are typed by their key column: `owns_many(lambda: Item.order_id, ...)` and `one_to_many(...)` take the child entity from the column, `many_to_one(via=...)` the target from an `Id[T]` key (§8.2). Relations are not constructor parameters - passing one is a type error and a `TypeError` - and are not part of `==`, `hash()` or `repr()`. The class access is immutable: `copy` and `deepcopy` give the same object. **Reading one on an instance** (#11) gives what was loaded and never loads: a relation the use case did not declare is `RelationNotLoaded`, a ref `UnloadedReference`. A new entity has no loaded relations, so reading one there is a plain `UsageError` - not an empty list, which would be wrong for a root whose children are in the same `insert(...)`.
- **Client-generated IDs are the default.** Thanks to Python 3.14's `uuid.uuid7()`, the ID of a new entity is known inside the pure function. `generated="identity"` is also supported, but in that case the ID is only available from the commit result (`result.created(Tick)`). The core never calls `uuid7()` itself: `Order(...)` takes the ID from the source the engine installs for the invocation; direct calls in tests and `Order.stub()` use a deterministic fallback sequence, and `Order(...)` outside any use case or step is a `UsageError` (ADR-0002) - for an `identity`-key entity too, since what counts is whether an invocation is active (maintainer, 2026-11-30). The key is stored as a plain `UUID`, as a loaded row's is; `Id[E]` brands it at the type level only. Under SERIALIZABLE an ever-increasing key (uuid7, identity) makes commands that read recent rows of a table (including a child's foreign-key check of a new parent) and insert into it conflict; [ADR-0007](../adr/0007-ever-increasing-entity-keys.md) (Proposed) proposes a random default.
- Places that refer to other classes are evaluated late with a `lambda`. String references are not used.
- Instances for tests: `Order.stub(...)` (#11), a loaded snapshot. **A stub invents no values.** Only a `uuid7` key, the UUID of a foreign key that is never NULL (both from the fallback sequence), declared defaults and the keys a relation fixes (`Order.stub(user=user)` sets `user_id`; the children of a collection, owned or not, carry the key of the stub they are given to) are filled in. A key the test gave is never replaced: one that contradicts its relation is a `UsageError`, and so is the same row twice in a collection. A child whose key is filled in this way is a new object, and the stub that was passed in stays as it was: a test reads the child from its parent (`order.items[0]`). Reading any other column that was not given is a `UsageError` saying to pass it, so a test never passes on a value nobody chose; a relation that was not given is `RelationNotLoaded`. Names and values are checked when the stub is built (the keywords are not type-checked, #50).

### 4.3 Repository: how to find, load profiles, queries, set changes

**A Repository does not do IO either.** It only describes queries and changes; `app` executes them.

```python
# shop/billing/repos.py
from platina import Repository, Profile, Finder, query, dto, select, Select, count, Changes

@dto
class OrderSummary:
    id: Id[Order]
    number: str
    total: Decimal
    item_count: int

class OrderRepo(Repository[Order]):
    # 1) How to find: calling it returns a typed ref (placeholder)
    by_number = Finder(Order.number)            # orders.by_number("A-1") -> Order (Finder[Order, str])

    # 2) Load profiles: named EntityGraphs
    payable = Profile(Order.items, Order.user)
    with_item_count = Profile(Order.items.count())
    # for_update = Profile(Order.items, lock="for_update")   row lock at the load stage: fails early, does not avoid 40001 (ADR-0005); not built: #64 decides whether it stays

    # 3) Queries: Query path only, results are DTOs (read-only)
    @query
    def summaries(self, user_id: Id[User], limit: int = 20) -> Select[OrderSummary]:
        return (
            select(OrderSummary,
                   id=Order.id, number=Order.number,
                   total=Order.total.path(Money.amount), item_count=count(Item.id))
            .join(Order.items, outer=True)
            .where(Order.user_id == user_id)
            .group_by(Order.id)
            .order_by(Order.created_at.desc())
            .limit(limit)
        )

class WalletRepo(Repository[Wallet]):
    by_user = Finder(Wallet.user_id)            # wallets.by_user(uid) -> Wallet; user_id is fk(..., unique=True)

orders, wallets = OrderRepo(), WalletRepo()
```

<!-- skip: next "`.set(...)` of a row set comes with #33" -->
```python
class OrderRepo(Repository[Order]):
    # 4) Set change factory: a pure function that only returns Changes
    def expire_older_than(self, cutoff: datetime) -> Changes:
        return (
            Order.where(Order.status == OrderStatus.PENDING, Order.created_at < cutoff)
                 .set(Order.status.to(OrderStatus.EXPIRED))
                 .emit_each(OrderExpired, order_id=Order.id)   # event sequence numbers filled via RETURNING
        )
```

- **A ref is a placeholder.** `Order.ref(id)` and `orders.by_number("A-1")` are `Order` at the type level, but in reality they are a mark meaning "please load this row". Reading a field of a ref on the calling side, or **calling `.set` or `.delete()` on a ref**, is an immediate `UnloadedReference` error. `.set` is blocked because it would be a write that skips the load and the `@invariant` checks. To write without loading, state it explicitly as a set change `Order.where(Order.id == x).set(...)` (it gets invariant checks at seal).
- **`Order.where(pred, *preds)` is a `RowSet[Order]`**: the rows of `Order` that match, with `.set(...)` (a set change) and `.delete()`; it is not a `Changes`, so it cannot be returned or added with `+` by itself. At least one predicate is required: `Order.where()` is a type error in both checkers, and an unpacked list that turns out empty at run time (`Order.where(*preds)`) is a `UsageError` (spike 0007; [ADR-0010](../adr/0010-writes-beyond-set.md)). Only `Entity.where` changes; a relation's `.where(...)` (partial loads, §4.7) and a query's `where` do not. A row set is also a load: a `Load.after` function returns one to load the rows that match (§4.7, [ADR-0011](../adr/0011-row-set-loads.md)). That part is built (#83); `.set(...)` and `.delete()` on it come with #33. A row set is a value: equal and hashed by its entity and its predicates in the order written, so a test compares what a function returned with `==`; it has no truth value, and a predicate over a column of another entity is a `UsageError` (the types reject it first).
- **Predicates** (#9): a column compared with `==`, `!=`, `<`, `<=`, `>` or `>=` against a value of exactly its type, or against a column of the same value type; `Order.paid_at.is_null()` / `.is_not_null()` on a nullable column; `Order.status.in_(PAID, SHIPPED)`, which takes at least one value by type, so a list is starred (`Order.sku.in_(*skus)`) - an unpacking that turns out empty at run time is a predicate that is always false (maintainer, 2026-12-01). A `bool` column is tested with `==` (`Order.active == True`, which needs `# noqa: E712` under ruff). Neither a predicate nor a column has a truth value: `if Order.active:`, `not Order.active` and `pred1 and pred2` raise `UsageError`. The rules where the types cannot reach are §8.2's.
- **Optimistic locking across requests**: if you pass `Order.ref(id, expected_version=v)`, a different loaded version raises `VersionMismatch`. This is the pattern of sending the version received when opening an edit screen along with the save request (HTTP `If-Match`).
- Finder arguments are checked against the column type, at the call too. There are no keyword strings. A Finder of `Repository[Order]` must be built on a column of `Order`; another entity's column is a type error where the Finder is read (ADR-0004) and a `UsageError` when the class is created (#11). A repository names exactly one entity, `Repository[Order]`; the error of a ref names the ref's column, never its value. The class takes any single column of the entity; seal checks that it is the primary key or declared `unique=True`, so that the Finder finds one row (#14). `fk(...)` takes `unique=True` too, for a wallet per user.
- **A query may reference only the entities it selects from or joins.** A column of any other entity is rejected when the query description is built. This is not checked by types: in a call that receives columns of several entities, pyright and mypy infer the owner differently (ADR-0004); whether seal can also catch it is open (#52).
- **What a `@query` returns** (#24, [ADR-0019](../adr/0019-query-path-and-generated-queries.md)): a `Select[Dto]` or a `Query[Dto]`. `@dto` makes the class of the rows, a frozen keyword-only dataclass. `select(Dto, field=column, ...)` names every field; `join` takes a relation, so the condition is the declared one, and a later `join` can start from an entity already joined. Each entity is read once per query, and `count(...)` is the only aggregate: the rest is SQL (§4.9). A type that does not fit its field, a column that is not grouped, and a field without `None` for a column behind an outer join are `UsageError`s when the description is built.
- **Repository is optional.** Start by writing `Load(...)` directly in the use case signature, and move it to a `Profile` once the same load repeats.
- **Module boundary**: a Repository handles only the entities of its own module. Only queries published with `Module("billing", exposes=[orders.summaries])` can be used from other modules.

### 4.4 Write syntax: `.set`, `insert` and `.delete()`

> Decided by the maintainer on #57 and #60 and in [ADR-0010](../adr/0010-writes-beyond-set.md) (accepted 2026-11-26).

| Operation | Meaning | Generated SQL |
|---|---|---|
| `Order.status.to(v)` | Assign a value (`v` checked against `T` of `Column[Order, T]`); the primary key, a parent key and `version` are `UsageError`s at the call, and so is a field of a `@value` or an `@event`: only an entity's row is written (#9) | `SET status = $1` |
| `Product.stock.add(n)` | DB-side increment of a column whose value type is exactly `int`, `float` or `Decimal`; any other column is a type error, and a primary, foreign or parent key, `version`, a nullable number or a field of a `@value` or an `@event` is a `UsageError` at the call (#9, §8.2) | `SET stock = stock + $1` |
| `Wallet.balance.path(Money.amount).add(n)` | DB-side increment/decrement of a part of an embedded value (does not read the current value; concurrent writers of the same row still conflict with 40001, ADR-0005) | `SET balance_amount = balance_amount + $1` |
| `Order.items.add(item)` | Add a new child to an owned relation; the parent sets the child's `parent_fk` key (§4.2) | `INSERT` + root version increment |
| `Order.items.remove(item)` | Delete a loaded child of an owned relation | `DELETE` + root version increment |
| `Order.items.update(item, Item.price.to(p))` | Update a loaded child of an owned relation; column operations only (ownership is one level deep) | `UPDATE` + root version increment |
| `insert(payment)` | Insert one new row; its column values come from the constructor | `INSERT` |
| `insert(t, Transfer.legs.add(leg), ...)` | Insert a new root with its owned children (only `add`) | `INSERT` of the root, then of the children |
| `order.delete()` | Delete a loaded row; for a root also every row of its owned relations (loaded or not) | one engine-issued statement deleting the owned relations by the root key and the root (§10.7) |

<!-- skip: next "the set changes come with #33; tests/market and tests/venue run the rest" -->
```python
order.set(Order.status.to(OrderStatus.PAID), Order.paid_at.to(now))   # a loaded row
Order.where(...).set(Order.status.to(OrderStatus.EXPIRED))             # set change, same operations
insert(Payment(order_id=order.id, amount=order.total))                 # a new row that is not owned
t = Transfer(amount=amount)
insert(t, Transfer.legs.add(Leg(account_id=src.id, side=LegSide.CREDIT, amount=amount)),
          Transfer.legs.add(Leg(account_id=dst.id, side=LegSide.DEBIT, amount=amount)))
src.delete()                                                           # the order, its items and its tickets
user.set(User.addresses.add(Address(line1=..., city=...)), User.addresses.update(old, Address.city.to(city)),
         User.addresses.remove(gone), User.default_address_id.to(new_default.id))   # use case 9: owned children of a loaded root, one .set
```

- **One verb per operation.** `.set` modifies a loaded snapshot (column operations, and the relation operations of its owned relations); `insert` writes a new row; `.delete()` deletes a loaded row. Creating, modifying and deleting are different operations (ADR-0003). `insert_all` is the bulk path, a different operation (§4.8).
- **Owned rows only through their root.** The rows of an `owns_many` relation are written with `Order.items.add / update / remove`, which bump the root's `version`. Every other row is written directly: `insert(Payment(...))`, `payment.set(...)`, `payment.delete()`. A relation that is not owned has no write operations; `Order.payments.add(...)` is a type error in both checkers (spike 0007). `Order.items.add / remove / update` given something that is not an entity of the child class, and `update` given an operation that is not a column operation of the child class, are `UsageError`s at the call for a caller the types did not stop (#9, maintainer 2026-11-30); `update(item)` without operations is valid. A direct write of an owned child - `item.set(...)`, `item.delete()`, `insert(Item(...))` - is a `UsageError` at that call, naming the root operation to use. A child's parent key is never written: `.to()` on a `parent_fk` column is a `UsageError` when the operation is built (§4.2, #9).
- **New, loaded and ref** share one type, so their misuse is a runtime rule, checked at the call: `.set` on a new entity is a `UsageError` (its values go in the constructor, its owned children in `insert`); `.set` and `.delete()` on a ref raise `UnloadedReference`; an entity created in a step and never inserted is a `UsageError` when the step returns. The core builds a relation operation before it knows the receiving row, so a misuse of a child fails at the `.set` or `insert` that takes the operation, not when `Order.items.add(...)` builds it (#13). `.delete()` on a new entity, `insert` of a loaded snapshot or a stub, `add` of a loaded snapshot, `update` / `remove` of a new entity or of a child of another root, and reading a column of a new entity that has no value yet (the `identity` key before commit, a server default, `version`, the parent key of an owned child the caller constructed; §4.2, #76) are `UsageError`s; `insert`, `add`, `update` or `remove` of a ref raises `UnloadedReference`; an empty `.set()` or an `update(item)` without operations changes nothing and bumps no `version`. Owned children of a root with an `identity` key are rejected in Phase 1a, since a new root's children would need its key from `RETURNING` (a `SealError` for an `identity`-key class that declares `owns_many`). The full table is ADR-0010's.
- **Delete.** `order.delete()` deletes the root and every row of its owned relations, whether or not the use case loaded them; rows that are not owned are not touched, so one that still references a deleted row fails the commit with `ForeignKeyViolation` (§10.12) - delete or re-point it first in the same use case. The engine issues the DELETEs (no `ON DELETE CASCADE`). One statement per deleted-root table deletes every owned relation and the root, `WITH c1 AS (DELETE FROM items WHERE order_id = ANY($1)), ... DELETE FROM orders WHERE id = ANY($1)`, so a root's FK into its own owned table (`User.default_address_id`) and FKs between owned tables need no order (NO ACTION FKs are checked after the whole statement; PostgreSQL 18), and it runs after every change that removes a reference into the aggregate (§10.7). `expected_version` is checked at the load, as for every write; the DELETE, like the UPDATE, is by primary key. A concurrent `add` to the deleted root is a retried `40001` under SERIALIZABLE and REPEATABLE READ alike (the `add` bumps the root's `version`); only writers outside Platina that skip the bump or run READ COMMITTED can turn that race into a `ForeignKeyViolation`. A concurrent insert of a row that is not owned (`insert(Payment(order_id=...))`, which bumps no `version`) gives the delete a `ForeignKeyViolation` when it commits first, at either level, and gets a `40001` itself when the delete goes first; the `ForeignKeyViolation` is not retried, since a retry would find the committed row again. A delete and a `.set` of one snapshot in one step are `ConflictingWrites`; in `chain`, a `.set` in an earlier step and a `.delete()` in a later one leave a delete. The set-level `Order.where(...).delete()` never skips the aggregate rule silently; how it keeps it is #33's. Events of a deleted aggregate are #23's.
- **Collecting operations.** A relation operation (`RelOp[Order]`) is not a column operation (`Op[Order]`), so a set change rejects it by type. A list that collects both for one `.set` is `list[Op[Order] | RelOp[Order]]`, written `list[SetOp[Order]]` with the public alias `SetOp[O]` (#13; it is what `.set` takes, and `insert` and `.delete()` are writes too, so the working name `Write` said more than it covers).
- Field names are attribute references, so a typo is a type error, and value types are checked too. An operation also carries the entity it belongs to: `order.set(Wallet.balance.to(m))`, an operation of another entity inside `Order.where(...)` or `Order.items.update(item, ...)`, and a child of the wrong type are type errors (ADR-0004).
- Within a single step, changes are collected with `+`: `order.set(...) + wallet.set(...) + emit(...)`. A function sees only one snapshot, so there is no room to read stale values. Writing the same field twice is `ConflictingWrites`. `+` combines what it can, in either order: two `.set` of one row that write different columns are one write, an embedded value and one of its parts are the same field, and the operations on one row's children join the row's. `Changes()` changes nothing (the start of a loop), and a `Changes` that is not returned has no effect. `emit(event)` takes an instance of an `@event` class; events keep the order of the `+` (#13).
- **Embedded paths** are written `Order.total.path(Money.amount)` (`Column[Order, Decimal]`); a field of another class is a type error. A part of a value object is incremented through its path, `Wallet.balance.path(Money.amount).add(n)`; the whole value is written with `Order.total.to(Money(...))`. `Order.total.amount` cannot be typed by a generic column, and a second increment syntax on the value object was rejected (ADR-0004). `path()` also checks at the call that its receiver is an `embedded(...)` field and its argument a field of that value class (`UsageError`); a path goes one field deep, so a path column has no `path`. In Phase 1a a part is not assigned: `Order.total.path(Money.amount).to(x)` is a `UsageError` at the call whose hint is the whole-value write (maintainer, 2026-11-30; #33 revisits it).
- **A value is never an operand.** A column, a path or a predicate given to `.to()` or `.add()` is a `UsageError` at the call: a column is never written from another column (ADR-0004).

### 4.5 Use cases: signature and call

```python
# shop/billing/usecases.py
from typing import Annotated
from platina import usecase, step, Load, Now, INJECTED, Changes, emit

type PayableOrder = Annotated[Order, orders.payable]          # reuse a Repository profile
type ChargeableWallet = Annotated[Wallet, Load()]             # load only the root

@usecase
def pay(order: PayableOrder, wallet: ChargeableWallet, now: Now = INJECTED) -> Changes:
    if order.status is not OrderStatus.PENDING:
        raise AlreadyPaid(order.id)
    if wallet.balance < order.total:
        raise InsufficientBalance(wallet.id)
    return (
        order.set(Order.status.to(OrderStatus.PAID), Order.paid_at.to(now))
        + wallet.set(Wallet.balance.path(Money.amount).add(-order.total.amount))
        + emit(OrderPaid(order_id=order.id, user_id=order.user_id, total=order.total, paid_at=now))
    )
```

**Call: separate description (`bind`) from execution (`app.run`)**

```python
result = await app.run(
    pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(user.id)),
    idempotency_key=request_id,        # run options go to run, not bind. Automatic uuid7 if absent
)
result.run_id           # run ID
result.token            # consistency token (xid, LSN)
result.created(Tick)    # the keys the database made for the new rows of an identity-key entity
result.events           # committed domain events
result.value            # value returned via Changes.returning(v)
result.already_done     # a run with this ID had committed before; this one changed nothing
```

- **`Load()` loads the row without its relations.** A parameter whose type is only the entity, `wallet: Wallet`, means the same; a `@step` takes that form, since it loads nothing.
- **Type checking works with ParamSpec alone.** `bind(*args: P.args, **kwargs: P.kwargs)` of `Usecase[P]` has the same signature as `pay`. A ref is an entity at the type level, and parameters injected by the runner (`Now`, `Actor`, `RequestId`) have the default `INJECTED`, so they are left out of `bind` (and may not be passed to it).
- **One marker for every parameter the runner fills** (#48): an injected type (`Now`, `Actor`, `RequestId`) or a dependent load (`Load.when`, `Load.after`, §4.7). Seal checks the default against the declaration both ways: such a parameter without `= INJECTED`, and `= INJECTED` on any other parameter, are `SealError`s that show the fix. `bind` rejects a runner-filled parameter passed explicitly with a `UsageError`: the runner supplies it fresh on every attempt, and a bound value would silently be the same on every retry (tests fix the clock with the test kit, §11.11). A direct call (§4.12) passes every parameter; one that leaves a runner-filled parameter out fails at once with a `UsageError` naming it, instead of handing the `INJECTED` sentinel to the function body. Because these parameters have a default, Python requires them to come after the parameters the caller binds, or to be keyword-only. A default is the only way to make a parameter omittable in `bind` under both checkers: `ParamSpec` cannot drop a parameter (PEP 612).
- **What `bind` and a direct call check** (#94): `bind` gives a `Bound`, immutable data holding the use case's registry name and the arguments by parameter name, declared defaults included; its `repr` shows the names of the arguments and never their values. An entity given to `bind` is a ref: a loaded snapshot or a new entity, also one in a list, a tuple, a set or a `dict`, is a `UsageError`, because the run loads its rows in its own transaction. The registry name is the module and the qualified name (`shop.billing.usecases.pay`), the string every error carries as `usecase`. A use case names all its parameters (`*args` / `**kwargs` are a `UsageError` when it is declared), and a coroutine, a generator, a class or a function of a class cannot be decorated. Seal also refuses a parameter without an annotation, an injected type inside another one (`Now | None`, `list[Now]`), two use cases of one name, and a declared class - an entity, a value, an event, the `E` of an `Id[E]` - that is not part of the app (ADR-0014).
- Run options (`idempotency_key`, `after`, `timeout`) are keywords of `app.run`, so they do not mix with the signature of `bind`.
- **What a use case gives its caller besides the changes** is said once, on the result of the step: `return insert(order).returning(order.id)`. The value is any object and arrives as `result.value` (typed `object`, spike 0002 X9); two values in one step are `ConflictingWrites`. In a `chain`, `c.run(step, ...)` gives the value of that step, and the step that chains returns its own. A direct call has it as `StepResult.value`.
- **`result.created(Tick)`** gives the keys of an entity with `pk(generated="identity")`, in no particular order; for any other entity it is a `UsageError`, since the use case knows a client-generated ID. With an idempotency key they are part of the stored result, which the commit batch puts together in the database: each insert keeps the keys it made in a setting that ends with the transaction, and the insert of the result reads them, so there are still two round trips. When the connection is lost before the keys arrive and the run turns out to have committed, `created` raises a `DatabaseError`; the result itself is returned.
- Injected values are supplied fresh for each attempt. On retry, `Now` is refreshed too.
- In a run where the caller provided an idempotency key, the value of `Changes.returning(v)` is stored, so it must be a plain value - a number, text, a `UUID`, a date or time, `bytes`, or a list, tuple or dict of them; a repeated request gets an equal value of the same type (a `datetime` keeps its offset, not the name of its zone), and anything else is a `UsageError` before the commit - and the bound arguments are fingerprinted (§4.6), so each must have a canonical serialization: `app.run` with a caller key and an argument that has none raises `UsageError`. Runs with an automatic ID do not store the value or a fingerprint, so they have no such requirement.

### 4.6 Transaction management

**Principle: one `app.run()` = one transaction.** There is no transaction API inside a use case.

#### Options

```python
@usecase(
    isolation=SERIALIZABLE,          # default. Escape hatch is REPEATABLE_READ (see below)
    retry=Retry(max_attempts=4, on_unique=False),
    timeout="2s",                    # one budget for the whole run: every attempt, round trip and backoff (ADR-0008)
)
def pay(order: PayableOrder, wallet: ChargeableWallet, now: Now = INJECTED) -> Changes: ...
```

- An option that is not written takes the app's default (`TxDefaults`, §4.1). `isolation=` takes `SERIALIZABLE` or `REPEATABLE_READ`, the two members of `Isolation`; `Retry(max_attempts=4, on_unique=False, base_ms=10, cap_ms=200)` is keyword-only, `max_attempts=1` runs once, and `cap_ms` is at least `base_ms`; `timeout=` is a number and a unit, `ms`, `s` or `min`, of at least 1 ms. Any other value is a `UsageError` when the use case is declared (#94).
- **The escape hatch is REPEATABLE READ + `version`, not READ COMMITTED** - an escape from SSI's read/write-dependency failures only, not from the same-row 40001 on a hot row ([ADR-0005](../adr/0005-hot-rows-under-serializable.md)). Under READ COMMITTED each statement of the load plan has a different snapshot, which breaks the premise that "the loaded snapshots show a single point in time". REPEATABLE READ guarantees a single snapshot but **does not prevent write skew.**

#### Execution order: 2 round trips

```
attempt 1..N:
  [round trip 1] BEGIN ISOLATION LEVEL SERIALIZABLE; set_config('statement_timeout', <remaining budget>, true)
           INSERT INTO run_claim(id) VALUES ($run_id)      ← claim the run ID. INSERT without a lookup
           load plan stage 1
  (if there is a Load.after: [round trip 1+k] load stage k — number of stages fixed at seal)
  execute usecase (pure function)        ← domain exception → ROLLBACK, propagated as is
  [round trip 2] set_config('statement_timeout', <remaining>, true) → row changes (in FK/unique dependency order) → inline projections → outbox
           → INSERT INTO run_result(...)                   ← only for caller keys (result + fingerprint)
           → SELECT pg_current_xact_id() → COMMIT → SELECT pg_current_wal_insert_lsn()
           ← 40001/40P01 (or 53200 of SSI) → ROLLBACK, back off, then next attempt
```

- Writes, COMMIT and the LSN query are sent in one batch. In a pipeline, if an earlier statement fails, later statements are not executed, so this is safe. The cost is a wider window in which the commit outcome is unknown; the run ID covers it (below).
- The shield that blocks cancellation covers the whole of round trip 2.
- **`timeout=` is one budget for the run** ([ADR-0008](../adr/0008-run-timeout-budget.md); #61), from the start of `app.run` across every attempt and backoff. The runner holds the deadline and reports facts; the engine decides. The engine puts `set_config('statement_timeout', $1, true)` at the head of each round trip before `COMMIT` and the runner binds the remaining time (PostgreSQL applies it to each statement, also inside a pipeline; the local value replaces a smaller session, role or database default `statement_timeout` for those statements); the runner reports a passed deadline at a yield point, including instead of a backoff that would end past it, and the engine turns that, or a budget 57014 before `COMMIT`, into `RunTimeout`, which is not retried. The budget covers the statements before `COMMIT`; `COMMIT` itself is not timed out by PostgreSQL and the commit batch is shielded, so a run can exceed its budget by the duration of its `COMMIT`. Whether the batch committed is decided by which statement failed, not by the SQLSTATE: an error before or on `COMMIT` is a rollback; once `COMMIT` has returned, the run is committed, whatever the LSN query after it reports; no reply at all is unknown, and that is resolved first by a claim of the same run ID (`ResolveClaim`, not counted as an attempt and not bounded by the deadline): a 23505 means it committed (the replay path); a successful claim means it did not, and the engine rolls back and starts a normal attempt from `BEGIN` and the claim. A deadline or the retry limit ends the run only after that.
- "The first statement" (the run ID claim, everywhere in this document) means the first statement on a table, after `BEGIN` and the budget's `set_config`.

#### Run ID: idempotency and commit-outcome resolution unified

Every `app.run` has a run ID (the caller's `idempotency_key`, or an automatic uuid7 if none). The first statement INSERTs into `run_claim`, and for a caller key the result is INSERTed into `run_result`.

| Situation | Handling |
|---|---|
| Called again with the same key and the same arguments (repeated request, double click) | `run_claim` INSERT gets 23505 → rollback → read `run_result` in a separate READ COMMITTED transaction, compare the fingerprint, and return the stored result |
| Called again with the same key and **different arguments** (a client reusing a key by mistake) | The same path, but the fingerprint differs → `IdempotencyKeyReuse`, not retried |
| The same key is running right now | `run_claim` INSERT waits on the unique key → once the other side is decided, one of the two cases above |
| Connection lost during COMMIT, failover | **Rerun with the same run ID**. If it already committed, 23505 (stored result for a caller key; for an automatic ID the runner returns the result from memory); if it was rolled back or lost, it simply runs |

- There are two reasons for doing **the INSERT first, without a lookup**. ① The duplicate check for a caller key must come before the business logic. If the second request of a double click ran the use case first, it would see an order that is already PAID and raise `AlreadyPaid`. ② "Look up, and INSERT if absent" creates false conflicts under SERIALIZABLE (see the internal table rule below).
- The result is not written by UPDATEing `run_claim` but by **INSERTing into a separate append-only table `run_result`**. An UPDATE reads the index to find the row and recreates the same false conflict.
- **Fingerprint** (#58): for a caller key, `run_result` also stores a fingerprint of the call - the use case's registry name plus a canonical serialization of the bound arguments (refs by entity type and key, including `expected_version`; a Finder ref by the column it looks up and the value, since it has no key before loading; plain values, enums, `@value` objects, dataclasses and collections of them). Runner-filled parameters are not bound, so they are not part of it; neither is the use case's code version. It is written with the result and compared only on the 23505 replay path, which already reads `run_result` outside the SERIALIZABLE transaction, so the internal table rule holds and `run_claim` does not change. A key reused with other arguments is an error rather than the stored result: returning another request's result would let the client believe its own request happened (Stripe, AWS `IdempotentParameterMismatch` and the IETF idempotency-key draft do the same). There is no option to turn it off.
- The LSN of a token obtained through replay is queried fresh. The stored value was taken before commit, so it is too low.
- The `then` and `@process` dispatchers use **the job ID as the run ID**. So the job completion record and fencing are also handled by `run_claim` alone (§4.10).
- A repeated call gets a `RunResult` with `already_done=True`: this run changed nothing. It carries the caller's key as `run_id` and the first run's `xid`. A first call whose answer to `COMMIT` was lost gets the same, because it cannot tell its own commit from that of a second one that waited for its claim. A key is a text of 1 to 255 printable characters, anything else a `UsageError` before the run (#22).
- Equal arguments of one type have one fingerprint whatever they look like: `Decimal("1.0")` and `Decimal("1.00")`, one instant in two time zones, a set in another order. Numbers of different types differ, also when Python calls them equal (`1`, `1.0`, `True`); a list and a tuple of the same items are one, and so are a set and a frozenset. It is a hash with a version byte in front, so a later release can change the encoding without taking a repeated request for another one.
- When the result of an earlier run cannot be read, the read is tried again as `ResolveClaim` is, and then ends in a `DatabaseError` that says that the run committed; a missing table or grant is reported at once. When the run was cleaned up between the claim and the read, the key is free, and the next attempt runs.
- Both tables are cleaned up after a retention period (longer than the maximum period in which a rerun can happen): `platina expire-runs --days 30`, or `platina.migrate.expire_runs(dsn, older_than=...)`, which the user schedules (#22). It keeps at least a day, deletes in batches of 10,000 and does not hold up runs. A key that expired runs again. The IDs of jobs are left alone: a job can be older than its run, so they go with the jobs: `platina expire-jobs` (§4.10).

> **Internal append-only table rule**: `run_claim`, `run_result`, the outbox log and the job table are **not read inside SERIALIZABLE transactions.** (The internal schema's version table is touched only by the command that applies the schema, never by a run; ADR-0009.) SERIALIZABLE takes read locks per B-tree leaf page, and with ever-increasing keys like uuid7 every INSERT lands on the rightmost page. Transactions that read that page form cycles in which each invalidates the others' reads, and unrelated commands get retried on serialization failures. Inside a SERIALIZABLE transaction the only operation on these tables is INSERT; reads happen in a separate READ COMMITTED transaction. (Consumer checkpoints and job leases are updated, but only in their own non-SERIALIZABLE transactions, §8.4.)

#### Composition: steps only via `chain` (corresponds to JPA `REQUIRED`)

```python
# shop/billing/usecases.py
@step
def apply_coupon(order: Order, coupon: Coupon) -> Changes:
    return order.set(Order.total.to(coupon.apply(order.total))) + coupon.set(Coupon.used.to(True))

@usecase
def checkout(order: PayableOrder, coupon: Annotated[Coupon, Load()],
             wallet: ChargeableWallet, now: Now = INJECTED) -> Changes:
    with chain(order, wallet) as (c, order, wallet):    # rebound to the same names
        c.run(apply_coupon, order, coupon)
        c.run(pay, order, wallet, now)                  # order: latest state with the coupon applied
    return c.changes
```

- **Positional arguments + rebinding the same names.** `chain(*snapshots)` is typed with TypeVarTuple, so the returned `order` and `wallet` appear as `Order` and `Wallet` respectively. Because the original names are overwritten, most cases of "accidentally reading the original" disappear structurally.
- The returned values are **always views pointing to the latest state of the chain**. If they were plain snapshots, they would still hold the old value on the line after `c.run`, and rebinding would be meaningless. When passed to `c.run`, they are converted to the immutable snapshot of that moment.
- **Move marks** remain as a defense against aliases. Reading a field through an alias created before the chain, such as `o = order`, is `MovedSnapshotAccess`. If you need the value before the change, use `c.original(order)`, which gives an unmarked copy of the original row. The snapshots a step received and wrote are marked too, and so is every other object the chain holds for a row that a step changed, such as a child read from the order before the chain or from a view between two steps, also when the relation that gave it has become unreadable: `c.run` hands out new ones (#13). A related row that no step changed stays readable under its old name; a child that went with its deleted root does not, while the view of the root still shows it. The marks are the step's, not the chain's: what one chain of a step changed stays refused in the next one, also through its views and `c.original`; a chain opened inside the block of another, in the same step, is such a chain, so run nested work in a `@step` of its own.
- **What a view shows** (#13): column values after every step so far, and the owned children the steps added, updated or removed; the children keep the order they were loaded in, with added ones last (`order_by` is not applied again). `version` stays the loaded one: it is bumped once, at commit. A loaded relation whose rows a step may have changed in a way the chain cannot compute - a row of a relation that is not owned was inserted or re-pointed, the row's own foreign key was written, or the one row it points at was deleted - is a `UsageError` when it is read, never a stale value; a deleted row, also one that went with the root that owns it, only leaves a loaded collection. Load it again in another use case, or read the rows from the step that wrote them.
- **Where writes happen** (#13): in steps. `.set`, `.delete()` or `insert` of a view inside the block is a `UsageError`, since the write would not be part of `c.changes`; `chain(...)` outside a step or use case, one row passed twice, a new entity passed to `chain`, and a function that is not a step given to `c.run` are `UsageError`s as well.
- **After leaving the block**: views are frozen at the final state; **reads are allowed** (`Changes.returning(order.total)` etc.), **`.set` and `.delete()` are errors**. A write outside the block would not go into `c.changes` and would silently disappear.
- `c.changes` is merged into the final difference relative to the original snapshots: each row is written once, a later assignment of a column replaces an earlier one, and increments add up (an assignment followed by an increment is an assignment of the sum). All events are kept, in the order they occurred. A step's changes are taken over whole or, when one of them cannot follow, not at all (#13).
- **Inserts and deletes in a chain** ([ADR-0010](../adr/0010-writes-beyond-set.md)): a `.set` in an earlier step and a `.delete()` of the same row in a later one leave a delete, and the earlier step's operations on that root's owned children are dropped (the cascade covers them); a write to a row an earlier step deleted is a `UsageError`, while reading its view stays allowed. A new entity is not a chain view: `.set` and `.delete()` on it are `UsageError`s in every step, so the step that creates it inserts it with all its owned children.
- **`+` between steps is a type error.** A step call result (`StepResult`) has no `+`. `+` between undecorated helpers is caught by a lint (`PRL001`).

#### Separate transaction after commit (corresponds to JPA `REQUIRES_NEW`, `AFTER_COMMIT`)

```python
@usecase
def pay(order: PayableOrder, wallet: ChargeableWallet, now: Now = INJECTED) -> Changes:
    return (
        order.set(Order.status.to(OrderStatus.PAID))
        + then(issue_receipt.bind(order=Order.ref(order.id)))   # separate transaction after a successful commit
    )
```

`then` stores the use case as a job in the commit batch of its run ([ADR-0021](../adr/0021-jobs-of-then-and-process.md), #32), and the job pipeline (§4.10) runs it in a new transaction after the commit. If the outer transaction rolls back, nothing is stored. The arguments come back as they were: an entity as `Order.ref(...)`, plain values, enums, `@value` objects, dataclasses and collections of them. In a test, `result.then` of a step call lists the bound use cases, and two bounds are equal when they would run the same use case with the same arguments.

#### Optimistic locking across requests

<!-- skip: next "the FastAPI integration comes with #36" -->
```python
@api.put("/orders/{order_id}")
async def edit_order(order_id: UUID, body: EditOrder, if_match: int = Header()):
    await app.run(edit.bind(order=Order.ref(order_id, expected_version=if_match), patch=body))
```

There is no transaction spanning the two requests, so `version` prevents the lost update that the DB cannot detect. Changes to owned children (`owns_many`) also bump the root version, so a change to only the items is caught too.

#### Query transactions

```python
rows = await app.query(orders.summaries(user_id=uid))                # build a description

async with app.read(consistency="snapshot") as r:                    # REPEATABLE READ READ ONLY
    summary = await r.query(orders.summaries(user_id=uid))
    stats   = await r.query(sql.order_stats(since=midnight))
```

<!-- skip: next "`after=` comes with #34" -->
```python
rows = await app.query(orders.summaries(user_id=uid), after=token)   # run options are separate
```

- A single query is READ COMMITTED (replica possible); to bind several queries to one point in time, use `app.read(consistency="snapshot")`.
- `app.read(consistency="serializable")` runs as `SERIALIZABLE READ ONLY DEFERRABLE`.
- **Every query is `READ ONLY` and runs once** (#24, [ADR-0019](../adr/0019-query-path-and-generated-queries.md)): there is no retry, so a failure is the caller's. `timeout=` of `query` is a budget as for `run` and ends in a `RunTimeout`; that of `read` is one budget for the whole block, from its beginning, and also limits the wait of a `"serializable"` read; without one, `TxDefaults` has it. `app.query_sync(...)` and `with app.read_sync(...) as r:` are the sync forms.
- The moment of an `app.read` is that of its first query. After a query that PostgreSQL refused the block is over, and another query in it is a `UsageError`.

#### Exception handling

| Situation | Behavior |
|---|---|
| Domain exception (raised by the usecase; `DomainError` is an optional base, #32) | Rollback, propagated as is, no retry (handling in the job runner: §4.10) |
| 40001 serialization failure / 40P01 deadlock | Rollback, then retry from the beginning. `RetryExhausted` when the limit is exceeded |
| 53200 raised by SSI: the server's tables of SERIALIZABLE reads are full | The same. `RetryExhausted` then says to look for a transaction that stays open ([ADR-0022](../adr/0022-retry-when-ssi-has-no-room.md)). Any other 53200: rollback, `DatabaseError` |
| The run's `timeout=` budget runs out: the deadline passes, a backoff would cross it, or a statement before `COMMIT` gets 57014 | Rollback, `RunTimeout`, no retry (ADR-0008) |
| 23505 (run ID table) | Idempotent path: return the stored result |
| 23505 (other) | Retried only when `retry.on_unique=True`, otherwise `UniqueViolation` |
| Row of the root ref or of a required dependent load is missing | `NotFound` |
| `expected_version` mismatch | `VersionMismatch`, no retry (the user must be told about the conflict) |
| Caller key reused with different arguments (fingerprint mismatch on the replay path) | `IdempotencyKeyReuse`, no retry (#58) |
| A consumer of the event log meets an event it cannot apply | `ConsumerStopped` from `app.work()` when no consumer is left, and from `app.catch_up()`; it goes on at the same event when it is started again (#31) |
| Caller key with an argument that has no canonical serialization | `UsageError` from `app.run`, before anything runs (#58) |
| Connection lost during COMMIT | The same run ID is claimed again, which tells whether it committed (see above). `OutcomeUnknown`, with the run ID, when 8 tries get no answer (#17) |
| Connection lost before the commit batch | `DatabaseError`, no retry: nothing was written |
| An event whose field holds a value that cannot be stored | Rollback, `UsageError` naming the field |
| An ordered event of a root that has no row | Rollback, `NotFound` |
| `bind` given a parameter the runner fills, a loaded snapshot or a new entity; a direct call without a parameter the runner fills; an option of `@usecase` that is not one (#94) | `UsageError` |
| Reading a field of a ref / `.set` or `.delete()` on a ref / `==` or `hash()` on a ref (`insert`, `add`, `update` or `remove` of a ref) | `UnloadedReference` |
| Reading a field through a moved original (alias), including `==` and `hash()` | `MovedSnapshotAccess` |
| `hash()` of a new entity with an `identity` key before commit | `UsageError` (ADR-0003) |
| `.set`, `.delete()` or `insert` of a view, or `c.run`, after the chain block | `ChainClosed` |
| The same on a view inside the block but outside a step; reading a loaded relation of a view after an earlier step changed which rows it has (#13) | `UsageError` |
| Writing the same field twice within a single step; a `.delete()` and a `.set` (or two `.delete()`) of one snapshot in one step; one new entity inserted twice (an `add` counts: one child added twice, or to two roots) | `ConflictingWrites` |
| `.set` on a new entity; a new entity never inserted (when the step returns); an empty unpacked predicate list in `Entity.where(*preds)`; per [ADR-0010](../adr/0010-writes-beyond-set.md): `.delete()` on a new entity, `insert` of a loaded snapshot, `add` of a loaded snapshot, `update` / `remove` of a child of another root, a direct write of an owned child (`item.set`, `item.delete()`, `insert(Item(...))`), reading a column of a new entity that has no value yet (its `identity` key, a server default, `version`, the parent key of an owned child the caller constructed; #76), a write to a row an earlier step of the chain deleted; building an entity outside any use case or step, with no active ID source (ADR-0002 Decision 4); `copy`, `deepcopy` or `pickle` of an entity (#9) | `UsageError` at the call, not retried |
| An `@invariant` of a written row returns `False` when the step returns ([ADR-0016](../adr/0016-when-an-invariant-runs.md)) | `InvariantViolation`, not retried; an exception the method raises passes through |
| 23503 / 23001 foreign-key violation (a row still references a deleted one, or a hand-passed key points at no row) | `ForeignKeyViolation`, a `DatabaseError`, not retried ([ADR-0010](../adr/0010-writes-beyond-set.md)) |
| Overlap between a set change and a row change in the same use case (not the cascade of a delete, which the planner resolves, [ADR-0010](../adr/0010-writes-beyond-set.md)) | `IntraUsecaseConflict` |
| Cancellation (client disconnect, an outer cancel scope) | Rollback if loading or computing; a statement that is running is ended on the server too. The commit batch is shielded and runs to completion |

#### Spring/JPA mapping

| Spring / JPA | Platina |
|---|---|
| `@Transactional` (REQUIRED) | One `app.run(uc.bind(...))`. Internal composition via `chain` |
| `propagation = REQUIRES_NEW` | `then(uc.bind(...))` |
| `@TransactionalEventListener(AFTER_COMMIT)` | async projection / `@process` |
| `propagation = NESTED` (savepoint) | Not supported |
| `readOnly = true` | `app.query` / `app.read` |
| `isolation`, `timeout` | `@usecase(isolation=..., timeout=...)` |
| `rollbackFor` | Domain exceptions always roll back |
| `@Retryable` | Built in (40001/40P01, 53200 of SSI) |
| `@Version` + merging detached entities | `Order.ref(id, expected_version=v)` |
| `LockModeType.OPTIMISTIC_FORCE_INCREMENT` | `owns_many(...)` |
| `EntityManager.persist()` | `insert(entity)` (with `insert(root, Root.children.add(...))` for owned children) |
| `EntityManager.remove()` with `cascade = REMOVE` | `order.delete()`: the owned relations go with the root, nothing else ([ADR-0010](../adr/0010-writes-beyond-set.md)) |
| `@Lock(PESSIMISTIC_WRITE)` | `Profile(..., lock="for_update")`: not built yet, #64 decides whether it stays; under SERIALIZABLE a waiter still fails with 40001 once the holder has updated and committed the row, and is retried - not an escape hatch (ADR-0005) |
| `EntityManager.getReference()` | `Order.ref(id)`, `orders.by_number(n)` |
| Persistence context flush | None. The ChangeSet is applied at once in the commit batch |

### 4.7 Partial loads and dependent loads

There are no generators. Additional data you need is also **declared**. The number of load stages is fixed at seal time. One rule decides the form ([ADR-0011](../adr/0011-row-set-loads.md)): what is expressible as SQL over the declared rows' columns and constants **known when the declaration is written** folds into the stage of the row it continues, with no stage of its own (a nested path, a partial load, `Load.when`); what needs a value **known only per run** (a use case parameter that is not loaded, `Now`), Python logic over loaded values, or a case `Load.when` does not allow is a `Load.after` function, which runs one load stage after its inputs (stage 2 at the earliest; functions of the same depth share a stage). One row chosen by a key the caller already has, whose absence is an error, is neither: it is a ref parameter passed to `bind` (`wallet=wallets.by_user(user_id)`), loaded in stage 1 (a ref has no `missing="none"`; an optional row by key stays a one-ref `Load.after`).

```python
# Partial load: does not read the whole collection. Its predicate is a constant (folds into stage 1)
type OrderWithCount = Annotated[Order, orders.with_item_count]

@usecase
def add_item(order: OrderWithCount, sku: str, price: Money) -> Changes:
    if len(order.items) >= 100:
        raise TooManyItems(order.id)
    # Item takes no order_id: the parent sets its parent_fk key on add (§4.2, #49)
    return order.set(Order.items.add(Item(sku=sku, price=price, position=len(order.items))))
```

<!-- skip: next "the entities of spike 0002, use case 1; tests/unit/core/model covers nested paths" -->
```python
# Nested path: written on the relation it continues (a flat Profile(Order.items, Item.allocations) is a SealError)
releasable = Profile(Order.items.load(Item.allocations.load(Allocation.stock)))
```

```python
# Expression form: if the condition and the match are column expressions, they fold into a subquery with no extra round trip
point_wallet_when = Load.when(Order.paid_with == PaymentMethod.POINT,
                              match=Wallet.user_id == Order.user_id, missing="none")
type PointWallet = Annotated[Wallet | None, point_wallet_when]
    # match compares two columns of the same value type: a predicate over Wallet | Order (§8.2 "Field type surface", #51)

# Function form (Load.after): the function returns one ref, a list of refs or a row set; it adds one load stage.
# Argument names bind to use case parameters (seal)
def dst_wallet(dst: Order) -> Wallet | None:    # one ref: refund_merge has two Order parameters, so Load.when cannot say which (§4.13)
    return wallets.by_user(dst.user_id) if dst.paid_with is PaymentMethod.POINT else None

def variants_of(order: Order) -> list[Variant]:                  # a list of refs: loaded in one statement
    return [variants.by_sku(i.sku) for i in order.items]

def other_holds(seat: Seat, user_id: Id[User], now: Now) -> RowSet[SeatHold]:   # a row set: the rows that match
    return SeatHold.where(SeatHold.seat_id == seat.id, SeatHold.user_id != user_id,
                          SeatHold.expires_at > now)

dst_wallet_load = Load.after(dst_wallet, missing="none")
variants_with_stock = Load.after(variants_of).load(Variant.stocks.load(Stock.warehouse))  # load arguments on the result
holds_load = Load.after(other_holds)

type DstWallet = Annotated[Wallet | None, dst_wallet_load]
type VariantsWithStock = Annotated[Sequence[Variant], variants_with_stock]
type OtherHolds = Annotated[Sequence[SeatHold], holds_load]

@usecase
def refund(order: Annotated[Order, Load(Order.items)], wallet: PointWallet = INJECTED) -> Changes:
    changes = order.set(Order.status.to(OrderStatus.REFUNDED))
    if wallet is not None:
        changes += wallet.set(Wallet.balance.path(Money.amount).add(order.total.amount))
    return changes

@usecase
def refund_merge(src: Order, dst: Order, wallet: DstWallet = INJECTED) -> Changes:
    changes = src.delete() + dst.set(Order.status.to(OrderStatus.REFUNDED))
    if wallet is not None:
        changes += wallet.set(Wallet.balance.path(Money.amount).add(dst.total.amount))
    return changes

@usecase
def reorder(order: Annotated[Order, Load(Order.items)], variants: VariantsWithStock = INJECTED) -> Changes:
    if any(not variant.stocks for variant in variants):
        raise OutOfStock(order.id)
    return order.set(Order.status.to(OrderStatus.PENDING))

@usecase
def hold_seat(seat: Seat, user_id: Id[User], others: OtherHolds = INJECTED, now: Now = INJECTED) -> Changes:
    if others:
        raise SeatTaken(seat.id)
    return insert(SeatHold(seat_id=seat.id, user_id=user_id, expires_at=now + timedelta(minutes=5)))

# Recursive load
type RoleTree = Annotated[Sequence[Role], Load.recursive(start=User.roles, via=Role.parent, max_depth=10)]

@usecase
def make_top(user: User, roles: RoleTree = INJECTED) -> Changes:     # user's roles and every role above them
    if not roles:
        raise NoRole(user.id)
    return roles[0].set(Role.parent_id.to(None))
```

- **Write load declarations as named values** and use the name in `Annotated[...]`: inside its metadata only pyright type-checks them, mypy checks nothing (spike 0002 X1); seal validates them either way.
- **Nested paths** continue the relation they are written on, `Order.items.load(Item.allocations.load(Allocation.stock))`. A path of another entity, a skipped level or a column is a type error wherever a receiver fixes the owner (`relation.load(...)`, `Load.after(...).load(...)`); the flat form at the top of `Profile(...)` / `Load(...)` is a `SealError` (only seal knows the parameter's entity there). `.count()` / `.exists()` are not load paths, so they appear only at the top of a `Profile` / `Load`, not nested (#14 keeps this limit). Each relation is named once per row, and there is one spelling: `where` before `load`, and one `load` with every path (`.load(a).load(b)`, `.load()` and `.where(...).where(...)` are type errors).
- **What a partial load leaves** (#14): after `.count()`, `len(order.items)` is the number of rows; after `.exists()`, `if order.items:` says whether there is one (its `len` is an error); after `.where(...)`, the matching rows. Reading a row that was only counted is `RelationNotLoaded`. In a `chain`, a count follows the children a root adds and removes; what only the database could answer (which rows match after an add or an update, whether one is left after a remove) is a `UsageError`, like every relation a step may have changed.
- **A partial `.where(...)`** takes a constant predicate. A date or date-time constant in a predicate written in a load declaration (a partial `.where` at any depth, `Load.when`'s condition and `match`) is a `SealError` - a `date` / `datetime` value, or any value but `None` compared with a `date` / `timestamp` / `timestamptz` column: written at module level, `datetime.now()` would be evaluated once, at import, and reused by every run and retry. A time that depends on the clock is a row set over `now: Now`; a fixed date is a row set too (one load stage more). Seal cannot see where any other constant came from, nor inside a `Load.after` function (ADR-0011).
- The **expression form** is allowed only when there is exactly one parameter of the same entity type. With two or more, seal raises an error and points to `Load.after`. `match` is one `==` between a column of the loaded entity, which must be the primary key or `unique=True`, and a column of that parameter; the condition reads only that parameter's columns; the loaded parameter is optional, because the condition may be false (#14). That parameter may itself be optional: when the caller binds `None`, there is no row to read, and `Load.when` gives `None` and `Load.recursive` an empty list.
- In the **function form**, argument names bind to use case parameters (checked at seal), and a typed function is required: seal reads its return annotation, which names one entity (ADR-0011); a lambda cannot have one. A `now: Now` parameter binds by name like every argument, so the use case declares `now: Now = INJECTED` too (even if its body does not read it), and both see the attempt's single clock value. The function must be pure and returns:
  - **one ref or `None`**;
  - **a list of refs** (any `Sequence`), loaded in one statement, in the function's order;
  - **a row set**, `Entity.where(...)` (§4.3) - the rows that match, ordered by primary key (the same order on every attempt; a unit test passes rows in its own order); it may be empty, and there is no required `limit`. A comparison follows SQL: on a nullable column, `!=` leaves out the rows with `NULL`, which the same comparison in Python keeps; add `.is_null()` rows with a second load if they matter.

  The function runs again on every attempt, from that attempt's snapshots. If it raises, the attempt ends like the body (no retry). Its load arguments go on the result, `Load.after(fn).load(...)`, as on a relation; they add no stage (`Load.when` takes none). The function returns one entity type and every load argument starts at it (seal: a declared type on the result or a union return would widen it past the types, spike 0007 round 6). The parameter's declared type must match the function's result (exactly `Sequence[E]` for a list or a row set, whatever subtype the function returns; checked at seal, types cannot relate the two). An argument that is a row must have the entity of the parameter it binds to, and take `None` when that may be `None`. A list keeps one row per ref, in the function's order, also for a ref that occurs twice (#14).
- **`None` and `NotFound` are distinguished.** If the condition is false or the function returns `None`, the result is `None`; if the condition is true but the row is missing, it is `NotFound` (so is a ref of a list that has no row). If absence is acceptable, write `missing="none"` - on `Load.when` and on the one-ref form of `Load.after` only (a type error on the other forms), and only for an optional parameter (seal).
- Different forms can load the same rows: a constant partial load and a row set with the same predicate; `Load.when` and a one-ref `Load.after`; a `Load.after` returning refs of a foreign key and a nested path through its many-to-one; a one-ref `Load.after` without `missing="none"` over unloaded parameters only and a ref parameter the caller binds; and a filter in Python over a whole loaded relation and a partial load. The rule above decides between them; seal cannot, because a function body is opaque to it - "one way per operation" is kept here by a documented rule, and the date check detects its most likely mistake (ADR-0011).
- **Which types load** (#14): a parameter is one row (`Order`, `Order | None`), or `Sequence[Order]` filled by a dependent load. Another type that holds rows (`list[Order]`, `Order | User`), a `Sequence[Order]` the caller would bind, a second load declaration and one inside the type (`tuple[Annotated[Order, Load(...)], int]`) are `SealError`s: the caller passes keys, and a `Load.after` loads the rows. `Load.recursive` gives each row once; a row more than `max_depth` steps away is an error, never left out. The rows of `start` are 0 steps away, and a row reached in several ways counts its fewest steps, so data with a cycle ends.
- A row-set predicate does not run in a unit test, which passes the loaded rows by hand (§4.12); a wrong predicate is caught by an integration test.
- Logic that "follows data without end" and cannot be expressed even this way cannot fit into a single use case (§7.1).

### 4.8 Bulk writes

<!-- skip: next "bulk writes come with #33" -->
```python
@usecase
def import_products(rows: list[ProductRow]) -> Changes:
    return insert_all(Product(sku=r.sku, price=r.price) for r in rows)   # COPY, chunk streaming

@usecase
def expire_orders(now: Now = INJECTED) -> Changes:
    return orders.expire_older_than(now - timedelta(days=30))   # set change factory of the Repository

@batch_usecase(chunk=5_000, cursor=Account.id, job="apply-interest-2026-11")
def apply_interest(accounts: Chunk[Annotated[Account, Load(Account.product)]]) -> Changes:
    return changes(a.set(Account.balance.add(calc_interest(a))) for a in accounts)   # balance: Col[Decimal]

await app.run_batch(apply_interest)   # commit per chunk, checkpoint written in the same transaction, resumes on restart
```

`emit_each` on a set change fills in the event sequence numbers from the result of `UPDATE … RETURNING id, version` and passes them to the outbox INSERT (a CTE in one statement).

- **`insert_all` is not `insert` with more rows** ([ADR-0010](../adr/0010-writes-beyond-set.md)). `insert(entity)` writes one row in the pipelined commit batch, planned like any row change (§4.4); `insert_all(...)` streams many rows with COPY or chunks, outside the pipeline, with no per-row planning (#33, Phase 2). Different behaviour, different name. `insert_all` takes no owned children: it has no way to add them, and an owned child passed to it is a `UsageError`.

### 4.9 TypedSQL and t-strings

```sql
-- shop/billing/queries/order_stats.sql
-- name: order_stats
-- not null: day, orders
SELECT date_trunc('day', created_at) AS day, count(*) AS orders, sum(total_amount) AS revenue
FROM orders
WHERE created_at >= :since
GROUP BY 1
ORDER BY 1;
```

```python
from shop.billing.generated import sql          # output of platina gen (committed to the repository)

stats: list[sql.OrderStatsRow] = await app.query(sql.order_stats(since=datetime(2026, 11, 1, tzinfo=UTC)))

# Ad hoc query: t-string + DTO, columns validated at runtime
rows = await app.query(raw(OrderSummary, t"SELECT id, number, total_amount AS total, 0 AS item_count FROM orders WHERE user_id = {uid}"))
```

- **`platina gen`** (#24, [ADR-0019](../adr/0019-query-path-and-generated-queries.md)) writes `<package>/generated/sql.py` from `<package>/queries/*.sql`. A file holds any number of queries, each under its `-- name:`; `:since` is a parameter, and text in strings, quoted names and comments is left alone. In a slice, write `a[low : high]`: `:high` would be a parameter. The function takes its parameters by keyword, with the class PostgreSQL gives them.
- **`NULL`**: PostgreSQL does not say which results can be `NULL`, so a field is `T | None` unless `-- not null:` names it, and that is checked at every run. A parameter takes `None` only where `-- optional:` names it.
- A result that is a column of an entity has the entity's class for it (`Id[Order]`, an enum). A type without a class in the type mapping (`jsonb`, `interval`, an array or an enum of the database as a result) is an error that says to cast it. An enum of the database takes a `str` as a parameter.
- **The columns are compared with the DTO at every run**, for `raw(...)` and generated functions alike: the names, the types and `NULL`. A misfit is a `UsageError` that names the column.
- A value in `raw(...)` is a parameter, never text, and is cast to the column type of its class. A list, a tuple or another sequence is an array: `= ANY({ids})`.

### 4.10 Event consumption: projections, then, process

#### Projections: declare the target and the key; the body is field operations only

```python
@projection(on=OrderPaid, into=UserSpending, key=OrderPaid.user_id)    # inline by default: same transaction
def user_spending(e: OrderPaid) -> Ops[UserSpending]:
    return (UserSpending.total.add(e.total.amount),)

@projection(on=OrderPaid, into=DailyRevenue, key=lambda e: e.paid_at.date(),
            allow_hot_key="low traffic, and strong consistency of daily totals is required")   # explicit opt-in
def daily_revenue_strict(e: OrderPaid) -> Ops[DailyRevenue]:
    return (DailyRevenue.total.add(e.total.amount),)
```

```python
@projection(on=OrderPaid, into=DailyRevenue, key=lambda e: e.paid_at.date(), mode="async")
def daily_revenue(e: OrderPaid) -> Ops[DailyRevenue]:                  # date-keyed aggregates go async
    return (DailyRevenue.total.add(e.total.amount),)
```

- **The target (`into`) and the key (`key`) are in the declaration; the body is only field operations on that row.** Workarounds such as the body upserting with a different key are impossible, so seal can check the hot row rule precisely. If several rows must be updated, split the projection.
- **Inline key rule**: only entity ID fields of the event are allowed. Derived keys such as dates or constants are rejected at seal (async or `allow_hot_key`). Entity IDs can be hot too, so each attempt of a run reports the projections it was to write and the ones whose statement met a conflict (`Observer`, §10.10).
- **The target is a read model** ([ADR-0018](../adr/0018-event-log-and-inline-projections.md), #23): an entity whose key is `pk(generated="projection")`, of any column type but a float or a `Decimal`. Only projections add rows to it, so its constructor is a `UsageError`, and an `fk` to it, `aggregate_root=True` and a read model without a projection are `SealError`s. The key of the projection has the type of the read model's.

  ```python
  class UserSpending(Entity, table="user_spending"):
      user_id: Col[Id[User]] = pk(generated="projection")
      total: Col[Decimal]                 # a new row starts at 0
      last_paid_at: Col[datetime | None]
  ```
- **A new row** starts at 0 for a number, at the declared default, or at `NULL`; a column with none of these is a `SealError`. So are a number with another default, a `Check` and an `@invariant` on a read model: PostgreSQL checks the row that an upsert proposes, which holds only the increment.
- The bodies run after the use case, in the order of its events. What they do to one row is one write; a body that returns `()` writes none.
- The **async projection consumer** is a serial path. It reads the log in a separate READ COMMITTED transaction and commits the effect and the checkpoint together in a **REPEATABLE READ** transaction (the field operations are commutative and there is one consumer per checkpoint, so SERIALIZABLE is not needed). When a poison message arrives, it is not skipped; the consumer **stops and alerts.** Skipping would corrupt the read model.
- **Running the consumers** ([ADR-0020](../adr/0020-consumers-of-the-event-log.md), #31): `platina work` runs every async projection of the app until it gets a signal; `await app.work(poll="1s")` does it in a process of your own. `await app.catch_up()` (`catch_up_sync`) applies what is committed and returns, for a test or a scheduled job. A second worker does no harm: a checkpoint moves only from the place its worker read.
- **When one stops**, the others go on. The error says which event and why, in the log (`platina`) and to a plugin (`consumed`, §10.10); when all have stopped, `app.work()` raises `ConsumerStopped`. Started again, the consumer tries the same event. A database that is away does not stop it. The same goes for the jobs of `then` and `@process`, when they cannot be taken from their table.
- **The key of an async projection** is any field or function of the event; no run waits for the row, so `allow_hot_key` with it is a `SealError`.
- `platina consumers list` shows how many events are left to each, `forget NAME` removes a consumer, and `skip NAME` puts one behind the events of now: an inline projection that becomes async needs it, because its read model has the old events already.

#### then and process: the two-tier job pipeline

```python
@process(on=PaymentRequested)                       # the only place where external IO is allowed
async def approve_payment(e: PaymentRequested, ctx: ProcessContext, pg: PgClient) -> Bound | None:
    res = await pg.approve(e.payment_key, e.amount, idempotency_key=ctx.idempotency_key)
    if res.ok:
        return confirm_payment.bind(order=Order.ref(e.order_id), approval=res.id)
    return cancel_order.bind(order=Order.ref(e.order_id), reason=res.code)
    # Does not call app.run. The dispatcher commits the returned description in one transaction with the completion record.

class InsufficientBalance(DomainError, retry_later=RetryLater(max_attempts=5, within="1h")): ...
```

```
outbox log ─[one reader per handler: xid watermark, READ COMMITTED]→ INSERT its jobs into the job table (+ its checkpoint, same statement)
`then(...)` ─[the run's own commit batch]→ INSERT into the job table
job table ─[worker: take jobs in a short READ COMMITTED transaction, SKIP LOCKED]→ run the handler (external IO outside the transaction)
           ─[dispatcher: run the returned use case with the job ID as the run ID. run_claim is the completion record]→ done
```

- **process returns a description.** The dispatcher commits that use case and the completion record in one transaction, so once committed there is no redelivery at all. In the common shape (IO followed by one use case), no key design is needed. If there are several use cases, chain them with `then`. The dispatcher does not import a runner: `app` hands it the function that executes a bound use case under a run ID (ADR-0001).
- **External idempotency is needed separately.** If the external IO has finished but the dispatcher dies before committing, the job is redelivered and the external call is repeated. So the framework provides an event-based `ctx.idempotency_key`, and the rule is to use this key for external calls. For external APIs that do not accept an idempotency key, write the handler to "query the state first, then decide".
- **Leases outside the transaction.** If a transaction holds a row lock while waiting for external IO, it stays open holding an xid, and the log reader's entire xid watermark stalls. Acquiring the lease and writing the completion record are each a short transaction.
- **Completion record and fencing with `run_claim` alone.** The dispatcher uses the job ID as the run ID, so the `run_claim` INSERT, the first statement of the use case transaction, is itself the completion record. If a lease expires and two workers finish the same job, the later one gets 23505 and does nothing (if the earlier one is still in progress, it waits on the unique key until that is decided). Even when the handler returns `None`, the dispatcher commits a transaction containing only `run_claim` to record completion. It does not read a lease token, so the internal table rule holds.
- **Ordering within an aggregate**: for each handler and aggregate key, only the earliest job can be in progress (e.g. a `PaymentCancelled` for an order does not overtake its `PaymentRequested`). A handler on two types of events, `on=(PaymentRequested, PaymentCancelled)`, keeps both in one order; two handlers have none between them. Events of an `ordered=False` type and the use cases of `then` do not wait for each other.
- **Distinguishing failure kinds**:
  - Trouble with the database (connection, `RunTimeout`, `OutcomeUnknown`, 40001 limit exceeded): retried with backoff, 1 s doubling to 5 min, without a limit. It uses up none of the attempts below, but their time runs on. The handler is called again too, with the same key.
  - Exceptions of a handler, its `timeout=` (30 s) included: retried within `retry=RetryLater(...)`, by default 15 attempts in 24 hours after the first failure.
  - Exceptions of a use case: immediate dead-letter by default. They are retried later only when the exception type is a `DomainError` that declares `retry_later=RetryLater(max_attempts, within)`; the waits double and fill the time. This setting only has meaning in the job runner; in an `app.run` called from HTTP, the exception propagates immediately. Beyond the limit: dead-letter. A handler that raises a `DomainError` gets the same treatment.
  - When the head job goes to dead-letter, **later jobs with that key are blocked too.** The damage is isolated to one aggregate. `platina jobs list` (`platina.migrate.count_jobs`) counts what waits, what is dead and the blocked keys; `platina jobs dead` lists the dead ones; `platina jobs retry N --reason ...` and `skip N --reason ...` decide, and leave who, when and why with the job. A plugin with `job_ended` is told about every attempt (§10.10).
- `then` use cases run under SERIALIZABLE with use case semantics unchanged.
- External dependencies such as `pg: PgClient` are registered with `app.provide(PgClient, factory)` and injected, one object per worker; a factory that returns an async context manager is closed at the end. A second `provide` replaces the first, as a test does with a fake. Use cases have no such injection.
- **`platina work` does the jobs too**, up to `--jobs 10` at a time per handler, and so do `app.work()` and `app.catch_up()`; the last one does what is due, with everything that leads to. Any number of workers may run.
- **A new handler starts at the beginning of the event log.** `platina consumers skip NAME` before its first start leaves the old events out.
- **While a job waits**, its event and its use case keep their names and fields; a field or parameter that a release adds needs a default. What does not fit any more goes to dead-letter.
- `platina expire-jobs --days 7`, scheduled by the user, removes the jobs that are done with their run IDs, and keeps at least a day.

### 4.11 Web framework integration (FastAPI example)

<!-- skip: next "the FastAPI integration comes with #36" -->
```python
from fastapi import FastAPI, Header
from platina.integrations.fastapi import lifespan, ConsistencyTokenMiddleware

api = FastAPI(lifespan=lifespan(app))           # app.seal() at startup, pool cleanup at shutdown
api.add_middleware(ConsistencyTokenMiddleware)  # X-Consistency-Token header ↔ contextvar

@api.post("/orders/{order_id}/pay")
async def pay_order(order_id: UUID, idem: str = Header(alias="Idempotency-Key")):
    await app.run(pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(current_user().id)),
                  idempotency_key=idem)
    return {"ok": True}                         # the middleware puts result.token in the response header

@api.get("/orders")
async def list_orders():
    return await app.query(orders.summaries(user_id=current_user().id))   # token from the request header applied automatically
```

### 4.12 Testing

```python
# Unit tests: no DB. Calling use cases and steps directly returns a StepResult
def test_pay_moves_balance():
    order = Order.stub(status=PENDING, total=Money(amount=Decimal("1000")))
    wallet = Wallet.stub(balance=Money(amount=Decimal("5000")))
    r = pay(order, wallet, now=datetime(2026, 11, 24, tzinfo=UTC))
    assert r.updated(order)[Order.status] == PAID
    assert r.updated(order)[Order.paid_at] == datetime(2026, 11, 24, tzinfo=UTC)
    assert r.updated(wallet)[Wallet.balance.path(Money.amount)] == Add(Decimal("-1000"))
    assert r.events == [OrderPaid(order_id=order.id, user_id=order.user_id,
                                  total=order.total, paid_at=datetime(2026, 11, 24, tzinfo=UTC))]

def test_checkout_charges_discounted_total():
    order, coupon = Order.stub(total=Money(amount=Decimal("1000"))), Coupon.stub(rate=Decimal("0.1"))
    wallet = Wallet.stub(balance=Money(amount=Decimal("5000")))
    r = checkout(order, coupon, wallet, now=NOW)
    assert r.updated(wallet)[Wallet.balance.path(Money.amount)] == Add(Decimal("-900"))   # thanks to chain, the discounted amount is charged

def test_alias_of_moved_snapshot_is_rejected():
    @usecase
    def bad(order: PayableOrder, wallet: ChargeableWallet) -> Changes:
        alias = order
        with chain(order, wallet) as (c, order, wallet):
            c.run(charge, wallet, alias.total)            # alias created before the chain
        return c.changes
    with pytest.raises(MovedSnapshotAccess):
        bad(Order.stub(), Wallet.stub())
```

The next example takes the entities of [spike 0002](../spikes/0002-use-cases-on-paper.md) (`tests/market`), not the shop of §4.2:

<!-- the names of tests.market -->
```python
def test_merge_deletes_the_source():                       # spike 0002 use case 6 (ADR-0010)
    won = Money(amount=Decimal("5"))
    tea = Item.stub(variant="tea", quantity=1, price=won, position=0)
    src = Order.stub(status=OrderStatus.PENDING, total=won, user_id=None, items=[tea])
    dst = Order.stub(status=OrderStatus.PENDING, total=won, user_id=None, items=[])
    r = merge(src, dst, None)
    assert r.removed(src)       # its owned items go with it, recorded as "every owned
                                # child of src", not as rows (ADR-0010: r.removed(item) is
                                # true for a loaded child of src; the unloaded ones are not listed)
    assert r.removed(src.items[0])

def test_transfer_inserts_the_root_and_its_legs():         # spike 0002 use case 8
    src, dst = (Account.stub(balance=Money(amount=Decimal(n)), allow_overdraft=False) for n in ("100", "0"))
    r = transfer(src, dst, Money(amount=Decimal("30")))
    assert len(r.inserted(Transfer)) == 1
    assert len(r.inserted(Leg)) == 2
```

```python
# Repository tests: snapshot of the generated SQL (no DB)
def test_summaries_sql(snapshot):
    assert compiled(app, orders.summaries(user_id=uid)).sql == snapshot

# Integration tests: real PostgreSQL + round-trip budget
async def test_pay_roundtrips(app_with_db):
    with app_with_db.expect_roundtrips(max=2):          # 1 load + 1 commit batch
        await app_with_db.run(pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(user_id)))
```

- `r.updated(entity)` is indexed by a column - a path for a part of an embedded value - and never compared with a dict keyed by columns: a `Column` is unhashable (§8.2). An increment reads as `Add(amount)`; a part of a value written as a whole is read from that value; a column the step did not write is a `UsageError` that lists what it wrote (`Order.status in r.updated(order)` asks without one). `r.updated(order).operations == [...]` compares every write of a row, and `r.written` is every row the step writes, so `r.written == [order]` says that nothing else changed (#27).
- `r.updated(row)` and `r.removed(row)` find a loaded row by its class and key, so the stub that was passed in does. `r.inserted(Item)` gives the new rows with the key of their root. An owned child that was loaded apart from its root is removed too when it has the key of a deleted root, and when that key is not known (no `Item.stub(order_id=...)`), the question is a `UsageError`.
- `contents(order)` is a row with its loaded relations as a `dict`: the deep comparison that `==` is not (ADR-0003). `compiled(app, query)` is the SQL of a query or a row set, without a database. Both are in `platina.testing`, with `Add`.

### 4.13 Error message examples

```
RelationNotLoaded: Order.items is not loaded.
  Location: shop/billing/usecases.py:12  (pay)
  Actual load declaration: order: Order
  Fix: add Order.items to the parameter's load declaration (`Load(Order.items)` or a Profile); in a test, pass it to Order.stub(items=...)

MovedSnapshotAccess: alias is an alias of order, which was moved by chain. Order.total was read.
  Location: shop/billing/usecases.py:31  (checkout)
  Fix: use the order returned by chain, or c.original(order) if you need the value before the change

UnloadedReference: .set was called on Order.ref(...). A ref is only a load request.
  Fix: take it as a use case parameter so it is loaded, or state it explicitly with Order.where(Order.id == x).set(...)

SealError: the key of inline projection daily_revenue is not an entity ID (date).
  Fix: mode="async" or allow_hot_key="reason"

SealError: a set change modifies a field protected by an invariant.
  Location: shop/billing/repos.py:41  (OrderRepo.expire_older_than)
  Field: Order.status  ← @invariant paid_requires_total (entities.py:29)
  Fix: move the invariant to Check(...) or state .set(..., unsafe_bypass="reason") explicitly

SealError: refund's parameter wallet is filled by a dependent load (Load.when) but has no default.
  Location: shop/billing/usecases.py:58  (refund)
  Fix: write wallet: PointWallet = INJECTED (the runner fills it; bind and app.run never take it)

SealError: Profile(Order.items, Item.allocations) has a path that does not start at Order: Item.allocations.
  Location: shop/billing/repos.py:22  (OrderRepo.releasable)
  Used by: expire_order (shop/billing/usecases.py:74)
  Fix: write the path on the relation it continues: Profile(Order.items.load(Item.allocations))

SealError: the partial load Order.items.where(...) compares Item.created_at with a constant datetime.
  Location: shop/billing/repos.py:18  (OrderRepo.recent_items)
  Used by: refund (shop/billing/usecases.py:58)
  Value: 2026-11-26 09:14:03+00:00, fixed when the declaration was evaluated
  Fix: a time known per run or a fixed date is a dependent load: Load.after(fn); a time from the clock takes now: Now as a parameter of fn

SealError: the Load.when expression is ambiguous. refund_merge has two parameters of type Order (src, dst).
  Fix: use Load.after(function) to state which parameter is meant

ModuleBoundaryError: shop.catalog.usecases.restock loads the entity Order of the billing module.
  Fix: use a query published by billing (orders.summaries) or communicate through events
```

Every message has the same layout ([ADR-0006](../adr/0006-exception-fields-and-rendering.md)): the headline, then one line per present item, each indented two spaces - `Location: <file>:<line>  (<function>)`, the `details` lines in order, `Fix: <hint>` last. The `ClassName:` prefix shown above is printed by the traceback (module-qualified there, `platina.core.errors.RelationNotLoaded:`); it is not part of `str(exc)`. `RelationNotLoaded` has the headline and a `Fix:` that names the declaration to add since #11; it has its location since #14; since #17 a run adds one `Actual load declaration` line for each parameter that loads the entity, also when a `Load.after` function reads the relation.

---

## 5. Async

### Choice per layer

| Layer | Choice |
|---|---|
| Core (load plan, ChangeSet, SQL compilation) | **sans-IO**, no dependency on an async library |
| async runner | Written against the **anyio** API (cancellation semantics, structured concurrency) |
| Backend | **asyncio only**, uvloop at the user's choice |
| sync runner | Drives the sync psycopg driver (`SyncPsycopgDriver`, ADR-0013) directly, a first-class path |
| Driver | **psycopg 3.3+** only |

### Why anyio
- **Cancellation semantics**: protect the commit and rollback sections with `CancelScope(shield=True)`
- **Structured concurrency**: run independent loads in parallel with a task group, clean cancellation on failure

<!-- skip: next "a sketch of the internals; the code is platina.app" -->
```python
async def run(bound: Bound, *, idempotency_key: str | None = None) -> RunResult:
    engine = run_usecase(record, arguments, run_id, settings, real_sources(), entities, dialect)
    return await drive_async(engine, driver, usecase=record.name, budget=settings.budget)
    # the engine (§10.5) issues commands; drive_async lends itself a pooled autocommit connection
    # (ADR-0013) and shields the commit batch and rollback
```

### Resolving the function color problem
Domain functions have no IO and are not generators (dependent loads are declarative). So they take on no color, sync/async or otherwise, and use cases and steps are plain functions that compose freely in `chain`.

### Pipeline
Because the load plan is fixed before execution, psycopg pipeline mode sends each stage of the plan in one round trip. Expression-form dependent loads (`Load.when`) fold into the same stage as subqueries; only `Load.after` adds a stage. At commit, INSERT, UPDATE and outbox statements are also bundled into a pipeline. However, `COPY` is not supported in a pipeline, so bulk insert takes a separate path. The driver runs each pipeline on an autocommit connection - the engine's own statements open and commit the transaction - and returns the outcome of every statement as data instead of raising ([ADR-0013](../adr/0013-psycopg-driver-replies.md)).

---

## 6. Supported targets

### Runtime
- **Python 3.14.1+** ([ADR-0015](../adr/0015-python-3-14-1-floor.md)): t-strings (PEP 750), deferred evaluation of annotations (PEP 649/749), official free-threaded support
- **PostgreSQL 14+**: pipeline mode requires client libpq 14 or later. The server is also 14+

### Coexistence with existing ORMs (as a standalone ORM)
- No adapters are built. Instead, only **coexistence on the same DB** is supported
  - `platina pull`: reads the DB catalog and generates entity definitions (works the same for DBs managed by Django or SQLAlchemy)
  - `version_column(trigger=True)` generates a **DB trigger** that increments `version` for an `UPDATE` that did not: makes writes by other ORMs subject to optimistic locking too. It sees its own table only, so a write to a child row does not bump the root (#25)
  - Caution: SERIALIZABLE guarantees hold only between SERIALIZABLE transactions, so on tables written by other ORMs the `version` trigger is the real safeguard
- Keep CRUD and admin on the existing ORM, and move only the core use cases to Platina

### Step-by-step adoption (the stairway)

| Step | What is adopted | What you get |
|---|---|---|
| 0 | `platina pull` + query path (TypedSQL) only | Typed SQL, query instrumentation |
| 1 | Load declarations + 1 use case | Structural elimination of N+1, pipeline |
| 2 | More use cases + `chain` | Tests without a DB, automatic retry |
| 3 | inline projections and outbox | Auditing, read models |
| 4 | async projections, process, module boundaries | Preparation for splitting into services |

> Because we chose a standalone ORM, "step 0: putting a plugin on top of an existing ORM" is gone. Instead, entering through the query path is the lowest entry point.

### Target users
- **Primary target**: teams that want "a monolith for speed now, and no pain when splitting it off later"
- **Well-suited domains**: orders, ledgers, reservations, settlement, payments
- **Goal**: "use this for the 20% where money and consistency are at stake"
- **Areas we do not compete in**: simple CRUD and admin

---

## 7. Limitations

### 7.1 Domains that decide by following data
Because dependent loads are allowed only as declarations (expression, function, recursive), the number of round-trip stages of every use case is fixed at seal time. The cost is that logic which follows data to a depth that cannot be known in advance (traversal that cannot be expressed even as a recursive CTE) cannot fit into a single use case.

Splitting the use case in two here is not just an inconvenience; **it loses atomicity.** Values read in the first transaction do not protect the writes of the second. So such logic must either be computed inside the DB with recursive CTEs or TypedSQL, or be designed so that the second use case reloads and revalidates its premises.

### 7.2 Interaction with the outside world
Flows where an external result decides the write are split into a process handler and several use cases. The cost of a single JPA method becoming an event flow remains.

### 7.3 The cost of the SERIALIZABLE default
On highly contended tables, serialization failures and retries increase. Two kinds of 40001 differ here. SSI's read/write-dependency failures (the write-skew case) can be escaped with `isolation=REPEATABLE_READ` + `version`, which then does not prevent write skew. The same-row write conflict ("could not serialize access due to concurrent update") on a hot row cannot be escaped: under REPEATABLE READ and SERIALIZABLE, neither `lock="for_update"` nor a blind increment (`.add(n)`) avoids it once a concurrent command has updated and committed the row after the transaction's snapshot; each such writer waits, fails once and is retried (spike 0002, reproduced; [ADR-0005](../adr/0005-hot-rows-under-serializable.md)). Spike 0003 (§9.2) measured it on one hot row: `lock="for_update"` fails as often as a blind increment (about 31-41 / 75-78 / 90 % of attempts at 8 / 32 / 64 workers) and only moves the failure to the load statement, so it counts as "fail early", not as an escape hatch. Whether `lock=` stays, and which approach the design takes for genuinely hot rows (the candidates are listed in ADR-0005), are decided in #64. Hot rows created by inline projections are mostly prevented by the key rule (§4.10), but entity ID keys can be hot too. Measured in [spike 0003](../spikes/0003-ssi-internal-tables.md) (§9.2): on uniform access SERIALIZABLE stays within about 10 % of REPEATABLE READ's throughput with at most 1.007 attempts per commit; under skewed access the retries are mostly same-row conflicts both levels share, and SERIALIZABLE ranged from about 7 % faster to 17 % slower. The two main sources of false conflicts found: a read the planner turns into a sequential scan takes a relation-level lock (small tables), and ever-increasing keys put reads of recent rows - including the foreign-key check of a new child, which reads its parent's primary-key index - and new inserts on the same index page ([ADR-0007](../adr/0007-ever-increasing-entity-keys.md), Proposed).

One transaction that stays open slows or stops others. While it is open, PostgreSQL keeps what later SERIALIZABLE transactions have read, in tables of a fixed size. When they are full, runs fail with 53200, and a retry helps only if too many ran at once, not while the old transaction is open ([spike 0015](../spikes/0015-ssi-out-of-memory.md)). A transaction in another database of the server counts too, and so does one at another level once it has written. The same transaction holds back the event log (§8.4) and slows the job table. What to do:
- `idle_in_transaction_session_timeout` of about `1s` for every role that can bear it, and no long-running migration or batch job beside the application.
- `max_pred_locks_per_transaction` of 256 to 1024 instead of 64; 1024 takes about 33 MB at the default number of connections.
- If 53200 goes on when no transaction is open, restart the server. PostgreSQL (seen on 14, 17 and 18) can lose room for good when a `SERIALIZABLE READ ONLY` transaction, which is what `app.read(consistency="serializable")` runs, itself fails with 53200 (spike 0015). Queries are never retried, so Platina does not make that worse.
- Fewer SERIALIZABLE transactions at once than about √(50 × slots), where slots are `max_connections` and PostgreSQL's own processes: 82 with the default settings. That is the sum of all pools.

### 7.4 Remaining problems with bulk writes
- Set-based updates are allowed only on fields without an `@invariant`
- Chunked commits are handled with checkpoints and idempotency, but it amounts to operating a small Spring Batch yourself

### 7.5 The decisive limitation: an architecture, not an ORM
"No implicit IO" and "immutable entities" cannot be adopted gradually, and they do not fit ecosystems that assume mutable models (Django admin, DRF, factory_boy). Because we chose a standalone ORM, the only way to seep into an existing codebase is "coexistence on the same DB".

### 7.6 Limitations from the restricted scope
- Initially PostgreSQL only (MySQL timing undecided), psycopg only, asyncio only
- A codegen step is added to the build, and codegen needs a temporary DB (the output is committed)

### 7.7 The cost of the infrastructure tables
- Every command INSERTs a run ID row (with a caller key, 2 rows including the result row). Rows past the retention period need a cleanup job.
- `then` and `@process` events are copied once more into the job table, and a job is updated twice: about 1.6 KB of WAL per event and handler, over three times the event itself ([spike 0017](../spikes/0017-job-table.md)).
- A single long-open write transaction holding back the xid watermark delays every consumer by that much.
- These costs are the price of "removal over detection". In exchange for handling idempotency and commit resolution with a single run ID, and isolating poison messages with job tables, writes increase. The actual size is measured by the experiments in §9.

---

## 8. Decision record

### 8.1 Identity

**Form: standalone ORM (runtime), schema tooling via SQLAlchemy Core + Alembic (optional extra)**
- Decision: the query compiler and the execution engine are built in-house without depending on SQLAlchemy. The compiler has a dialect layer, but the first implementation starts with a single PostgreSQL dialect. DDL, reflection and migrations use SQLAlchemy Core and Alembic in the `platina[migrate]` extra (§8.5).
- Rationale: the execution engine is a sans-IO state machine that issues commands per pipeline, so it does not fit SQLAlchemy's execution layer (DBAPI cursors, greenlet-based async). The query AST is a limited PostgreSQL-only set, and as immutable objects it is directly both the load plan and the cache key, so building it ourselves is cheap. On the other hand, DDL, catalog reflection and migrations are the most expensive parts to build ourselves, so we use Core and Alembic.
- Correction: the earlier rationale ("conflicts with SQLAlchemy's Session and identity map") was wrong. Session belongs to the ORM layer; Core has none. A review pointed this out, so the rationale was rebuilt, and in the process the decision changed to the hybrid that hands schema tooling to Core.

**Name: Platina**
- Decision: package and import name `platina`, CLI also `platina`. The optional extras are `platina[migrate]` and `platina[testing]` (#27); official plugins are `platina-pydantic` and `platina-saga`.
- Rationale: platina is the Spanish name ("little silver") under which platinum first became known in Europe. Three properties of platinum overlap with the design.
  - **A noble metal that does not react**: it barely dissolves in acid and does not rust. Domain code does not react with the DB (pure functions).
  - **Catalyst**: it causes a reaction but is itself neither consumed nor changed. The ORM runs transactions, and the domain stays as it is.
  - **The prototype of a standard**: the former International Prototype of the Kilogram was a platinum-iridium alloy. This ties into the story of a project that started from "Python ORMs have no standard like JPA".
- Verification: as of 2026-11-25, `platina` does not exist on PyPI. On GitHub there is no library with the same name; there are only kernel repositories that use it as a Xiaomi device codename.
- Candidates considered:
  - `purelational` (Pure + Relational, the first name), `teduri` (border = boundary): replaced after deciding to look for another name.
  - `munjigi` (gatekeeper), `maedeup` (knot), `purrm` (pure + ORM): available, but platina explains the first principle, "the domain is pure", through a property, so it hits the core more directly.
  - `platinorm`, `baekgeum` (platinum): available, but respectively the suffix is too literal, and the romanization is hard for users abroad.
  - `platinum`, `iridium`, `rhodium`, `osmium`, `palladium`, `dojang`, `airlock`, `sluice`: already on PyPI. `platine`: German for "circuit board", confusing. `edgewise`: already used by an ORM for EdgeDB. `docket`: a Python job library with the same name exists.
- Follow-up: register the name on PyPI with a minimal working version (0.0.1) to secure it. Squatting the name with an empty package can be subject to reclamation under PEP 541.

**License: Apache-2.0**
- Rationale: it has a patent clause, which favors enterprise adoption. Hibernate also moved from LGPL to Apache 2.0 starting with ORM 7.0, citing broader acceptance in the Apache/Jakarta ecosystems among others as the reason.
- Dependency check: psycopg (LGPL-3.0-only) is a dynamic import dependency, so it is no problem for Apache-2.0 distribution. anyio (MIT), import-linter (BSD-2), and SQLAlchemy and Alembic (MIT) in the optional extra are compatible.

### 8.2 Core design

**Load declaration syntax: `Annotated[Entity, Load(...)]`**
- Decision: declare with `Annotated` metadata instead of call expressions in annotations. Reuse through PEP 695 `type` aliases.
- Rationale: both mypy and pyright reject call expressions in annotation positions as invalid types. `Annotated` is a pattern already familiar from FastAPI `Depends`.
- Implementation: decorators read annotations in the `FORWARDREF` format of `annotationlib`, and actual resolution happens at seal time. From Python 3.14, deferred evaluation of annotations is the default, so circular references between entities can be written without strings.

**Validation time: import time → seal time**
- Decision: the initial idea that "import time is Python's compile time" is discarded; validation happens in `app.seal()` (app startup) and `platina check` (CI).
- Rationale: Python 3.15 added explicit lazy imports (PEP 810), and there is also a global lazy mode flag. When this flag is on, module execution is delayed, so validation that relies on import side effects cannot be trusted. PEP 649's deferred annotations point in the same direction.

**Field type surface: the `Col[T]` wrapper and owner-typed columns**
- Decision:
  - Fields: every column field of entities, events and value objects is declared as `Col[T]` (`status: Col[OrderStatus] = column(...)`, `amount: Col[Decimal]` in `Money`).
  - Relations: Relations are `Rel[T] = many_to_one(...)` - on the class `RelColumn[Owner, T]`, on the instance `T` - and `Rel[list[E]] = one_to_many(...)`, owned collections `Owned[list[E]] = owns_many(...)`: on the class `Relation[Owner, E]` (read and load only) and `OwnedRelation[Owner, E]` (adds `add` / `remove` / `update`), on the instance `Sequence[E]`. A relation operation is a `RelOp[Owner]` (`add` an `AddOp[Owner]`), invariant in its owner and not an `Op`, so a set change rejects it by type and `insert` takes `add` only (spike 0007; [ADR-0010](../adr/0010-writes-beyond-set.md)).
  - Class access: Class access is `Column[Owner, T]`, where the owner is the class that declares the field (`Order.status`: `Column[Order, OrderStatus]`); instance access is `T`. Paths into embedded values are `Order.total.path(Money.amount)` (`Column[Order, Decimal]`). `Column`'s owner parameter is covariant and its value parameter invariant, pinned by type tests (ADR-0004).
- Rationale: with a plain annotation, the type checker also sees class access (`Order.status`) as `T`. For it to appear as a column on the class and `T` on the instance, the annotation itself must be a descriptor type with an overloaded `__get__`. SQLAlchemy 2.0's `Mapped[T]` exists for the same reason. `.to()`, Finders and projection keys all stand on top of this. The owner comes from the `owner` argument of `__get__`, so operations (`Op[Owner]`), predicates and relations carry the entity they belong to. Spike 0001 confirmed all of it under pyright and mypy.
- **Where the owner is checked**:
  - Rule: by types only where the receiver fixes the owner - `order.set(...)`, `Entity.where(...)`, `RowSet.set(...)`, `SetChange.set(...)`, `SetChange.emit_each(...)`, relation operations, the Finders of `Repository[E]`, `path`, and the load paths `relation.load(...)` (#59) and `Load.after(...).load(...)` ([ADR-0011](../adr/0011-row-set-loads.md)) - and in `insert(entity, *children)`, where the owner is solved from several arguments but `RelOp`'s invariance leaves the entity as the only solution (under mypy a declared type written on a relation's class access can still widen it, ADR-0004). Where the owner would have to be inferred from several arguments of one call it is not checked by types: queries (`select`/`join`/`where`) are validated when their description is built (whether seal can also catch them is #52), and `Profile`, `Load`, `Index`, `Check` and `@invariant(fields=...)` are validated by seal.
  - Why: Reason (spike 0001, P-A): given columns of two entities in one call, pyright infers the owner as the union `Order | Item` and mypy as the common base `Entity`, so the same misuse would be an error under one checker only.
- **Variance is declared, not inferred** (#9, [spike 0009](../spikes/0009-inline-library-parity.md)): `Column`'s owner parameter is covariant and its value parameter invariant, written as old-style type variables (`# noqa: UP046`), because PEP 695 inference follows the members present and made the value covariant in both checkers while `Column` had none that take or return it. `Col[T]` is invariant (inferred from `__get__` / `__set__`), and `Id[E]` is declared invariant. Type tests pin each direction (`tests/typing/fail_fields.py`). The declared change and predicate types follow the same rule ([ADR-0004](../adr/0004-owner-typed-columns-and-embedded-paths.md) Decision 3): `Op` and `Pred` covariant, `RelOp` and `RowSet` invariant (`tests/typing/fail_entities.py`). Spike 0009 also reran spikes 0001, 0006 and 0007 with their stubs turned into inline-typed modules: every verdict is the same (reproduced by type-reviewer).
- **The operand marker is `Expr[O]`** (#9, maintainer 2026-11-30, [spike 0011](../spikes/0011-operand-marker-and-add.md)):
  - Rule: one class in `core/expr`, declared covariant in its owner, not exported from `platina`. `Column` and `Pred` derive from it; the stubs' `OwnedExpr[O]` is `Expr[O]` and their unowned `Expr` is `Expr[object]` (the probes gave the same verdicts for one class and for two). An ownerless operand is `Expr[object]`; nothing builds an `Expr[Never]`, which would pass every place that fixes the owner. A place typed `Expr[O]` also takes a predicate of `O`, so each such place (`Load(...)`, `Profile(...)`, `Index` - which also takes an `Ordering` -, `@invariant(fields=...)`, `emit_each(**fields)`, `StepResult.updated()`) picks a narrower type when it is built. AST nodes derive from `Node` (the base formerly named `Expr`) and name only nodes or a `ColumnRef`, never the marker; `column(server_default=...)` takes a `Node`.
  - Later: whether `Relation` / `RelColumn` are operands is #52's; #14 makes them load paths only. `Ordering[O]` (`.desc()`, below) is not an operand.
- **`.add()` takes only `int`, `float` and `Decimal` columns, by type** (#9, maintainer 2026-11-30, spike 0011):
  - Types: three self-typed overloads (`self: Column[O, int]` / `float` / `Decimal`) make `.add()` a type error in both checkers on `str`, `bool`, enum, `IntEnum`, nullable, key and whole embedded value columns; one constrained type variable made the checkers disagree. A `NewType` of `int` (`NewType("UserNo", int)`) is rejected too, by type and at the call: no type form admits the `NewType`s of the numbers while excluding `bool` and `IntEnum`.
  - At run time: Keys and `version` typed `Col[int]` pass the types, so the call also rejects a primary, foreign or parent key, `version`, a whole embedded value, a nullable number (NULL + n is NULL) and, for a caller the types did not stop, any other value type with `UsageError`; it reads the type as the checkers do (`Annotated` stripped, a `type` alias resolved). At run time `.to()` and `.add()` also check that the value is a `T`, with the one check the comparisons use (below; #9, maintainer 2026-12-01).
- **Relation specifiers are typed by their key column** (#9, maintainer 2026-11-30): `owns_many[E](target: Callable[[], Column[E, Any]], /, *, order_by=...)` returns `Owned[list[E]]` and `one_to_many` the same as `Rel[list[E]]`, so a target or `order_by` of another entity, a specifier under the other annotation and a collection declared as one row are type errors in both checkers (pyright reports the assignment, mypy the argument). `many_to_one` has four overloads on `via`: `Column[Any, Id[T]]` gives `Rel[T]`, `Column[Any, Id[T] | None]` gives `Rel[T | None]`, and over an `int` key (an `identity`-key target) `Column[Any, int]` / `Column[Any, int | None]` take `T` from the annotation (spike 0001 L1). `order_by` takes a column only (maintainer, 2026-12-01). The owner of `via` is not typed: whether it is an `fk` or `parent_fk` column of the declaring class is seal's check (#9 part E2, "Seal stage ①"). Checked by the C2 probe under both checkers and reproduced by the maintainer.
- **Relation variance is declared** (#9, [ADR-0011](../adr/0011-row-set-loads.md)): `Relation[O, E]` and `RelColumn[O, T]` are covariant in the owner and invariant in the second parameter; `OwnedRelation[O, E]` is invariant in both, through `AddOp` / `RelOp`; `RelOp` / `AddOp` are invariant; `Rel[T]` and `Owned[T]` are invariant in `T` (pyright would infer `Owned`'s contravariant, since its `__get__` never returns `T`). Type tests pin each under both checkers.
- **A relation operation is equal and hashed by identity** (maintainer, 2026-11-30): new rows are identified by identity, two distinct new children may be equal by value, and a new child with an `identity` key has no hash. The core never compares operations: writes meet by column and by the child they are about (#13), so `Op` keeps its structural equality and `RelOp` its identity, and neither decides a result. A shallow copy (`copy.copy`) is a second op holding the same child, not equal to the first; `deepcopy` and `pickle` copy the child entity and so raise `UsageError` (maintainer, 2026-11-30). A copy of an operation is one more write of the same child: `ConflictingWrites` (#13).
- **A class access is not pickled** (maintainer, 2026-12-01): `pickle.dumps` of a `Column` (a path column included), a `Relation`, an `OwnedRelation` or a `RelColumn` is a `UsageError` at `dumps`, whose hint says to read it again from its class (`Order.number`, `Order.total.path(Money.amount)`, `Order.items`). For a column, what is serialised is the operation it builds, and an `Op` (a path's too) is equal after a pickle round trip; a relation that is not owned builds none, and an owned one's operation holds its child entity, which is not pickled either. `copy` and `deepcopy` still give the same object. Allowing it later stays compatible; the reverse would not.
- **Comparison operands** (#51, [spike 0006](../spikes/0006-parent-fk-and-column-operands.md)):
  - Rule: a value compared with a column is exactly `T`, with no numeric widening - `Order.total.path(Money.amount) >= 0` is a type error and §4.2 writes `>= Decimal(0)` (the typing spec's `int` to `float` promotion still applies to a `float` column). Two columns compare directly, through overloads of `Column`'s comparison operators, when they have the same value type; a difference in nullability only (`T` against `T | None`) is allowed. The result is a predicate over both owners: `Column[O, T] == Column[O2, T]` is `Pred[O | O2]`, so a place where the receiver fixes the owner (`Order.where(...)`) still rejects a predicate that mentions another entity's column. Where two entities are in scope the owner is checked by the query description or by seal (ADR-0004 Decision 4); the parameter type that accepts a predicate over two owners there is open (queries #52; `Load.when`'s `match` takes `Pred[object]` in the spike's stub).
  - Types: That rejection rests on `Pred` being covariant in its owner: like `Column`'s, its variance is declared and pinned by a type test when it is written (spike 0006 O1). The value and the column forms are separate overloads; no parameter takes `T | Column[O, T]`, the shape on which the checkers split (spike 0001).
- **Comparisons decided in #9** (maintainer, 2026-11-26; [spike 0008](../spikes/0008-null-comparison-shapes.md), from the gaps spike 0006 found). Where types cannot reject a comparison, the operator rejects it at run time:
  - **Null tests are explicit.** `col == None` and `col != None` are rejected; `Order.paid_at.is_null()` and `.is_not_null()` are the null tests.
    - Why: An `==` that turned into `IS NULL` only when the value is `None` would change meaning by value.
    - Types: `is_null()` exists only on a nullable column: its self type `Column[O, U | None]` makes it a type error on a non-null one in both checkers (pyright `reportAttributeAccessIssue`, mypy `misc`). `==` / `!=` with an operand typed `None` give a type that is not a predicate (`UseIsNull`, named after the fix because it appears in checker messages; it is not exported from `platina`), so every place that requires a predicate rejects it in both checkers. No shape makes the comparison itself an error in both - without a matching overload both fall back to `bool`, and a `@deprecated` overload needs mypy's opt-in `deprecated` code.
    - At run time: At run time the operator raises `UsageError`: on a nullable column it names `is_null()` / `is_not_null()`; on a non-null column, which has no `is_null()`, it says the column is never NULL (maintainer, 2026-12-01) - also for `None == col` (Python calls the column's reflected `__eq__`), a `None` that arrives through an optional variable, and `in_` given `None`.
    - Later: Compiling the null tests to `IS NULL` / `IS NOT NULL` is #16's.
  - **Ordering against `None`** (`Order.guest_id >= None`, never true in SQL) is a `UsageError` at the operator. On a non-null column it is already an operator error in both checkers; on a nullable one both type it `Pred`. Rejecting it by type needs a second class-access type for nullable columns, and the other shapes probed made the checkers disagree on an optional-typed operand (spike 0008).
  - **No ordering on an enum column** in Phase 1a, `IntEnum` and `StrEnum` included (`Order.paid_with >= PaymentMethod.POINT` is a `UsageError`): the SQL order depends on `enum_as` - a `StrEnum` orders by value, a native PostgreSQL enum by declaration order - and Python's plain `Enum` has no order. `==`, `!=` and `in_` stay. Allowing it later is backward compatible.
  - **No comparison on an embedded value column**: `Order.total >= Money(...)`, `Order.total == Money(...)` and `Wallet.balance < Order.total` are `UsageError`s; a part is compared through its path, `Order.total.path(Money.amount) >= Decimal(0)`. The column spans several SQL columns, and a row comparison would order by the field order of the value class. Comparing two loaded values in Python (`wallet.balance < order.total`, §4.5) stays a plain `bool`.
  - **Enum ordering and embedded comparisons are rejected at run time only** (maintainer, 2026-11-30). A column type gives no handle: an enum- or `@value`-bounded self type made the checkers disagree, since mypy does not enforce the bound there (spike 0008 V-E). A first overload keyed on the operand (`other: Enum` on the ordering operators, `other: DataclassInstance` on all six) would type an enum member or a value object as a non-predicate in both checkers (spike 0008 V-F), but it is not taken: it costs ten `overload-overlap` suppressions in the library, rejects an `int` / `str` column ordered against an `IntEnum` / `StrEnum` member too, and still leaves a column compared with a column (`Wallet.balance < Order.total`, an enum column against an enum column) to run time.
  - **When the rejection fires.** The operator raises `UsageError` when the predicate is built, so the traceback points at the comparison. A `Check`, `Index` or `@invariant(fields=...)` lambda is evaluated by seal after it has resolved the annotations: seal catches any `Exception` the lambda raises (a `BaseException` such as `KeyboardInterrupt` propagates) and raises a `SealError` naming the entity, the declaration, the original exception's type and the lambda's file and line, with the original as `__cause__` (maintainer, 2026-12-01).
  - **A check that needs the field's type** (an enum column ordered against another enum column, a value of the wrong type) resolves that field's annotation lazily, at the operator, with `annotationlib` in `FORWARDREF` format (maintainer, 2026-11-30).
    - How: Python evaluates a class's annotations together, so the owner's annotations are read and the field's is taken from them; a missing name in another field's annotation does not matter, but any other error in one surfaces there.
    - At run time: If the value type itself is not defined yet (`Col[Later | None]` before `Later` exists reads as one forward reference; `Col[Id[User]]` before `User` keeps `Id` and is defined, [spike 0009](../spikes/0009-inline-library-parity.md)), the operator raises `UsageError` at once, with a hint to define the type first or to move the comparison into a lambda that seal evaluates; the check is never deferred to seal or to compilation. Nothing is cached, so a later call sees a name defined in the meantime.
    - Pinned by: Unit tests on the real descriptors pin this (`tests/unit/core/model/test_declared_type.py`).
  - **A predicate has no truth value.** `bool(pred)` raises `UsageError`, so `if Order.status == s:`, `pred1 and pred2` and a chained comparison (`Decimal(0) < Order.amount < Decimal(10)`, which both checkers type as a `Pred`) fail at once instead of meaning something else. `Pred.__bool__` is typed `-> bool`; `-> Never` was rejected (maintainer, 2026-12-01): pyright then rejects `if p:`, `not p` and `assert p` (`reportGeneralTypeIssues`), but mypy, without `warn_unreachable` (not part of `--strict`), stays silent and stops checking the code after them.
  - **A column has no truth value either** (maintainer, 2026-12-01): `Column.__bool__` raises `UsageError`, so `if Order.active:` and `not Order.active` (always true / always false before) fail at once. The hint is by cause: `not Order.active` is `Order.active == False`, and a value to branch on is read from an instance (`order.active`).
  - **One run-time value check** (maintainer, 2026-12-01)
    - Rule: a column whose type has no row in the type mapping (below) takes no operation - comparisons, `in_`, `is_null()` / `is_not_null()`, `.to()` (`.to(None)` too) and `.add()` are a `UsageError`. On other columns each value is checked against the value class the mapping gives. `.to(None)` is valid on a nullable column only; a comparison sends `None` to the null tests. A `Node`, `Op`, `ColumnRef`, relation or entity is not a `T`.
    - Why: one table, not two (#9 part E1), so a type seal accepts is one the operators can check. The rows rest on [spike 0012](../spikes/0012-column-type-mapping.md): a `bool` against a number column fails only in the database, a `datetime` against a `date` column matches or is stored wrongly; an `int` above 2^53 on a `float` column is rounded silently (accepted).
    - Pinned by: `tests/unit/core/model/test_column_values.py`, `tests/unit/core/schema/test_mapping.py`, `test_mapping_laws.py`.
  - **`datetime` is `timestamptz`, and its values are aware** (maintainer, 2026-12-01)
    - Rule: a `datetime` field maps to `timestamptz`; the value check accepts an aware `datetime` only, one whose `utcoffset()` is not `None`. There is no column type for naive values in Phase 1a (#88).
    - Why: a naive value into `timestamptz` is read in the session `TimeZone`, so the same code stores different instants per session; an aware value into `timestamp` is converted to the session zone; comparisons across the two match differently per session, without an error (spike 0012).
    - At run time: `==`, `.to()` and `in_` with a naive value are `UsageError`s whose hint names an aware value.
    - Loading (#103): a loaded `datetime` is in UTC, so a snapshot's `.date()` and `.isoformat()` do not depend on the server's settings.
  - **The driver fixes the session settings that change how a value is written** (#103): `TimeZone` (`UTC`), `DateStyle`, `IntervalStyle`, `bytea_output`, `extra_float_digits`, `client_encoding` and `array_nulls`, once on each new connection. A server, a database or a role may set them otherwise, and psycopg reads values as text: with `extra_float_digits=0` a `float` loses digits without an error, in another time zone a moment near the end of the calendar does not load, another `DateStyle` does not load at all, and without `array_nulls` a `None` is stored as the text `NULL`. SQL of your own (`raw`, triggers) therefore sees `UTC` as the session's time zone, and must not `SET` any of these: the connection keeps it for later runs.
  - **What the driver cannot hold** (#103): a stored `infinity`, a year past 9999 or one before Christ in a `date` or `timestamptz` column, which only another program can write, is a `DatabaseError` when a run loads it. The value check refuses what could not be stored or loaded again: a `datetime` whose moment has no year from 1 to 9999 in UTC, a text with a NUL or a lone surrogate, an `int` beyond the range of a `float`. PostgreSQL changes three values without an error: a `Decimal("sNaN")` is stored as `NaN` and a `Decimal("-0")` as `0` (`numeric` has one of each), and `varchar(n)` drops spaces past its length. psycopg needs no custom adapter for any row of the table: `tests/integration/engine/test_type_mapping.py` writes and loads each.
  - **An enum column stores its members' values** (maintainer, 2026-12-01)
    - Rule: `enum_as` defaults to `"text"` and stores each member's value, so every member value must be a `str`: an `IntEnum` and a plain `Enum` with `int` values have no row, so the operators reject such a column, and so does seal (#9 part E2). `enum_as="native"` needs a type that migrations create and extend, which Alembic does not do for an added column or member (#70); seal rejects it until then. An `IntEnum` member on an `int` column stays a value (part D).
    - Why: psycopg's default dumper sends a plain `Enum` member's name, not its value (spike 0012); so the compiler binds the value and the snapshot builder looks the member up. The driver could not: a `text` column's result carries no enum (#103). A stored text that is no member's value is a `DatabaseError` naming the field.
    - At run time: the hint says why - an enum column stores its members' values, so use a `StrEnum` or declare the column with the values' type (`Col[int]`).
  - **`Literal[...]` and generic types have no column type in Phase 1a** (maintainer, 2026-12-01)
    - Rule: `Literal[...]`, a generic alias (`list[str]`), `object`, `Any` and a union other than `X | None` have no row; a closed set of values is an `Enum` (one way). Allowing one later is compatible.
    - Why: a `Literal` as text with a `CHECK` and `list[str]` as `text[]` or `jsonb` work in the database (spike 0012) but each needs rules of its own (`True == 1` for membership, `Jsonb` wrapping); none is needed in Phase 1a.

  - **The order of the checks** (maintainer, 2026-12-01): the kind of the column (a field of a `@value` or an `@event`, a whole embedded value, enum ordering, on either side of a column-column comparison), then `None`, then an operand that is not a column, then the value type. `Order.total == None` names the embedded value, not the null test.
  - **`in_(value, *values)`** (maintainer, 2026-12-01): at least one value by type (`in_()` is a type error in both checkers, pyright `reportCallIssue`, mypy `call-arg`), so a list is starred - `in_(*skus)` type-checks in both - and a string is one value; `Iterable[T]` was rejected because both checkers accept `in_("abc")`, which splits it into characters. An unpacking that is empty at run time is a predicate that is always false (it binds an empty array, §10.6; the compilation is #16's). Each value gets the value check; `None` and an operand among them are `UsageError`s.
  - **Column against column at run time**: the run-time classes of the two declared types, `None` removed, are the same class - no promotion between columns. Two `Id[...]` columns of different entities are both `UUID` there: the types reject the comparison, the run time accepts it (an accepted residual gap, maintainer, 2026-12-01; no entity check on stored keys, D3).
  - `==` and `!=` with a value of the wrong type are `bool` to both checkers, which fall back to the value's reflected `__eq__` (typeshed: `(object) -> bool`); the mistake is reported only where a predicate is required (`Order.where`, `Check`, `Load.when`, `select(...).where`). At run time `Column.__eq__` is called first; it raises `UsageError` for a value that is not a `T` and never returns `NotImplemented`.
  - **No nullable embedded value in Phase 1a**: `total: Col[Money | None] = embedded(...)` is a `SealError` (maintainer, 2026-11-30), so `is_null()` on an embedded value and a path through a nullable one (typed non-null, spike 0008) do not arise.
  - **A predicate on a `bool` column is written with `==`** (maintainer, 2026-12-01): `Order.active == True`, `Order.active == flag`, `Order.active == False`; no `.is_true()`, no bare column as a predicate. Ruff's E712 (in its default rule set) flags `== True` / `== False` and offers an unsafe fix that rewrites `Order.where(Order.active == True)` to `Order.where(Order.active)` (a type error in both checkers) and `Order.active == False` to `not Order.active` (a plain `bool`, now a `UsageError` because a column has no truth value); `is True`, which an older message suggested, is a `bool` that every place requiring a predicate rejects. User code therefore needs `# noqa: E712` or an E712 entry in ruff's `per-file-ignores` (ruff 0.17, measured).
  - **Comparing columns of different numeric types** (`Decimal` against `int`) needs an explicit cast. Deferred to #89 (#9, decision 5): until a cast is designed it is a type error.
- Cost: annotations get longer, `Column` has two type parameters wherever it is named, value objects declare `Col[...]` fields, and an increment of a part of a value object goes through its path (`Wallet.balance.path(Money.amount).add(n)`). `Order.total.amount` cannot be typed by a generic column.

**The type mapping** (maintainer, 2026-12-01; `platina.core.schema.mapping`). The column kind is dialect-neutral; the dialect spells it (#16, #25). Nullability is the `| None` of the annotation, not a kind.

| declared `T` | accepted values | column |
|---|---|---|
| `int` | `int` and its subclasses except `bool` (an `IntEnum` member is accepted) | `bigint` |
| `float` | `float`, and `int` but not `bool` (the typing spec's promotion) | `double precision` |
| `Decimal` | `Decimal` | `numeric`, no precision or scale |
| `bool` | `bool` | `boolean` |
| `str` | `str` and its subclasses (a `StrEnum` member is accepted) | `text`; `varchar(n)` with `column(length=n)` |
| `date` | exactly `date`, not a `datetime` | `date` |
| `datetime` | an aware `datetime` | `timestamptz` |
| `uuid.UUID`, `Id[E]` | `uuid.UUID`: a key is stored as a plain `UUID` (D3) | `uuid` |
| an `Enum` whose member values are all `str` | its members | text storing the values; native with `enum_as="native"` |
| a `@value` class | its instances (`.to(Money(...))`; an embedded value is never compared) | one column per field, prefixed |
| any other type (`Literal[...]`, `list[str]`, `object`, `Any`, `time`, `bytes`, a plain class, an `Enum` with no members or with a member value that is not a `str` - an `IntEnum`, a plain `Enum` with `int` values -, a union other than `X \| None`) | nothing: a `UsageError` saying Phase 1a has no column type for it | none |

**What the type checkers do not stop**

| Form | Recorded as | pyright | mypy | Stopped at | Pinned by | Issue |
|---|---|---|---|---|---|---|
| `.add()`; Keys and `version` typed `Col[int]` | rule | passes | passes | the call | - | - |
| over an `int` key, `many_to_one` type-checks with a key to another entity, with an `int` column that is not a key and with a non-null key declared `Rel[Counter \| None]` | gap | passes | passes | seal | `tests/typing/pass_relations.py`, `tests/unit/core/model/test_seal_relations.py` | - |
| `many_to_one`; under `Rel[list[Counter]]` | gap | passes | passes | class creation | `tests/typing/pass_relations.py` | - |
| `Owned[list[object]]`, `Owned[list[Item \| Payment]]` and `Rel[list[Entity]] = one_to_many(...)` | gap | passes | passes | class creation; seal | `pass_relations.py`, `test_seal_relations.py` | - |
| `Order.wide.add(payment)`; A child annotation wider than the target's owner | gap | passes | passes | class creation | `pass_relations.py` | - |
| `Owned[Item]` without `list` | gap | reports nothing until a member is used | reports every access | class creation | - | - |
| `Order.guest_id >= None`; on a nullable one | rule | passes | passes | the call | - | - |
| `Order.paid_with >= PaymentMethod.POINT` | rule | passes | passes | the call | - | - |
| `Order.total >= Money(...)`, `Order.total == Money(...)` and `Wallet.balance < Order.total` | rule | passes | passes | the call | - | - |
| `if Order.status == s:`, `pred1 and pred2` and a chained comparison (`Decimal(0) < Order.amount < Decimal(10)`, which both checkers type as a `Pred`) | rule | passes | passes | the call | - | - |
| Two `Id[...]` columns of different entities | gap | rejects | rejects | not stopped | - | - |
| `==` and `!=` with a value of the wrong type | rule | the mistake is reported only where a predicate is required (`Order.where`, `Check`, `Load.when`, `select(...).where`) | the mistake is reported only where a predicate is required (`Order.where`, `Check`, `Load.when`, `select(...).where`) | the call | - | - |
| a column in a set (`{Order.amount}`) | gap | rejects; `reportUnhashable` | passes | `Column` is unhashable at run time | - | - |
| a comparison on a field of a `@value` or an `@event` (`Money.amount >= x`) | gap | rejected wherever a predicate is required | rejected wherever a predicate is required | the call | `tests/typing/pass_comparisons.py` | - |
| an optional-typed value compared with a non-null column (`Order.number == s`, `s: str \| None`) | gap | passes | rejected by mypy where a predicate is required | the call | - | - |
| a value typed as a union with a member of the wrong type (`Order.amount == v`, `v: Decimal \| int`) | gap | `Pred[Order] \| bool`; rejected by both where a predicate is required | `bool`; rejected by both where a predicate is required | the call | - | - |
| `is_null()` on a `Col[object]` column | gap | rejects | passes | the call; seal | `tests/unit/core/model/test_column_null.py` | #9's type mapping; #88 |
| `Counter.ref(7)` on an entity with an `identity` key: the parameter is a `UUID`, so correct code needs a `cast` | gap | rejects | rejects | not stopped: it is correct | `tests/typing/fail_repositories.py`, `tests/unit/core/model/test_entity_ref.py` | #11 |
| a Finder call with `None` on a nullable column (`orders.by_note(None)`) | gap | passes | passes | the call | `tests/typing/pass_repositories.py`, `tests/unit/core/model/test_repository.py` | - |
| `Finder(Money.amount)` (a field of a `@value` or an `@event`) and `Finder(Order.total)` (a whole embedded value) | gap | passes | passes | the call | `tests/typing/pass_repositories.py`, `tests/unit/core/model/test_repository.py` | - |
| a repository that is a subclass of another, a generic base, or names its entity through a `type` alias | gap | passes | passes | class creation | `tests/typing/pass_repositories.py`, `tests/unit/core/model/test_repository.py` | - |
| assigning a Finder on a repository instance (`orders.by_number = Finder(...)`) | gap | passes | rejects | not stopped | - | - |
| `Order.ref(user.id)` | gap | passes | passes | - | `tests/typing/pass_entities.py` | - |
| A subclass of an entity (`class SubOrder(Order, table="sub_orders")`) | gap | passes | passes | class creation | `tests/typing/pass_entities.py` | - |
| A field specifier on an event field (`note: Col[str] = column()`) | gap | passes | passes | class creation | `tests/typing/pass_events.py` | - |
| A bare `@event` (no parentheses) | gap | passes | rejects | class creation | - | - |
| `Order.total.path(Money.amount).to(x)` | gap | passes | passes | the call | `tests/typing/pass_operations.py` | #33 |
| `Money.amount.to(x)` and `.add(n)` on a field of a `@value` or an `@event` | gap | passes | passes | the call | `tests/typing/pass_operations.py` | - |
| `path()` on a value-typed field that is not embedded (an event's `Col[Money]`), on a nullable embedded value (whose declaration is a `SealError` anyway), and on the path to a value inside a value (`Nest.outer.path(Outer.inner).path(Money.amount)`) | gap | passes | passes | the call; seal | `tests/typing/pass_operations.py`, `tests/unit/core/model/test_seal_values_events.py` | - |
| a quote inside the arguments of a generic defined after the class (`Col[Box["Later"]]`) or inside a `type` alias (`type A = Annotated["Later", 7]`) | gap | - | - | seal | `tests/unit/core/model/test_seal_annotations.py` | - |
| `dataclasses.replace(op, ...)` | gap | passes | passes | the call | `tests/typing/pass_operations.py` | - |
| `copy.replace(op, ...)` | gap | rejects | passes | the call | - | - |
| a `bool` on an `int`, `float` or `Decimal` column (`Product.stock.add(True)`, `.to(True)`, `== True`) | rule | passes | passes | the call | - | - |
| a naive `datetime` for a `datetime` column (`== datetime(2026, 1, 1)`, `.to(...)`, `in_(...)`) | rule | passes | passes | the call | `tests/unit/core/model/test_column_values.py` | - |
| a column of a type with no column type (`Col[time]`, `Col[bytes]`, a plain class) used at an operator | rule | passes | passes | the call; seal | `tests/unit/core/model/test_column_values.py`, `test_seal_fields.py` | #88 |
| `column(length=0)`, `length=True` and any `length=` outside 1 to 10485760 | rule | passes | passes | seal | `tests/unit/core/model/test_seal_fields.py` | - |
| two `version_column()` fields on one entity | gap | passes | passes | class creation | `tests/typing/pass_entities.py`, `tests/unit/core/model/test_entity_declaration.py` | - |
| `Col[Id[Money]]` (a `@value`) and `Col[Id[int]]`: `Id` has no bound | gap | passes | passes | seal | `tests/typing/pass_entities.py`, `tests/unit/core/model/test_seal_fields.py` | - |
| `Index`, `Check` or `@invariant(fields=...)` naming a column of another entity | gap | passes | passes | seal | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_seal_constraints.py` | - |
| `@invariant` on a module-level function | gap | passes | passes | - (no effect) | `tests/unit/core/model/test_constraints.py` | - |
| `.desc()` on a field of a `@value` / `@event` and on a whole embedded value | rule | passes | passes | the call | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_column_desc.py` | - |
| `@staticmethod` / `@classmethod` above an `@invariant` method of an entity | rule | passes | passes | class creation | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_entity_meta.py` | - |
| a `Meta` or an `@invariant` method on a `@value` / `@event` | rule | passes | passes | decoration | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_entity_meta.py` | - |
| a malformed `Meta` (`indexes` a list, an `Index(...)` without the trailing comma, a base class) | rule | passes | passes | class creation | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_entity_meta.py` | - |
| `dataclasses.replace(ordering, ...)` | gap | passes | passes | the call (`TypeError`) | `tests/typing/pass_constraints.py`, `tests/unit/core/expr/test_ordering.py` | - |
| `copy.replace(ordering, ...)` | gap | rejects | passes | the call (`TypeError`) | `tests/unit/core/expr/test_ordering.py` | - |
| `del m.amount` | gap | rejects | passes | the call | - | - |
| assigning to a class access (`Money.amount = ...`) | gap | rejects | rejects | not stopped | - | - |
| `.to()` on a `parent_fk` column | rule | passes | passes | the call | - | - |
| `emit(...)` of anything but an event, the event class itself included | gap | passes | passes | the call | `tests/typing/pass_changes.py`, `tests/unit/core/changes/test_writes.py` | - |
| `insert(...)` of a value, an event or an owned child | gap | passes | passes | the call | `tests/typing/pass_changes.py`, `test_writes.py` | - |
| `chain(...)` of a value that is not an entity, and `c.original(...)` of anything but a view of this chain | gap | passes | passes | the call | `tests/typing/pass_changes.py`, `tests/unit/core/changes/test_chain.py` | - |
| `.set`, `.delete()` or `insert` of a view inside the block, and `c.run(...)` after it | rule | passes | passes | the call | `tests/typing/pass_changes.py`, `test_chain.py` | - |

**Residual gaps**
- Residual gaps of the relation specifiers, accepted (maintainer, 2026-11-30):
  - over an `int` key, `many_to_one` type-checks with a key to another entity, with an `int` column that is not a key and with a non-null key declared `Rel[Counter | None]` - seal checks these (#9 part E2) - and under `Rel[list[Counter]]`, a `UsageError` when the class is created (§4.2). `tests/typing/pass_relations.py` pins them as passing.
  - A child annotation wider than the target's owner type-checks too, since `Column` is covariant in its owner and `E` of `owns_many` / `one_to_many` is only a lower bound: `Owned[list[object]]`, `Owned[list[Item | Payment]]` and `Rel[list[Entity]] = one_to_many(...)` pass both checkers, and so does `Order.wide.add(payment)` on such a relation (maintainer, 2026-11-30). Class creation rejects these forms (a union, a class that is not an entity, `Entity` itself, §4.2); seal checks that the child class is exactly the owner of `target` / `order_by`, which also covers a name defined after the class (#9 part E2). `pass_relations.py` pins these as passing.
  - `Owned[Item]` without `list` is not pinned by type: pyright reports nothing until a member is used and mypy reports every access; the class creation rejects it.
- From **Comparisons decided in #9**:
  - Residual gaps, accepted (maintainer, 2026-11-30):
    - a column in a set (`{Order.amount}`) is rejected by pyright (`reportUnhashable`) and accepted by mypy, and a column given where `Hashable` is expected is rejected by both: `Column` is unhashable at run time, spelled `__hash__: None = None` (maintainer, 2026-12-01) - spike 0008's `__hash__ = None  # type: ignore[assignment]` would leave pyright with `object`'s hash, so both checkers would accept the set (measured);
    - a comparison on a field of a `@value` or an `@event` (`Money.amount >= x`) is a `Pred[Money]` to both checkers, rejected wherever a predicate is required, and a `UsageError` at the operator, as `.to()` / `.add()` on such a field (`tests/typing/pass_comparisons.py` pins it as passing);
    - an optional-typed value compared with a non-null column (`Order.number == s`, `s: str | None`) is accepted by pyright and rejected by mypy where a predicate is required (spike 0008 N10e/f), and a `None` value is caught at run time;
    - likewise a value typed as a union with a member of the wrong type (`Order.amount == v`, `v: Decimal | int`) is `Pred[Order] | bool` to pyright and `bool` to mypy, rejected by both where a predicate is required (maintainer, 2026-12-01; no overload shape closes either case);
    - `is_null()` on a `Col[object]` column is rejected by pyright only; at run time the call is a `UsageError`, since the type mapping has no column type for `object`, and seal rejects the declaration (#9's type mapping; a declaration API for other column types is #88).
- Residual gaps of #9's entities and events, accepted (maintainer, 2026-11-30); the rule each one slips past is enforced at run time:
  - `Order.ref(user.id)` type-checks, because `ref` takes a `UUID` and an `Id[User]` is one (`tests/typing/pass_entities.py` pins it as passing).
  - A subclass of an entity (`class SubOrder(Order, table="sub_orders")`) type-checks and is a `UsageError` when it is defined; rejecting it by type would need `@final` on every entity (`tests/typing/pass_entities.py` pins it as passing).
  - A field specifier on an event field (`note: Col[str] = column()`) type-checks and is a `UsageError` when the class is decorated. `@event` lists `column` as a field specifier at the type level so that both checkers see the same constructor: `column()` is required, `default=` optional and a server default is not a parameter (`tests/typing/pass_events.py` pins it as passing).
  - A bare `@event` (no parentheses) is rejected by mypy only; at run time it is Python's `TypeError`, the same treatment as a missing class keyword.
- Residual gaps of #9's column operations, accepted (maintainer, 2026-11-30): `Order.total.path(Money.amount).to(x)` type-checks and is a `UsageError` at the call (§4.4); whether a part of an embedded value may be assigned is #33's. `Money.amount.to(x)` and `.add(n)` on a field of a `@value` or an `@event` type-check as an `Op[Money]` and are a `UsageError` at the call, since only an entity's row is written. Three paths type-check and are a `UsageError` at the call: `path()` on a value-typed field that is not embedded (an event's `Col[Money]`), on a nullable embedded value (whose declaration is a `SealError` anyway), and on the path to a value inside a value (`Nest.outer.path(Outer.inner).path(Money.amount)`); a value inside a value is a `SealError` (#9 part E2). `tests/typing/pass_operations.py` pins all of these as passing.
- Residual gap of the class-creation checks, accepted (maintainer, 2026-11-30): they see only what Python evaluated when the class was created, so a quote inside the arguments of a generic defined after the class (`Col[Box["Later"]]`) or inside a `type` alias (`type A = Annotated["Later", 7]`) is not seen, and the declaration is accepted. Telling a quoted type from a `Literal` value or `Annotated` metadata needs the evaluated annotation, not its source text; seal makes the complete check (#9 part E2).
- Residual gap of `Op`, accepted (maintainer, 2026-11-30): `Op` stays a dataclass, so `dataclasses.replace(op, ...)` type-checks in both checkers and raises `TypeError` (`tests/typing/pass_operations.py` pins it as passing), and `copy.replace(op, ...)` is rejected by pyright, accepted by mypy and raises `TypeError`.
- No type form excludes `bool` from `int` (`bool` is a subclass of `int`), so a `bool` on an `int`, `float` or `Decimal` column (`Product.stock.add(True)`, `.to(True)`, `== True`) type-checks in both checkers; the run-time value check rejects it at the call (maintainer, 2026-12-01). Rejecting it by type would take eight `overload-overlap` suppressions and still miss `>= True`, a mixed `in_` and `float` columns (measured). A `Node`, `Op` or `ColumnRef` given as a `.to()` value is a type error and gets no rule of its own at run time: that check covers it.
- Residual gaps of #9's field descriptors, accepted (maintainer, 2026-11-30, on review): `del m.amount` is rejected by pyright and accepted by mypy, and raises `UsageError` at run time; assigning to a class access (`Money.amount = ...`) is rejected by both checkers, but at run time it replaces the field, since no metaclass guards the class.

**Creation syntax and constructor types**
- Decision: entities inherit the `Entity` base class, and creation is its keyword constructor (`Order(number=..., total=...)`), like events and values; there is no `new`. Modification of a loaded row is `.set`, insertion of a new row `insert(...)`, deletion of a loaded row `.delete()` ([ADR-0010](../adr/0010-writes-beyond-set.md)). "Only one way" applies per operation. Creation and modification are different operations (ADR-0003).
- Rationale: a missing required field is the most common mistake when creating an entity, so under "correctness first" it must be caught statically. The alternative of unifying creation into the operation syntax as well, `Order(Order.sku.to(...), …)`, was rejected because it pushes this check down to runtime. A separate classmethod `new` can only be typed by copying the constructor's signature, so the plain constructor would type-check next to it; dropping `new` removes the second way instead of detecting it.
- Order of attempts to get the types: step 1 holds (spike 0001), so steps 2 and 3 are not needed.
  1. **Chosen.** The descriptor's `__set__(self, instance: Never, value: T)`: the constructor synthesised through `dataclass_transform(kw_only_default=True, frozen_default=True, ...)` on `Entity` takes each parameter type from the value of `__set__`, and assignment is blocked (pyright `reportAttributeAccessIssue`, mypy `misc` and `arg-type`). Field specifiers declare `init: Literal[False]` for generated keys, `version_column()`, server defaults, relations and the parent key of an owned child (`parent_fk`), so they are not parameters.
  2. Typed creation functions in a generated **real Python module**.
  3. Runtime checks only (last resort).
- Generating `.pyi` stubs was rejected. A stub cannot overlay just the constructor; it replaces the types of the whole module, so until you add a field and regenerate, the editor shows the old shape.
- Entities are hashable at the type level (`frozen_default=True`; without it pyright and mypy disagree on `{order}`).
  - Rule: The runtime rule (decided in #54 from spike 9.4's data, ADR-0003 Decision 4): equality compares the entity type and the column values only (embedded values included; relations and the load state are not compared, so a stub and a loaded snapshot holding the same values are equal, as are two snapshots of one row loaded through two paths); a column without a value yet (a server default, `version` or an `identity` key of a new entity, the parent key of a constructed owned child) is equal only when it has no value on both sides; the hash is the entity type plus the primary key (the parent key of an owned child is never part of it, #76); refs raise `UnloadedReference`, a new entity with an `identity` key has no hash before commit (`UsageError`), a chain view compares its latest state, and a moved alias raises `MovedSnapshotAccess`. `version` is a column and a change to an owned child bumps the root's version, so two snapshots of a row before and after a commit differ.
  - Why: Identity equality (type and key, Django and Rails) was rejected: `assert before == after` would pass after a change.
  - Rule: `==` does not compare children; comparing a whole aggregate is a test-kit helper (`platina.testing.contents`, #27).
  - Cost: Remaining cost: a new `identity` entity cannot be a set member or dict key before commit, and two new entities with equal values compare equal, so the engine and the planner identify new rows by object identity, never by `==`.
- **The key of an owned child is set by the parent** (#49): the child declares it with its own field specifier `parent_fk(lambda: Order)` (the final name, #9), it is not a constructor parameter, and the parent supplies it through `Order.items.add(Item(...))`. A child of a relation that is not owned keeps `fk(lambda: Order)`, an ordinary required parameter. A flag on `fk` (`fk(..., parent=True)`) was rejected: it would make one specifier mean two things, so the name differs ("configuration never changes meaning"). Rationale: in spike 0002 every owned child passed its parent's key by hand, and a child added to one parent with another parent's key was accepted by both checkers; without the parameter a new child cannot be created with another parent's key ("remove rather than detect"). Confirmed under both checkers by [spike 0006](../spikes/0006-parent-fk-and-column-operands.md).
- Owned children of a new root are written `insert(t, Transfer.legs.add(...), ...)`, and a relation that is not owned has no `add` (decided on #60, [ADR-0010](../adr/0010-writes-beyond-set.md)); seal checks `owns_many`, `parent_fk` and `aggregate_root=True` against each other ([ADR-0010](../adr/0010-writes-beyond-set.md)).
- A child never moves to another parent (#9): `.to()` on a `parent_fk` column is a `UsageError` at the call. Every way to re-point a child - a child update, a set change, `item.set(...)` - goes through `Item.order_id.to(...)`, so one check covers them, and `add` of a loaded child is a `UsageError` by the table of [ADR-0010](../adr/0010-writes-beyond-set.md), implemented by #13. Types still accept the call (spike 0006 O9); removing `.to()` by type would need another annotation for the key.
- **A column without a value raises when read** (decided in #76):
  - Rule: reading a column of a new entity that has no value yet - the `identity` key before commit (already [ADR-0010](../adr/0010-writes-beyond-set.md)), a server default, `version`, the parent key of an owned child the caller constructed - is a plain `UsageError` with `entity`, `field` and a `hint` (for the parent key, the parent's id: `order.id`); no new error class. The constructed child never shows its parent key, after `add` either: the receiver of `order.set(...)` or `insert(t, ...)` supplies it when the change is built, and the snapshots built from the change have it (`r.inserted(Item)`, the view of a later `chain` step, a later load; #13).
  - Equality, hash and other reads: `==` follows #54's rule with no exception and does not raise; the hash is not affected (the parent key is never part of the primary key); an event or `returning(...)` built from `item.order_id` is an explicit read and raises at that line; `repr()` does not raise and shows the column as unset (#9).
  - Later: `item.order` (a `many_to_one` over the parent key) on a new child has no rule of its own: it follows what a relation read on a new entity does: a plain `UsageError` (#11).
  - Rationale: one kind of state, one error - the same shape as the `identity` key rule. Filling the key on the constructed object would change a snapshot after construction, and the same `item.order_id` would raise on one line and work on the next. The parent is always in scope, since `add` takes only new entities and appears only inside `order.set(...)` or `insert(t, ...)`. No use case of spikes 0002 and 0007 reads the parent key of a new child (they read loaded rows, events or the child's own id). For `version`, starting without a value is the compatible direction: an error can later become a value, not the reverse.
  - Rejected: `UnloadedReference` (a new child is not a ref, and that class's hint is to load the row); filling the key on the constructed object when the change is built (breaks immutability, and a child added to two parents would need a rule for which key wins); leaving the parent key out of `==` (an exception to #54's rule that no use case needed). Cost: a constructed child and the snapshot later built for its row are not equal, as for a new entity with a server default.
  - Stubs (direction, for #27 and #50): a child inside `Order.stub(items=[...])` carries the root's key; `Item.stub()` on its own, without `order_id=`, has no value for it (the state of a constructed child, the same `UsageError` on a read), not an invented id; an explicit `order_id=` that differs from the root's is a `UsageError`. A stub is a loaded snapshot, so this is the one place where a loaded snapshot holds a column without a value; the read rule applies to it unchanged.
  - `@invariant(fields=...)` naming a `parent_fk` column, the primary key or the `version_column()` is a `SealError` (#9 part E3, maintainer 2026-12-01): `.to()` refuses each of them, so there is nothing to protect; a parent key has no value before `add` either. A method body that reads `self.order_id` falls under the read rule above.
- Open: `Order.stub(...)` keywords are not type-checked (#50).

**Dependent loads: declarative only, no generators**
- Decision: additional data needed is declared with `Load.when` (column expression) or `Load.after` (typed pure function). There is no way to request data with `yield` inside a use case.
- What the function returns ([ADR-0011](../adr/0011-row-set-loads.md), from #59 and [spike 0007](../spikes/0007-phase-1a-type-shapes.md)):
  - Rule: one ref (`E | None`), a `Sequence[E]` of refs loaded in one statement, or a row set `RowSet[E]` - `Entity.where(pred, /, *preds)`, the same object a set change and a set-level delete start from. Row sets are ordered by primary key and have no required `limit`.
  - Load arguments: Load arguments go on the result, `Load.after(fn).load(...)`, typed like `relation.load(...)`: the receiver fixes the entity, so both checkers reject a path of another entity (with the arguments in `Load.after(fn, ...)` itself the entity was solved from two arguments and needed an invariant path type, spike 0007 round 6); a result widened by a declared type or a union return is caught by seal (one entity per function, every path owned by it).
  - Stages and attempts: Nested paths and load arguments add no stage; the function runs again on every attempt, and a `now: Now` parameter binds by name to the use case's `Now` parameter.
- The boundary to partial loads:
  - Rule: what is expressible as SQL over the declared rows' columns and constants known when the declaration is written folds, with no stage of its own (a nested path, a partial load with a constant predicate, `Load.when`); what needs a per-run value (a parameter that is not loaded, `Now`), Python logic over loaded values, or a case `Load.when` does not allow is a `Load.after`, which always adds one stage after its inputs (independent functions share it; folding a function over unloaded parameters only into stage 1 is an optimisation that none of spike 0002's use cases would use, spike 0016). One row chosen by a key the caller has, whose absence is an error, is a ref parameter passed to `bind`, loaded in stage 1, not a `Load.after`. A date or date-time constant in a predicate of a load declaration is a `SealError` (it would be evaluated once, at import).
  - Limit: Different forms can still load the same rows and seal cannot tell them apart (a function body is opaque), so "one way per operation" rests on this documented rule here, and the date check is a detection, not a removal - the two bends ADR-0011 names.
- Rationale: generator use cases were a new function color. They could not simply be put into `chain`, the caller also had to become a generator, and since there is only one send type, the type of `wallet = yield ...` could not be inferred. Switching to declarations removes the color, makes parameter types (`Wallet | None`) precise, and fixes the number of round-trip stages of every use case at seal time.
- The expression form is allowed only when there is exactly one parameter of the same entity type (with two, seal error → points to `Load.after`). The condition and the match are column expressions, so they fold into a subquery with no extra round trip.
- In the function form, argument names bind to use case parameters (checked at seal), and a typed function is required: seal reads its return annotation, which names one entity of the registry, and checks every load argument against it ([ADR-0011](../adr/0011-row-set-loads.md)); a lambda cannot have one.
- `None` and `NotFound` are distinguished. If the condition is false, `None`; if the condition is true but the row is missing, `NotFound`. When absence is acceptable, state it explicitly with `missing="none"` - on `Load.when` and on a one-ref `Load.after` (a type error on a list or a row set; on a parameter that is not optional, a `SealError`).
- Cost: traversal of unknown depth cannot be expressed (§7.1).

**Recursive loads**
- Decision: `Load.recursive(...)` → `WITH RECURSIVE`. `max_depth` is required; `UNION` and the step limit end it on data with a cycle (#16: no `CYCLE` clause - a cycle is not an error, each row comes once, and the clause would keep a path per row).
- It folds into the stage of the one row its `start` relation belongs to. Each row comes once, and a row more than `max_depth` steps away is an error, because a tree cut short would look complete (#14).

**Scope of external effects**
- Decision: no effects of any kind are allowed inside use cases. External IO is possible only in `@process` handlers, and even handlers do not run use cases directly; they **return a description** (§8.4 job processing).
- Rationale: the moment effect requests (`Call(...)`) are allowed, the runner becomes an effect interpreter, and the anti-pattern of waiting for external IO inside a transaction opens up. Fixing two kinds, "pure (usecase) / impure (process)", fits the philosophy.

**Call syntax: `bind` + placeholder refs**
- Decision: a use case call builds a description with `uc.bind(...)` and executes it with `app.run(description, options)`. A ref (`Order.ref(id)`, `orders.by_number(n)`) is a placeholder that is an entity at the type level, and parameters injected by the runner have the default `INJECTED`.
- One marker (#48): every parameter the runner fills - an injected type or a dependent load - defaults to `INJECTED`, and no other parameter does (a `SealError` either way). `bind` given such a parameter raises `UsageError` (it is filled fresh on every attempt); a direct call must pass every parameter (`UsageError` naming the one left out). These parameters come last or are keyword-only, since they have a default. A second marker for dependent loads (`LOADED`) was rejected: for the caller both mean "do not pass this", and seal tells them apart from the annotation. The marker cannot live in the annotation alone (FastAPI's `Annotated[..., Depends(...)]` form): without a default the parameter stays required in `bind`, because `ParamSpec` cannot drop parameters (PEP 612; spike 0002 X5).
- Rationale: the previous proposal (`app.run(pay, order=Order.ref(id))`) had to change the parameter type from `Order` to `Ref[Order]` and drop `Now`, but ParamSpec cannot express such transformations, nor can run option keywords sit next to `**kwargs: P.kwargs` (PEP 612). If a ref is an entity at the type level, the signature of `bind` equals that of the use case and it is checked with ParamSpec alone. It is the same idea as JPA `EntityManager.getReference()`.
- A Finder is callable (`orders.by_number("A-1")`), so its argument is checked against the column type.
- `.set` and `.delete()` on a ref are also blocked with `UnloadedReference`. It is a write that reads no fields, so if left alone it would be a write that skips the load and the `@invariant` checks. A write without loading is stated explicitly as a set change `Order.where(Order.id == x).set(...)`.
- Cost: reading a field of a ref on the calling side is an error only at runtime (immediately and deterministically).

**Write syntax: `.set` for loaded rows, `insert` for new rows, `.delete()`** ([ADR-0010](../adr/0010-writes-beyond-set.md))
- Decision: one way per write operation. A loaded row is modified by passing field operations, as in `order.set(Order.status.to(PAID), Order.paid_at.to(now))`, and the owned children of a root through its relation operations `Order.items.add/remove/update` inside the same `.set`. A new row is written with `insert(entity)`, a new root with its owned children with `insert(t, Transfer.legs.add(...), ...)`. A loaded row is deleted with `.delete()`, a root with its owned relations. The rows of an owned relation are written only through the root; every other row is written directly, and a relation that is not owned has no write operations. Set changes take the same field operations (`Order.where(...).set(...)`).
- Rationale: thanks to the `Col[T]` descriptor, names and types are checked through `Column[Owner, T].to(v: T)` without codegen, and snapshots remain immutable at the type level too. Inserting and deleting are operations of their own, as creating and modifying are (ADR-0003): a new entity has no row to `.set`, and a delete has no field to pass. Writing owned rows only through the root keeps the root's `version` bump on every change of the aggregate; writing other rows directly removes the second way to insert them (`add` on any relation of a loaded parent, spike 0002 X3) and the second way to write a child (X11).
- Runtime rules where the types cannot reach (a new entity, a loaded snapshot and a ref have one type): `.set` on a new entity and a created entity never inserted are `UsageError`s; so are `.delete()` on a new entity, `insert` of a loaded snapshot and a direct write of an owned child, each at its call (ADR-0010's table); an `identity`-key root that declares `owns_many` is a `SealError` in Phase 1a.
- Alternatives considered and rejected:
  - Keyword style `.set(status=PAID)`: the type checker cannot catch typos in field names.
  - Assignment via `with order.edit() as o:` (returning Self): to allow assignment, collection field types must be `list`, so even `order.items.append()` on a snapshot passes type checking.
  - Immer-style `draft()`: there would be two ways to write, and type-level immutability breaks for the same reason as above.
  - `.set` on a new entity for its owned children (`insert(t) + t.set(Transfer.legs.add(...))`, #60 candidate A): needs a second runtime rule (`.set` on a new entity takes relation operations only); candidate B makes `insert` reject column and non-`add` operations by type (spike 0007).
  - The bulk `insert_all` for one root (spike 0002 use case 8): COPY runs outside the pipeline, so it cannot share the commit batch (§4.8).
- History: until ADR-0010 the write syntax was "a single `.set(Column operation)`", with `add` allowed on any relation and no insert of a root or delete of a root outside the bulk path.
- Cost: longer than assignment syntax, three verbs instead of one, and a list that collects column and relation operations for one `.set` is `list[Op[O] | RelOp[O]]` (the alias `SetOp[O]`). We chose "only one way" per operation and type safety over familiarity.

**Aggregate boundaries: `aggregate_root` and `owns_many`**
- Decision: aggregate boundaries are declared with `class Order(Entity, table="orders", aggregate_root=True)` and `items: Owned[list[Item]] = owns_many(...)` (no `owned=` flag; decided on #60). One declaration is used in five places: ① changes to owned children bump the root `version`, ② sequence numbers of `@event(aggregate=...)`, ③ module boundary checks, ④ which write operations exist (owned rows only through the root), ⑤ what `.delete()` of the root deletes. The child side of an owned relation declares its key with `parent_fk` (§4.2).
- Decided in [ADR-0010](../adr/0010-writes-beyond-set.md): ownership is one level deep (an owned child declares no `owns_many`, so a child update takes column operations only and a delete cascades one level); seal checks the declarations against each other - an `owns_many` over a plain `fk`, a `parent_fk` that no `owns_many` names, that two name or that targets another class, `owns_many` on a class without `aggregate_root=True`, and a class with a `parent_fk` that is an aggregate root, owns children or has a second `parent_fk` are `SealError`s; a `many_to_one` over a `parent_fk` (the child reading its root) is allowed. `parent_fk`, `owns_many` and `Owned` are the final names (#9).
- Rationale: when an edit screen handles an order and its items together, a change to only the items must still be caught by the optimistic lock across requests (JPA `OPTIMISTIC_FORCE_INCREMENT`). But applying this to every FK child would mean that merely adding a comment to a post updates the post row, which quickly becomes a hot row under the SERIALIZABLE default. So it is limited to children that belong to the aggregate.

**Partial loads of large aggregates**
- Decision: provide partial loads such as `Load(Order.items.count())`, `.exists()`, `.where(...)`. Writes do not require loading the whole collection: `add` needs no loaded child, `update` / `remove` need the child they name, and a root's `.delete()` removes its owned relations unloaded ([ADR-0010](../adr/0010-writes-beyond-set.md)); iteration and lookup require loading.
- How it is read (#14): the relation stays a `Sequence`, so the number is `len(order.items)` and the existence its truth value; an attribute `count` would hide `Sequence.count`. Reading a row that was not loaded is `RelationNotLoaded`.
- A partial `.where(...)` takes a constant predicate and folds into the stage of the row it continues (stage 1 under a parameter's own declaration). Filters that depend on a loaded value, a parameter or `Now` are row-set loads (`Load.after`, one stage more); replacing partial `.where` loads by row sets was rejected because every constant filter would then cost a round trip (§8.3). Date and date-time constants in its predicate are rejected at seal ([ADR-0011](../adr/0011-row-set-loads.md)).

**Marking Python-only invariants**
- Decision: protected fields are stated with `@invariant(fields=lambda: (Order.status, ...))` (references instead of strings). If a set-based update touches such a field, it is an error at seal time. Rules expressible in SQL are declared with `Check(...)` and pushed down to a DB `CHECK` constraint; set updates are allowed on such fields. A `parent_fk` column, the primary key or the `version_column()` in `fields=` is a `SealError`: `.to()` refuses each of them, so there is nothing to protect (#76, "Creation syntax"; maintainer 2026-12-01). So is a column with a `server_default`: a new row does not have it yet when its invariants run, so no insert could pass; such a rule is a `Check(...)` (ADR-0016). `fields=` takes a whole embedded value and a path, where `Index` takes only paths.
- When it runs ([ADR-0016](../adr/0016-when-an-invariant-runs.md), Proposed; #91): when a step returns, on every row its changes insert (all invariants) or update (those whose `fields=` a write touches), in the state after the step - the same in a direct call, in `c.run` and in `app.run`. Never on construction, on `.set` or on a stub. The method may read the columns `fields=` names and the row's keys; another column, `version`, a relation or an `identity` key, which a new row does not have, is a `UsageError`. `False` raises `InvariantViolation`, an exception of its own passes through, and neither is retried. A `@value` or `@event` has none.
- Escape hatch: `.set(..., unsafe_bypass="reason")`. The reason is kept in the ChangeSet and the audit log.

**Module boundary declaration**
- Decision: `Module("billing", exposes=[...])` in the package's `__init__.py`. An entity belongs to the module of the package where it is defined. Module boundaries of load declarations are verified at seal; the import level is verified by import-linter independence contracts generated by `platina contracts`.
- Rationale: import-linter already does import graph analysis well. There is no reason to build it ourselves.

**Seal stage ①** (#9 part E2, maintainer 2026-12-01; `platina.core.model.seal`). `seal_entities(registry)` evaluates the annotations and the specifier lambdas of a `Registry` ([ADR-0014](../adr/0014-explicit-registry.md)), checks the declarations against each other and returns the sealed entity map (`platina.core.schema.entities`). It raises `SealError` at the first violation, in a fixed order: each entity (annotations, columns, relations, then its indexes, checks and invariants in declaration order), each value, each event, then names and ownership across classes (`tests/unit/core/model/test_seal_order.py`). Seal does no I/O itself; the annotations and lambdas it runs are user code, so an import in them (a lazily imported name they read) happens there.

- **A class outside the registry** (ADR-0014)
  - Rule: a class a declaration reaches - an `fk` / `parent_fk` target, the `E` of `Id[E]`, a relation's entity, an embedded or event-field value, an event's aggregate root - is one of the registry; otherwise a `SealError` names the class and its module. The hint follows the cause: list the module in `App(modules=[...])`, or, for a nested or function-local class (a `.` in its `__qualname__`), declare it at module level.
  - Why: a declaration registers nothing; seal builds the registry from the app's modules.
  - Residual gap: an entity nothing names is silently absent (accepted, ADR-0014).
  - Pinned by: `tests/unit/core/model/test_seal_outside.py`.
- **Field declarations** (maintainer, 2026-12-01)
  - Rule: every column of an entity or a `@value` has a column type (the type mapping above); `length=` takes a `str` and is an `int` (not a `bool`) from 1 to 10485760; `enum_as=` takes an enum, and `"native"` waits for #70; `server_default=server_now()` takes a `datetime` column; `version_column()` is a non-null `int`; a `@value` field of an entity is `embedded(prefix=...)`, never `column()` or bare, and `embedded()` takes a non-null `@value` type; a `@value` holds no `@value` (a path has one level, ADR-0004).
  - Why: what seal accepts is what the operators check and what #25 can create. PostgreSQL 18.6 refuses `varchar(0)` ("must be at least 1") and `varchar(10485761)` ("cannot exceed 10485760").
  - Pinned by: `tests/unit/core/model/test_seal_fields.py`, `test_seal_values_events.py`.
- **Keys** (maintainer, 2026-12-01)
  - Rule: the primary key is never NULL - `Col[Id[Self]]` for `generated="uuid7"`, `Col[int]` for `"identity"`. The lambda of an `fk` / `parent_fk` returns an entity of the registry, and the column holds that entity's key type: `Id[T]`, or `int` when `T`'s key is `identity`. A `parent_fk` is never NULL. The `E` of any `Id[E]` field is an entity class, since `Id[E]` is an entity's key (§4.2).
  - Why: `Id[T]` ties a key to its entity only by type; the lambda decides at seal.
  - Pinned by: `tests/unit/core/model/test_seal_fields.py`.
- **Relations** (#9, comment on the relations part; [ADR-0010](../adr/0010-writes-beyond-set.md))
  - Rule: the evaluated annotation has the exact shape class creation requires (a name defined after the class hid it then); the annotated child is exactly the owner of `target` and of `order_by`; `via` is an `fk` or `parent_fk` of the declaring class referencing the annotated entity; `Rel[E | None]` exactly when the key is nullable; a collection's key references the declaring class - an `fk` under `one_to_many`, the `parent_fk` under `owns_many` (`one_to_many` over a `parent_fk` points to `owns_many`); `order_by` names a column or a path, not a whole embedded value.
  - Why: neither the types nor class creation see the other class (§ "Relation specifiers are typed by their key column").
  - Pinned by: `tests/unit/core/model/test_seal_relations.py`.
- **Events** (maintainer, 2026-12-01)
  - Rule: `@event(aggregate=...)` returns the event's own non-null `Id[R]` column, and `R` is an entity of the registry declared `aggregate_root=True`; an `int` aggregate column (an `identity` root) is a `SealError` in Phase 1a. An event field's type, `| None` allowed, has a row in the type mapping or is a `@value` class; any other (an entity, `bytes`, `list[str]`, a plain class, an enum whose values are not all `str`) is a `SealError`. The stored form of each is in [ADR-0018](../adr/0018-event-log-and-inline-projections.md); no type was widened. An event that is not `ordered=False` needs a root with a `version_column()`.
  - Rule (#23, ADR-0018): the key of an inline projection is a non-null `Id[E]` field of its event, or the declaration has `allow_hot_key="reason"`; it has the type of the target's key, which is `pk(generated="projection")`; the body takes the event alone; a new row of the target has a value for every column.
  - Why: widening later breaks nothing, and an event is hashed by its fields.
  - Pinned by: `tests/unit/core/model/test_seal_values_events.py`.
- **Names** (maintainer, 2026-12-01)
  - Rule: each entity has its own `table=`; a table name and the column names of a table, after the embedded prefixes, hold no NUL (U+0000); the column names are distinct, at most 63 bytes and not a PostgreSQL system column (`tableoid`, `xmin`, `cmin`, `xmax`, `cmax`, `ctid`).
  - Why: PostgreSQL truncates a longer identifier silently, and no identifier holds a NUL: in SQL text the NUL ends the statement (42601), and psycopg's `sql.Identifier` cuts the name at it silently (PostgreSQL 18.6, psycopg 3.3.9, 2026-12-01).
  - Pinned by: `tests/unit/core/model/test_seal_across.py`.
- **Ownership** ([ADR-0010](../adr/0010-writes-beyond-set.md) proposals 2 and 5)
  - Rule: each a `SealError` naming both declarations - an `owns_many` over a plain `fk`; a `parent_fk` that no `owns_many` names or that two name; `owns_many` on a class without `aggregate_root=True` or with an `identity` key; a class with a `parent_fk` that is an aggregate root, declares `owns_many` or has a second `parent_fk`. A `parent_fk` that targets another class than its owner is the relation rule above. `many_to_one(via=...)` over a `parent_fk` is allowed.
  - Pinned by: `tests/unit/core/model/test_seal_across.py`.
- **`.desc()` and `Ordering[O]`** (#9 part E3, maintainer 2026-12-01)
  - Rule: `Column.desc()` returns `Ordering[O]`, a column in descending order, for an `Index`. It has `Pred`'s shape - frozen, equal and hashed by its fields, no public constructor, covariant in its owner (declared) - but is not an operand and has no `.desc()` / `.asc()`; ascending is the bare column. Not exported. At the call `.desc()` follows the comparisons, in their order: a field of a `@value` / `@event` and a whole embedded value, then a column with no column type, are a `UsageError`.
  - Later: a query's `order_by` (§4.3) may take the same type; whether it checks the owner is #52's.
  - Pinned by: `tests/unit/core/expr/test_ordering.py`, `tests/unit/core/model/test_column_desc.py`, `tests/typing/pass_constraints.py`, `fail_constraints.py`.
- **Indexes and checks** (#9 part E3, maintainer 2026-12-01)
  - Rule: `Index(lambda: (...))` returns a non-empty tuple (empty is a type error too) of the entity's own columns and orderings: no whole embedded value (index parts with `.path(...)`), no column twice in any direction, at most 32 columns. `Check(lambda: ...)` returns a predicate over the entity's columns. One `Meta` repeats no index or check. Seal checks shape and ownership, not usefulness: an always-false check, an index of the key alone and a column compared with itself pass. An enum may be ordered; a text-stored one orders by its string.
  - Why: types do not check the owner (§ "Where the owner is checked"). PostgreSQL 18.6 refuses a 33rd column (54011) but accepts a column twice, two equal indexes and two equal checks; those mean nothing.
  - Pinned by: `tests/unit/core/model/test_seal_constraints.py`, `test_entity_meta.py`.
- **Invariants** (#9 part E3, maintainer 2026-12-01)
  - Rule: `fields=lambda: (...)` returns a non-empty tuple of the entity's columns; a whole embedded value and a path are fields (unlike `Index`); a parent key, the primary key and `version_column()` are not (`.to()` refuses them: nothing to protect), nor is a column with a `server_default` (a new row does not have it yet, ADR-0016); no field twice (a whole value and its part included). Seal stores method names and field paths; they run when a step returns (#91), set changes are stage ④'s (#83 / #33).
  - At decoration (`UsageError`): a non-callable `fields=`; anything but a plain function (`staticmethod`, `classmethod`, `property`, `cached_property`, `partial`, builtin); a coroutine or generator function (always true); a function marked twice. Types: `(self) -> bool`, at least one field.
  - Residual gap: `@invariant` on a module-level function has no effect; another wrapper around a marked function (a user decorator) hides it.
  - Pinned by: `tests/unit/core/model/test_seal_constraints.py`, `test_constraints.py`.
- **Annotations and lambdas** (maintainer, 2026-12-01)
  - Rule: seal evaluates every annotation; an undefined name, or a quote left once a type is evaluated through generics and `type` aliases, is a `SealError` (#9, comment on part C1). A specifier lambda runs at seal; any `Exception` it raises becomes a `SealError` naming the declaration and the original exception's type, with the original as `__cause__` and the lambda's file and line.
  - Pinned by: `tests/unit/core/model/test_seal_annotations.py`, `test_seal_lambdas.py`.

### 8.3 Consistency and transactions

**Default isolation level: SERIALIZABLE for Commands**
- Decision: use cases run under SERIALIZABLE by default and are retried automatically on serialization failure. The Query path is READ COMMITTED.
- Rationale: PostgreSQL states that applications using SERIALIZABLE must be ready to retry serialization failures (SQLSTATE 40001), and also states that the DB does not provide automatic retry because it cannot guarantee correctness. In most ORMs this retry is dangerous (side effects inside the transaction are repeated), but Platina's use cases are pure functions, so rerunning everything is safe.
- Effect: no separate feature such as "read-set version validation" is needed. SSI prevents write skew.
- Escape hatch: `@usecase(isolation=REPEATABLE_READ)` + `version` escapes SSI's read/write-dependency failures (write skew). There is no escape hatch from the same-row 40001 ("concurrent update") on a row that concurrent commands update: neither REPEATABLE READ nor a `lock="for_update"` profile avoids it; the profile only makes the conflict surface at the load stage ([ADR-0005](../adr/0005-hot-rows-under-serializable.md), from spike 0002; spike 0003 measured that the profile does not reduce the failures; whether `lock=` stays is decided in #64). **READ COMMITTED is not allowed for Commands.** Each statement of the load plan would have a different snapshot, breaking the premise that "the loaded snapshots show a single point in time". REPEATABLE READ does not prevent write skew, so if there are rules based on the read set, the use case must stay on SERIALIZABLE.

**Retry policy**
- Decision: 40001 and 40P01 are always retried, and so is a 53200 that SSI raises, told from any other 53200 by the server's source file `predicate.c` ([ADR-0022](../adr/0022-retry-when-ssi-has-no-room.md), #74). 23505 only for use cases that explicitly set `on_unique=True` (23505 on the run ID tables is handled separately as the idempotent path). At most 4 attempts, exponential backoff + full jitter (base 10ms, cap 200ms), each retry starting again from the load.
- Rationale: the PostgreSQL documentation advises that serialization failures can always be retried, but other codes such as unique violations may be permanent errors and need more care.
- 57014 (`statement_timeout`) is not retried: `timeout=` is the caller's limit for the whole run, so a retry after it expired would spend more than the caller allowed. The deadline and a 57014 before `COMMIT` both raise `RunTimeout` ([ADR-0008](../adr/0008-run-timeout-budget.md); #61). No `lock_timeout` option and no retry of 55P03 for now (revisit with #64); a user who sets `lock_timeout` gets `DatabaseError(55P03)`.
- This retry loop and the job runner's domain exception retry (`retry_later`, §8.4) are separate.

**Commit order within a single use case**
- Decision: ① set-based changes (in declaration order) → ② row-level changes in the order of a **topological sort of the FK and unique key dependency graph** → ③ inline projections → ④ outbox → ⑤ run result record. Statements with the same table, operation and column set are batched together (§10.7).
- Rationale: Hibernate's ActionQueue executes SQL in a fixed order, which applies batching automatically, but the fixed order has a trap: when emptying a collection and inserting new rows, the INSERT runs before the DELETE and causes a unique violation. So a change that frees a unique key value runs before a change that takes that value.
- Cycles (e.g. two rows swapping unique values) are reported as an error, pointing to `DEFERRABLE INITIALLY DEFERRED` constraints.
- A root's `.delete()` (one statement deleting its owned relations by the root key and the root) is set-level SQL but is planned in ②, as a node of the row-level graph: it must follow every change that removes a reference into the aggregate's tables, which ① would run too early ([ADR-0010](../adr/0010-writes-beyond-set.md); edges in §10.7).
- Overlap handling: set updates bump `version`, so if one overlaps with an entity update of the same row, it is reported as `IntraUsecaseConflict` (a programming error), which is not retried. The delete of an aggregate is not a set change in this sense: an operation on an owned child of a root the same use case deletes is dropped from the plan when it comes from an earlier chain step, and is `ConflictingWrites` or a `UsageError` within one step ([ADR-0010](../adr/0010-writes-beyond-set.md)).

**Composition: steps only via `chain`**
- Decision: there is one way to connect steps: `with chain(order, wallet) as (c, order, wallet):`. The returned values are views pointing to the latest state of the chain, rebound to the same names to hide the originals. `+` is used only within a single step; step call results (`StepResult`) have no `+`, so `+` between steps is a type error. Aliases created before the chain are blocked by move marks (`MovedSnapshotAccess`). Views that have left the block allow only reads; `.set` and `.delete()` are `ChainClosed`.
- History:
  1. Merge with `+` and connect manually with `order.apply(changes)`: forget it and you silently read the previous value. Rejected.
  2. Automatic connection as an option: the same code would mean different things depending on configuration. Rejected.
  3. `+` (conflict detection by read tracking) + `chain`: when a value is passed as an argument, as in `charge(wallet, order.total)`, the read happens in the outer scope and is not tracked. Detection cannot block it completely. Rejected.
  4. `chain(order=order)` keyword + `c.order`: turning keyword names into attributes cannot be expressed in types, so `c.order` becomes `Any`. Rejected.
  5. **Current proposal**: positional arguments typed with TypeVarTuple, and rebinding the same names structurally hides references to the originals. The remaining alias mistakes are caught precisely by move marks.
- Why writes outside the block are blocked: such a change does not go into `c.changes` and silently disappears. Reads are harmless, so they are allowed.

**2 round trips**
- Decision: 1 load batch (BEGIN, run ID claim, load stage 1) + 1 commit batch (writes, projections, outbox, result record, xid query, COMMIT, LSN query). Load stages increase only when there is a `Load.after`. `insert(...)` and `.delete()` are row changes of the commit batch; only the bulk `insert_all` (COPY) runs outside it (§4.8).
- Rationale: a libpq pipeline does not execute later statements if an earlier one fails, so putting COMMIT in the same batch is safe. The wider window of unknown outcome is covered by the run ID. The shield covers the whole commit batch.

**Run ID: idempotency and commit-outcome resolution unified**
- Decision: every `app.run` gets a run ID (the caller's idempotency key, or an automatic uuid7 if none). The first statement **INSERTs into `run_claim` without a lookup**, and for a caller key the commit batch INSERTs the result into `run_result`. If the outcome is unknown, rerun with the same run ID: if it committed, 23505 → the stored result (caller key) or the result in the runner's memory (automatic ID); if it is in progress, wait on the unique key; if it was rolled back or lost, it runs as is.
- History:
  1. Obtain the xid before commit, and on disconnect resolve with `pg_xact_status(xid)`: on failover, an xid that was not replicated can be reused by another transaction on the new primary, risking reading someone else's commit as our own success. The workaround of also checking the timeline ID was unclear to mean the same thing on managed services (Aurora, etc.).
  2. **Current proposal**: idempotency and commit resolution are handled by a single run ID. It reuses the already designed "concurrent requests with the same key" path, so there is no new mechanism, and xid resolution and failover concerns disappear.
- Why INSERT without a lookup: ① if the second request of a double click ran the business logic first, it would see an order that is already PAID and raise `AlreadyPaid`. The duplicate check must come before the business logic. ② "Look up, and INSERT if absent" runs into the internal table rule below.
- Why the result is INSERTed into a separate table instead of UPDATEing `run_claim`: an UPDATE reads the index to find the row and recreates the same false conflict (observed in [spike 0003](../spikes/0003-ssi-internal-tables.md), though far less often than look-up-then-INSERT).
- Fingerprint (#58): for a caller key, `run_result` also stores a fingerprint of the call (the use case's registry name and a canonical serialization of the bound arguments; not the code version) and the 23505 replay path compares it: the same key with other arguments raises `IdempotencyKeyReuse` instead of returning another request's result. It is never read inside the claiming transaction - spike 0003 measured that reading `run_claim` there fails 72-78 % of attempts and turns the waiting duplicate's 23505 into a 40001. A duplicate that arrives while the first run is in progress waits on the claim as before and is compared after it.
- Cost: one INSERT row per command (two with a caller key) and periodic cleanup. The `returning` value and the bound arguments of a caller-key run must be serializable (an argument that is not is a `UsageError` from `app.run`). The LSN of a token obtained through replay is queried fresh.

**Internal append-only table rule**
- Decision: internal tables such as `run_claim`, `run_result`, the outbox log, the job tables and consumer checkpoints are **not read inside SERIALIZABLE transactions.** The only thing a SERIALIZABLE transaction does with these tables is INSERT; reads happen in a separate READ COMMITTED transaction. Updates happen only outside SERIALIZABLE: consumer checkpoints (REPEATABLE READ) and job leases (short READ COMMITTED transactions). `run_claim`, `run_result` and the outbox log are never updated. The internal schema's version table is updated only by the command that applies the schema, never by a run ([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md)).
- Rationale: PostgreSQL's SERIALIZABLE takes read locks per B-tree leaf page. With ever-increasing keys like uuid7 or sequences, every INSERT lands on the rightmost leaf page. Transactions that read that page form cycles in which each invalidates the others' reads, and SSI breaks them with serialization failures. As a result, unrelated commands fail and are retried (72-78 % of attempts when the claim table is read, spike 0003). A read that the planner turns into a sequential scan (a small or empty, analyzed table) takes a relation-level lock instead, which conflicts with every write to the table ([spike 0003](../spikes/0003-ssi-internal-tables.md)).
- Application: the run result record (INSERT instead of UPDATE), job completion record and fencing (`run_claim` INSERT with the job ID as the run ID), and consumer log reads (separate transaction) all follow from this rule.
- Confirmed ([spike 0003](../spikes/0003-ssi-internal-tables.md), independently reproduced): the unique check of an INSERT takes no such read lock - also for a key that was inserted and rolled back before, or that a concurrent claimant holds - and INSERT-only claims caused no serialization failure under load, while reading the table inside the transaction failed 72-78 % of attempts. The fencing outcome (wait, then 23505 or proceed) also depends on the table not being read: when two claimants both read the ID first, the waiting one gets 40001 instead of 23505.

**The roles of version**
- Decision: the `version` column is used for the following four things.
  1. Optimistic locking across requests: `Order.ref(id, expected_version=v)` → `VersionMismatch`. There is no transaction spanning the two requests, so it prevents the lost update that the DB cannot detect.
  2. Event ordering: the sequence number of events within the same aggregate.
  3. Overlap detection within a use case: when a set change and a row change touch the same row.
  4. Coexistence with other ORMs: bumped by a DB trigger so that writes by the other ORM are also subject to optimistic locking.
- Correction: the earlier `StaleSnapshot` ("version mismatch in REPEATABLE READ mode") was dead code. Under REPEATABLE READ, modifying a row that was updated concurrently makes PostgreSQL raise 40001 first. Its place is taken by `VersionMismatch` of the cross-request lock.

**Identity of a run: each question has its own answer**

| Question | Basis | Where used |
|---|---|---|
| Did it commit? | Run ID | Idempotency, rerun after connection loss during COMMIT or failover |
| How far has the consumer got? | xid | outbox watermark, read-your-writes for async projection queries |
| Has it been replicated? | WAL LSN | Replica routing (replay LSN is monotonically increasing, so the app caches and compares it) |
| What came first? | version | Event ordering within the same aggregate |

- The consistency token is the pair (xid, LSN). The xid is queried inside the commit batch. When the result was obtained through replay, the LSN is queried fresh, and if the xid was lost in an automatic-ID replay, `pg_current_xact_id()` at that moment is used as a conservative upper bound.

### 8.4 CQRS and events

**Projections: inline by default, target and key declared, body is field operations only**
- Decision: `@projection(on=E, into=Target, key=E.field)`. The body only returns field operations on that target row. For inline, the key may only be an entity ID field of the event; derived keys such as dates or constants are rejected at seal (run async or `allow_hot_key="reason"`).
- Rationale: the primary target is small teams that start without a broker, so strong consistency is the default. But combined with the SERIALIZABLE default, every payment converges on global aggregate rows such as daily revenue. If only the key were declared and the body could upsert with any key, this rule could be bypassed, so the target and the key were moved into the declaration.
- This rule filters only the obvious cases. Entity IDs can also be hot, such as `store_id` or the ID of a popular product, so each attempt reports its projections and the refused ones (§10.10).

**Aggregates and ordering of events**
- Decision: `@event(aggregate=lambda: E.order_id)` declares only which aggregate an event belongs to, and the engine fills in the sequence numbers (aggregate version, position within the transaction) at commit. For `emit_each` on set changes, they are filled from the result of `UPDATE … RETURNING id, version`.
- Rationale: the earlier proposal of writing `order_version=order.version + 1` by hand on the event was a place to make mistakes. When two steps in a chain each emit an event, the numbers diverge (there is only one UPDATE, so the DB does +1), and emitting an event without modifying the aggregate row sends out a wrong number.
- When only an event is emitted without modifying the aggregate row, **bumping the version is the default**. To guarantee ordering, that aggregate row must become the serialization point. In this case the aggregate must be an entity of the event's own module (rows of other modules cannot be written). Notification-style events that do not need ordering, or events that use an ID from another module as the aggregate, are declared with `ordered=False`: their version is 0, and the row is not written.
- As built (#23, [ADR-0018](../adr/0018-event-log-and-inline-projections.md)): the aggregate version is the root's `version` after the commit. The bump is part of the statement that appends the events. A root that has no row is a `NotFound`, and a deleted root's last event has the version after its last one.

**Consistency token API**
- Decision: `result.token` is the (xid, LSN) pair as an opaque string. The LSN is obtained with `pg_current_wal_insert_lsn()` right after commit. `query(..., after=token)` uses the replica if its replay LSN is greater than or equal to the token LSN, otherwise the primary. async projection queries decide by whether the consumer watermark has passed the token xid. By default there is no waiting and it falls back to the primary; waiting is possible with the `wait_ms` option.
- The WAL position used is the **insert position**, not the write position (`pg_current_wal_lsn()`). With `synchronous_commit=off`, the write position can lag behind the commit record.

**outbox log and consumer checkpoints**
- Decision: the outbox is an **append-only event log**, and processing state lives on the consumer side. Each row records an xid and a sequence, and consumers read only rows with `xid < pg_snapshot_xmin(pg_current_snapshot())`, i.e. only events of transactions that have definitely finished. Log reads happen in a separate READ COMMITTED transaction (internal table rule).
- The table is `platina_internal.event_log` with the key `(xid, seq)`, its only index, and is not partitioned ([spike 0014](../spikes/0014-outbox-log-cleanup.md)). `platina expire-events --days 30`, or `platina.migrate.expire_events(dsn, older_than=...)`, removes old events in batches, the oldest transactions first, and ends at 10,000 events of which none is old (after a dump was restored into another cluster the new events come first, so the restored ones stay as long as 10,000 events that are not old come before them: in a busy app until the new cluster has counted as many transactions as the old one had; delete them once by hand). It keeps every event that a consumer has not applied, also one that stopped or that no worker runs any more (`platina consumers forget`).
- `(xid, seq)` is only the processing order, not the semantic order. If order within the same aggregate matters, use the events' sequence numbers.
- Correction: the earlier proposal claimed to be "INSERT only" yet UPDATEd lease columns, and the sequence watermark skipped lower numbers that committed late. The xid watermark does not move past a transaction until that in-progress transaction finishes.
- Trade-off: a single long-open write transaction holding back xmin delays every consumer by that much. This delay is exposed as a metric.
- Because the log is truly append-only, it can follow the column conventions of the Debezium Outbox Event Router, and switch to CDC when throughput grows. The general recommendation is to introduce CDC when polling latency or DB load has become a measured problem.

**async projection consumer**
- Decision: one serial consumer per projection. The effect and the checkpoint are committed together in a **REPEATABLE READ** transaction, applied exactly once. A poison message is not skipped; the consumer stops and alerts.
- The checkpoint is a row of `platina_internal.consumer` (`name`, `xid`, `seq`, `moved_at`; [ADR-0020](../adr/0020-consumers-of-the-event-log.md), #31). Its statement fails when the consumer is not where the worker read it, or was removed meanwhile, so of two workers one writes and the other reads again; there is no lease. After a lost connection the checkpoint says what was committed.
- **A copy of the database** made with `pg_dump` or logical replication has checkpoints and events with transaction IDs that its server has not reached: a consumer stops there and says so. To move to a copy: end the runs, let the consumers of the original catch up (`platina consumers list` says 0), and in the copy run `TRUNCATE platina_internal.event_log, platina_internal.consumer` before the first run. `pg_upgrade` and physical copies keep counting and need nothing.
- Rationale: projection effects are commutative field operations such as `.add`, and there is one consumer per checkpoint, so SERIALIZABLE is not needed. Running under SERIALIZABLE would cause false conflicts between consumers on the checkpoint table. Skipping would corrupt the read model.

**Job processing: the two-tier pipeline for then and @process**
- Decision:
  - **Log reader**: one per handler. It reads without gaps using the xid watermark, INSERTs into the job table `platina_internal.job`, and writes its checkpoint in the same statement. `then` INSERTs its job in the run that names it: it has one reader, so the detour through the log would only write it twice ([ADR-0021](../adr/0021-jobs-of-then-and-process.md), #32).
  - **Worker**: takes a lease with `SKIP LOCKED` in a short READ COMMITTED transaction, and does external IO outside the transaction.
  - **Dispatcher**: runs the use case returned by the handler with the job ID as the run ID. The first statement, the `run_claim` INSERT, is both the completion record and the fencing. If a lease expires and two workers finish the same job, the later one gets 23505 and does nothing. If the handler returns `None`, only `run_claim` is committed.
  - **Ordering**: for each handler and aggregate key, only the earliest job can be in progress. A take looks at the first 200 due jobs. When many of them wait for an earlier one of their key, they are put aside, and the end of a job brings the next one back.
  - **Failures**: trouble with the database is retried with backoff, without a limit; what a handler raises within its `retry=`. Exceptions of a use case go to dead-letter immediately by default, and are retried later only when the exception type declares `retry_later=RetryLater(max_attempts, within)` (beyond the limit: dead-letter). When the head job goes to dead-letter, later jobs with that key are blocked too. A "blocked keys" metric and resend/skip tooling that leaves an audit record are provided.
  - **@process returns a description.** It does not call `app.run`. External calls use the `ctx.idempotency_key` provided by the framework. For external APIs that do not accept an idempotency key, write the handler to query the state first, then decide.
- History:
  1. One worker per consumer + ordered checkpoints applied to every consumer: slow external IO capped throughput at the number of partitions, and a single poison message blocked everything behind it.
  2. Handlers call `app.run`, with the idempotency key built from (event, handler, use case): if, after the approval use case committed on the first delivery, the external API returned an "already approved" error on redelivery, a cancellation use case with a different key would run. That was a hole. The workaround of putting a call sequence number into the key broke with deployments or branch changes.
  3. **Current proposal**: the handler returns a description, and the dispatcher commits it in one transaction with the completion record. After commit there is no redelivery, so no DB-side key design is needed. The remaining window (failure after external IO, before commit) is covered by the external idempotency key.
- Rationale: if a lease is held while waiting for external IO, the transaction stays open holding an xid and the entire log reader stalls. If the completion record were written as an UPDATE `WHERE lease_token = $n`, the job table would be read inside the SERIALIZABLE use case transaction, violating the internal table rule. So fencing is done with a unique INSERT. At first there was a separate `job_done` table, but when the dispatcher uses the job ID as the run ID, there would be two unique INSERTs doing the same job as `run_claim`, so they were merged into one.
- `then` use cases run under SERIALIZABLE with use case semantics unchanged.

**Batch checkpoint storage**
- Decision: a batch-checkpoint table in the same DB, in the internal schema ([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md)). The cursor is updated in the same transaction as each chunk commit, so on restart processing resumes exactly from the next chunk.

### 8.5 Tooling and ecosystem

**Schema source for codegen**
- Decision: for entity tables, the Python entity definitions are the source of truth. TypedSQL type inference is performed with prepared statement describe against a temporary database with the migrations applied, which `platina gen` creates on the server of `--dsn` and drops again; a project without `migrations`, or `--existing`, takes the database as it is ([ADR-0019](../adr/0019-query-path-and-generated-queries.md)). **Generated code is committed to the repository**, and CI only checks that it is up to date with `platina gen --check`, which needs no database: the generated module has a digest of the SQL and of the declared tables it names, and one of its own text. Migrations that lag behind the entities are an error of `platina gen`.
- Rationale: Prisma TypedSQL needs a connection to a running DB when generating types, and requests that this constraint is inconvenient in stateless CI come up repeatedly. sqlc also added DB-based analysis because static analysis alone has limits in inferring types of complex queries.

**Schema tooling: SQLAlchemy Core + Alembic hybrid (optional extra)**
- Decision: the query compiler and the execution engine stay independent, and **DDL generation, catalog reflection and migrations are handed to SQLAlchemy Core and Alembic.** The entity registry is converted to SQLAlchemy `MetaData` to use Alembic autogenerate. This is needed only for `platina migrate`, `pull` and drift checks, so it lives in the optional extra `platina[migrate]`, and the runtime core does not depend on SQLAlchemy.
- History: at first we decided to implement our own migration tool, reasoning that "Alembic is tied to SQLAlchemy metadata and does not fit a standalone ORM". But the rationale for not using Core (§8.1) was wrong, and it became clear that the work Core actually saves is not query compilation but DDL, reflection and migrations, so the decision was reversed. When MySQL is added, we also get this work for free.
- Risk: fidelity of the conversion. The weak spots of Alembic autogenerate overlap with features of this design. ① `renamed_from` hints (autogenerate does not detect renames → plan to turn drop+add into a rename with the `process_revision_directives` hook), ② `Check` declared with lambdas, ③ `version` triggers (Alembic does not handle triggers → evaluate third-party PG object support), ④ expression and partial indexes, ⑤ framework internal tables (especially partitions). Whether these five round-trip is a spike item (§9). Result ([spike 0004](../spikes/0004-alembic-round-trip.md), §9.3): columns, tables, foreign keys, composite unique keys and expression indexes round-trip. ① works for columns only with a rewrite that also builds the downgrade (Alembic's reverse of a rename loses it) and orders renames first; a table rename leaves names derived from the table behind, and any rename leaves PostgreSQL 18's NOT NULL constraint names behind. ② and ④: a CHECK or partial-index change is detected only when its name changes with the expression (for a CHECK also only with Alembic's opt-in `checkconstraint_byname` plugin); expression indexes give no false diffs. ③ works with Alembic's own extension points (custom operations and a comparator plugin), without a third-party package; drift is detected by trigger name and function body only. ⑤ does not round-trip: partitions created outside migrations (partitioning was assumed for the experiment, not decided) are proposed for drop and the downgrade cannot re-create them; the partition scheme and `xid8` columns are not compared. The same reflection gaps (`xid8`, CHECK bodies, partial-index predicates, NOT NULL names) also limit `platina pull` and the drift comparison, not only `migrate`. Of the choices this leaves, [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md) decides the naming rule (#25); renames of indexed columns with the other fidelity gaps are #70's (Phase 2, §9.6).
- **`platina migrate`** ([ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md), Proposed; #25): `new "message"` writes an Alembic revision from the difference between the database and the declarations, `up`, `down` and `status` apply it, take it back and show it; the project is named in `pyproject.toml`, `[tool.platina]` with `app = "shop.app:app"` and `migrations = "migrations"`. The names join their parts with two underscores (`ix__orders__user_id__created_at_desc`), and a check's name ends in a hash of its condition, so a changed condition is seen. A table that no entity declares is named and never dropped. A project with an Alembic environment of its own passes `autogenerate_options(entities)` to `context.configure`.
- **The drift check** (`platina.migrate.drift.compare_schema`) creates the declared tables in a scratch schema, in a transaction that is rolled back, and compares PostgreSQL's descriptions of both sides. It finds what Alembic does not, such as a `CHECK` changed by hand under its name. For a database that Django or SQLAlchemy migrates it asks only whether the declared part is there, and reports a required column that no entity knows.
- **Internal tables are the exception** ([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md), #63): the core ships their DDL as versioned SQL in a dedicated schema, which Alembic autogenerate does not compare with its defaults (it compares only the connection's default schema) - unless that schema *is* the connection's default schema, through `search_path` or a role of the same name (`"$user"`), and then it is compared and proposed for drop; Platina's Alembic integration therefore refuses to autogenerate in that case, with an error that says how to fix it, and `platina check` reports it too. Nothing runs DDL at startup: `platina internal-schema apply` applies it (`print` writes the SQL, `version` compares; `platina.migrate.apply_internal_schema(dsn)` is the same as a function), and `platina[migrate]` users call it as an Alembic operation from their own history. There is no separate startup check: a `42P01` / `42703` / `42501` from any internal-table statement (the claim INSERT is the first) becomes a `DatabaseError` whose hint names the command or the grant, and `platina check` compares the versions. The schema is `platina_internal`. `run_claim` and `run_result` are not partitioned ([spike 0013](../spikes/0013-run-id-table-cleanup.md)): dropping a partition waits for every open run and holds back every new one, and a run whose ID belongs to no partition fails. Their keys are text compared byte by byte: an automatic ID is its uuid7, so that a range of the key is a span of time, a caller's key is stored behind `key:` and a job's ID behind `job:`. The downgrade is forward-only; a released step is never changed, and a later one keeps the release before it working, so that a database may be ahead of the library during a deploy.
- Rationale (for reference): Atlas has an Apache 2.0 core but is open core, and in October 2025 with v0.38 it moved migration linting to a paid tier. sqldef manages the schema with a single SQL file, but it is a Go binary, which breaks the experience of finishing with a single `pip install`.

**Pydantic integration**
- Decision: the core does not depend on Pydantic. Entities and DTOs are our own immutable classes (slots) and frozen dataclasses. The `platina-pydantic` plugin generates Pydantic models for API responses from projection and TypedSQL results.

**Django adapter: not built**
- Decision: no adapter that compiles load plans into Django QuerySets is built. Coexistence is solved with `platina pull` (DB catalog → entities) + `version` triggers, with no distinction between Django and SQLAlchemy.

### 8.6 Async and runtime

**Minimum Python: 3.14** (3.14.1, [ADR-0015](../adr/0015-python-3-14-1-floor.md))
- 3.14.0 is excluded: its `annotationlib` evaluates less of an annotation that names something not defined yet, so an entity with `Col[Annotated[Later, ...]]` is refused, with an error that blames its key.
- Rationale: psycopg 3.3 supports writing safe queries using Python 3.14's t-strings. From 3.14, deferred evaluation of annotations is the default. The free-threaded build dropped its "experimental" label in 3.14 with the acceptance of PEP 779. Since 3.15 was released on October 9, 2026, it is reasonable for a new library coming out in 2027 to require 3.14+.

**Driver: psycopg 3.3+ only**
- Rationale: it provides both sync and async interfaces (required to keep the sync runner first-class) and supports pipeline mode, COPY and t-strings. asyncpg is fast but async-only, so a sync runner cannot be built on it.
- Dependency: `psycopg[pool]>=3.3`, without a bundled libpq: an application installs `psycopg[binary]` or a system libpq 14+ ([ADR-0013](../adr/0013-psycopg-driver-replies.md)). The runners add `anyio` (#19).

**MySQL: support planned, timing undecided**
- Decision: we plan to add a MySQL (and MariaDB) dialect on top of the compiler's dialect layer. The timing will be decided after the PostgreSQL implementation stabilizes.
- Practical constraints: MySQL still does not support `RETURNING`, and the feature request bug is open against 8.x and 9.x. It also has no data-modifying CTEs. MariaDB, on the other hand, has supported `INSERT … RETURNING` since 10.5 and added `UPDATE … RETURNING` in 13.0 GA.
- So MySQL is supported in a **reduced-feature mode**.

| Feature | PostgreSQL | Replacement in MySQL |
|---|---|---|
| Set change + outbox in one statement | Data-modifying CTE | Obtain target IDs with `SELECT … FOR UPDATE` → `UPDATE` → outbox `INSERT` (3 round trips) |
| Identifying conflicting rows in chunked updates | `UPDATE … RETURNING` | Preceding `SELECT … FOR UPDATE`, then compare |
| Sending the load plan at once | libpq pipeline | Sequential execution (or multi-statement, depending on the driver) |
| Consistency token | WAL LSN | GTID |
| SERIALIZABLE by default | SSI (optimistic, 40001 retry) | InnoDB is lock-based and behaves differently → MySQL default decided separately |
| Recursive loads | `WITH RECURSIVE … UNION` with a step limit | the same (8.0+) |

- Not yet decided: the MySQL driver (both sync and async are needed), the default isolation level on MySQL, and whether MariaDB is grouped into the same dialect as MySQL or kept separate.

**trio: not supported; own wire protocol: not done**
- Rationale: the official psycopg documentation covers the asyncio interface and gevent support. A PR for anyio support was once proposed, but the maintainer has stated that Trio support work will not be done without sponsorship. The trio-specific drivers are roughly triopg (unmaintained notice) and pgtrio, a pure Python implementation, which are hard to build on.
- Why we still write against the anyio API: for the cancellation semantics of cancel scopes and shields. The backend is fixed to asyncio.

**free-threaded Python**
- Decision: the core (sans-IO, immutable snapshots) includes 3.14t as a CI target. Official support for the sync runner + threads combination is deferred until psycopg-binary ships free-threaded wheels.
- Rationale: as checked on PyPI on 2026-11-24, psycopg-binary 3.3.9 has only cp310 to cp315 wheels and no free-threaded (`cp3xxt`) wheels. asyncpg 0.32.0 provides cp314t wheels.

---

## 9. Experiment plan (to confirm before the prototype)

Over five rounds of review, the comments moved steadily down into implementation details. The remaining questions cannot be answered by documents; only experiments can answer them. In particular, with SSI interactions, both reviewers and the designer repeated the same kind of mistake on paper. So the following four experiments come before implementation.

### 9.1 Type stub spike (top priority)
The whole syntax of §4 depends on this. Without an implementation, run the pass and fail files of §11.8 through pyright and mypy with stubs alone. Result: [spike 0001](../spikes/0001-type-surface.md) (independently reproduced in three rounds; the probes added after round 3 are recorded as not reproduced), ADR-0003, ADR-0004. Follow-up: [spike 0006](../spikes/0006-parent-fk-and-column-operands.md) (independently reproduced) confirms the parent-set key of owned children (#49) and the comparison operands (#51).
- [x] `Col[T]`: class access `Column[T]`, instance access `T` - holds; class access is now `Column[Owner, T]` (ADR-0004)
- [x] Constructor: does `__set__(self, instance: Never, value: T)` give constructor parameter types while blocking assignment? If not, typed creation functions in a generated module - holds at step 1, on an `Entity` base class; creation is `Order(...)` (ADR-0003)
- [x] `with chain(a, b) as (c, a, b)`: does TypeVarTuple preserve the type of each name? - holds
- [x] `bind`: name and type checking with ParamSpec, omission of `INJECTED` defaults - holds (the seal rule for `INJECTED` defaults is decided in #48, §4.5)
- [x] Embedded paths (`Order.total.amount`) and value object operations (`Wallet.balance.add(Decimal)`) - not as written; `Order.total.path(Money.amount)` with owner-typed columns holds, increments go through the path (ADR-0004)
- [x] Is `+` between `StepResult`s an error; Finder argument types - holds

### 9.2 SSI concurrency experiment
Measure the rate of false conflicts (serialization failures) under concurrent execution on real PostgreSQL. Result: [spike 0003](../spikes/0003-ssi-internal-tables.md) (independently reproduced in three rounds); ever-increasing entity keys: [ADR-0007](../adr/0007-ever-increasing-entity-keys.md) (Proposed).
- [x] Does the run ID `run_claim` INSERT (uuid7) alone produce no false conflicts? (assumption: the unique check of an INSERT does not create read locks) - holds: no read lock on the internal tables (also for a reused or contended key), no serialization failure under load
- [x] Control group: do conflicts actually occur with the "look up then INSERT" and "INSERT then UPDATE" approaches? (confirming the rationale of the rule) - partly: look-up-then-INSERT fails on 72-78 % of attempts; INSERT-then-UPDATE conflicts by the same mechanism but on about 0.1 % of attempts or less
- [x] `run_claim` fencing with the job ID as the run ID (waiting and 23505 behavior on concurrent completion), retry rate of inline projections - holds: the second claim waits, gets 23505 after a commit and proceeds after a rollback (while `run_claim` is not read); disjoint projection keys add no retries, a popular key does (about 27 % of attempts under Zipf, 80 % for one key)
- [x] Behavior in the early state when tables are small (table-level locks) - partly: relation-level locks come from sequential-scan plans (small or empty analyzed tables), not from size; the internal tables are not affected
- [x] Throughput and retry rate of the SERIALIZABLE default on representative workloads (compared with REPEATABLE READ + version) - holds: uniform access within about 10 % of REPEATABLE READ's throughput and at most 1.007 attempts per commit; under skew the retries are mostly same-row conflicts both levels share; REPEATABLE READ broke a write-skew invariant
- [x] One hot row ([ADR-0005](../adr/0005-hot-rows-under-serializable.md)): retry rate, `RetryExhausted` rate and `57014` rate with and without `lock="for_update"`, on the durable profile - measured: about 31-41 / 75-78 / 90 % of attempts fail at 8 / 32 / 64 workers and 7-10 / 35-41 / 64-69 % of commands end in `RetryExhausted`, the same with and without `lock="for_update"`; no `57014` at a 2 s timeout. The comparison of ADR-0005's candidates for genuinely hot rows is not part of 9.2: it is #64, which uses this measurement as its baseline

### 9.3 MetaData → Alembic round trip
Convert the entity registry to SQLAlchemy `MetaData` and see whether Alembic autogenerate round-trips the following without loss. Result: [spike 0004](../spikes/0004-alembic-round-trip.md) (independently reproduced by pg-researcher) - partly; no decision is changed by it, and of the choices it leaves, [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md) made those of #25; the others are #70's (§8.5, §9.6).
- [x] `renamed_from` hints (drop+add → rename conversion via `process_revision_directives`) - partly: column renames round-trip once the rewrite builds its own downgrade and puts renames first; a table rename leaves the names derived from the table behind (primary key, convention-named unique constraints, PostgreSQL 18 NOT NULL constraints)
- [x] `Check` declared with lambdas - partly: created with the table; a change on an existing table is detected only with Alembic's opt-in `checkconstraint_byname` and names that change with the expression
- [x] `version` triggers - holds with Alembic's own extension points; Alembic alone sees no trigger or function; `alembic_utils` was read, not needed
- [x] Expression and partial indexes - partly: no false diffs and expression changes are detected; a `WHERE`-only change under the same name is not
- [x] Framework internal tables (especially partitions) - does not hold: partitions created outside migrations are proposed for drop and the downgrade cannot re-create them; the partition scheme and `xid8` are not compared

### 9.4 Port 10 real use cases to this syntax
Each was chosen to test a different part of the design. If something does not translate onto paper, fix the syntax. Result: [spike 0002](../spikes/0002-use-cases-on-paper.md) - partly; no syntax is changed by it. Three use cases need a decision (delete of a root, reuse of an idempotency key with other arguments), the others carry workarounds (set loads, loads on `Load.after` results, nested load paths, the `bind` rule for dependent loads, `insert_all` in the commit batch), and the hot-row escape hatch does not hold on PostgreSQL (ADR-0005, accepted). Verdicts are the spike's, reviewed by the architect sub-agent (agreed after two rounds); its type checks were reproduced by type-reviewer and its database observations by pg-researcher, which changed no verdict (one type finding was corrected, and the database facts gained conditions; see the write-up's Reproduction).

| # | Use case | What it tests | Result (spike 0002) |
|---|---|---|---|
| 1 | Payment | Idempotency key, run ID | Not expressible: a key reused with other arguments gets the stored result |
| 2 | Refund | Dependent loads (`Load.when`/`after`) | Expressed, awkward: `Load.when` with a column-to-column `match` is a type error (#51; allowed since spike 0006); dependent-load parameters must be passed to `bind` unless given a default |
| 3 | Payment after applying a coupon | `chain` | Expressed, awkward: `chain` as written; "used by this customer?" over-reads a relation |
| 4 | Stock reservation | Hot rows, pessimistic lock profile | Expressed, awkward: the stock rows cannot be declared (the caller pre-reads); `lock="for_update"` still ends in 40001 (ADR-0005) |
| 5 | Seat reservation | write skew, SERIALIZABLE | Expressed, awkward: SERIALIZABLE covers the write skew; availability reads over-read whole relations |
| 6 | Order merge | Two parameters of the same type, `Load.after` | Not expressible: no delete for a root row |
| 7 | Bulk expiry of unpaid orders | Set change, `emit_each` sequence numbers | Expressed, awkward as one use case per order; a set change does not express it |
| 8 | Account transfer | Ledger, commutative increments | Not expressible: key reuse as in 1; increments into one row still conflict (ADR-0005) |
| 9 | Profile edit | `expected_version`, `owned` children | Expressed |
| 10 | Payment approval notification | `@process`, job pipeline, external idempotency key | Expressed, awkward: the notice is a second `@process`, not `then` |

### 9.5 Other measurements
- [x] Pipeline effect: latency of sending load stages in one round trip compared with sequential execution (local / cross-region) ([spike 0016](../spikes/0016-prototype-measurements.md), #28: 3.0 to 3.8 times faster at 1 ms between client and server, 3.5 to 5 times at a distance, about 2 times on the same machine)
- [x] Overhead of immutable snapshots + `.set` operations and move marks ([spike 0016](../spikes/0016-prototype-measurements.md): the call of the use case is 5 to 9 % of a command on a local database, and more on a faster one)
- [ ] Overhead of read tracking (§10.8), when it is built: there is none so far, so spike 0016 could not measure it
- [x] How often `Load.after` is actually needed and by how many stages it increases round trips ([spike 0016](../spikes/0016-prototype-measurements.md): three of spike 0002's ten use cases, one stage each)
- [ ] Whether the verbosity of `.set(Column.to(...))` is acceptable in real use (measured by [spike 0016](../spikes/0016-prototype-measurements.md): 1.4 times the tokens of the same functions with attribute assignment; the judgement is the maintainer's)
- [ ] Write amplification and cleanup cost of the run ID and job tables (split by #6: run-ID tables #72, [spike 0013](../spikes/0013-run-id-table-cleanup.md): no partitions, a batched `DELETE`; outbox log #73, [spike 0014](../spikes/0014-outbox-log-cleanup.md): no partitions, `PRIMARY KEY (xid, seq)` as the only index; job table #32, [spike 0017](../spikes/0017-job-table.md): one table, jobs that wait for an earlier one are put aside. Its reproduction found three defects and a wrong limit, which were corrected; the corrected form is not reproduced yet)
- [x] Seal time (at the scale of hundreds of use cases) ([spike 0016](../spikes/0016-prototype-measurements.md): about 60 ms for 500 use cases, linear)
- [ ] Entity key generators ([ADR-0007](../adr/0007-ever-increasing-entity-keys.md), before it is decided; #65): uuid4 vs uuid7 insert rate and WAL bytes per insert with the primary-key index at about 1x and 10x `shared_buffers`; the false-conflict window of an ever-increasing key (spike 0003 C3 with the row read aged by N inserts); the 40001 and `RetryExhausted` rates of a "create a parent and its children" load with a real foreign key (spike 0003 A7 under concurrency), uuid7 vs uuid4

### 9.6 First-phase scope (decided, #6)
Started as a proposal reflecting the comment that the scope is too broad; decided by the maintainer on 2026-11-26 in #6, from the verdicts of §9.1-9.4 and the recommendations on the decision issues they produced. Phase 1 is cut in two at the first working `app.run`. Where a part depends on a decision issue that is still open, it follows the decision of that issue.
- **Phase 1a - Core execution path**: pure use cases and the execution engine, PostgreSQL dialect, run ID (#9-#22), then the release pipeline and a working 0.0.1 (#44, #30).
  - Exit: use cases 6 (order merge, delete of a root), 8 (transfer, insert of a new root) and 9 (profile edit) of [spike 0002](../spikes/0002-use-cases-on-paper.md) pass as integration tests on PostgreSQL in one load batch and one commit batch, SERIALIZABLE with retry and a run ID.
  - Before the build issues they gate: the type spike for #49 and #51 (done: [spike 0006](../spikes/0006-parent-fk-and-column-operands.md)), and for #9's comparison decisions ([spike 0008](../spikes/0008-null-comparison-shapes.md)); the decisions #48, #54, #57, #58, #59, #60, #61, #63, #76 and #91, with a separate type spike for the shapes of #48, #57, #59 and #60 (done: [spike 0007](../spikes/0007-phase-1a-type-shapes.md); the maintainer decided `owns_many`, candidate B for owned children of a new root and a required predicate in `Entity.where` on 2026-11-26; the first follow-up ADR, [ADR-0010](../adr/0010-writes-beyond-set.md) (accepted 2026-11-26, writes beyond `.set`, #57 and #60), changes §4.2-4.4 / 4.6 / 4.8 / 4.12 / 8.2 / 8.3 / 10.7 / 10.12 and gates the exit's use cases 6, 8 and 9; the second, [ADR-0011](../adr/0011-row-set-loads.md) (accepted 2026-11-26, #59), changes §4.7 and §8.2's dependent loads and keeps partial `.where` loads with constant predicates), and the ADRs they call for (one of them for #61's run budget); ADR-0007 after #65; the cleanup cost of the run-ID tables (#72) before #63 fixes their schema. What these decisions add to the build issues follows the decision of each.
  - `expected_version`, `VersionMismatch` and the root `version` bump on changes of owned children are part of #11, #13, #15 and #17. (Until #23 a use case that emitted an event was rejected at run time.)
- **Phase 1b - Events, queries and tooling**: inline projections and the outbox log (#23), Query path (TypedSQL, #24), schema tooling (optional extra, #25, CLI #26), the test kit (#27, done), the §9.5 measurements (#28, done) and documentation examples as tests (#29, done). Exit: adoption step 3 (§6).
  - Also in 1b: the set-load implementation (#83, following #59 and [ADR-0011](../adr/0011-row-set-loads.md); done: use cases 3 and 5 of spike 0002 pass on PostgreSQL), the cleanup cost of the outbox log (#73) before #23, and the classification of `53200` under SSI load (#74, done: [spike 0015](../spikes/0015-ssi-out-of-memory.md), [ADR-0022](../adr/0022-retry-when-ssi-has-no-room.md)).
  - Schema tooling in Phase 1 ([spike 0004](../spikes/0004-alembic-round-trip.md)): Alembic generates what round-trips (create, add or drop a column, a type change, `version` triggers); the constraint and index naming rule is decided in 1b, before the first name is created; a shadow-schema catalog diff reports what Alembic cannot see. `platina check` runs it in CI in projects that use `platina migrate`, and it can also check the declared tables of a database Platina does not migrate. A rename, or a changed CHECK or partial index, is a hand-written migration that the drift report catches. The internal tables follow #63 ([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md): versioned SQL in a dedicated schema, shipped only after #72).
  - `platina gen` accepts an existing database as its schema source (#24, `--existing`).
- **Phase 2**: async projections (#31, done), `then` and `@process` with the job pipeline (#32, done), batch use cases and set changes (#33; the set-level delete and `insert_all` follow [ADR-0010](../adr/0010-writes-beyond-set.md)), migration fidelity (renames, derived names, CHECK and partial-index changes, #70) and `platina pull` (#71). Phase 1 has no boundary with the outside world: the `@process` handlers that four of spike 0002's use cases need arrive here.
- **Later**: MySQL and MariaDB dialects, saga helpers, official free-threaded support, a public declaration API for custom column types (#88) and an explicit cast for comparing columns of different numeric types (#89)
- Until `platina pull` lands, adoption step 0 (§6) is the query path alone, and a hand-written entity is checked against an existing schema by the drift check; §6 describes the end state.

### 9.7 Other
- [x] Name decided: Platina (§8.1)

---

## 10. Internal architecture (codebase design)

### 10.1 Principle: the ORM itself follows the philosophy

The rules we require of users apply equally to Platina's own codebase.

> **A core without IO (functional core) and a thin shell that does only IO (imperative shell).**

- **Core**: schema registry, expression AST, load plan, ChangeSet, commit planner, SQL compiler, execution engine. It does not import sockets, drivers or event loops.
- **Shell**: sync/async runners, psycopg driver adapter, CLI, framework integrations.
- This boundary is **enforced in CI by import-linter contracts**, not by review (§10.4). We use the tool we recommend to users first.

### 10.2 Internal structures referenced

| Source | Internal structure | What we take | What we avoid |
|---|---|---|---|
| psycopg 3 | Network code is written as generators that yield when they must wait, and the sync/async difference lives only in `wait()` functions. The sync code of the upper API is generated automatically from the AST of the async code, and CI checks for drift | The execution engine as a **generator-based state machine**. The thin public API layer generated async→sync automatically | |
| SQLAlchemy | Since 1.4, SQL compilation results are cached by cache key. Components that cannot produce a cache key raise a warning and performance drops sharply | Compilation cache | A structure where cache participation must be opted into per component. Our AST is **immutable, so a structural hash exists by default** |
| SQLAlchemy | A "dialect compliance suite" for third-party dialects, and a `Requirements` class marking support per dialect | Dialect **capability flags** + compatibility test suite (a mandatory gate when adding the MySQL dialect) | |
| Hibernate | ActionQueue collects write-behind DML and executes it in a fixed order at flush, which applies batching automatically | The commit planner collects changes and executes them **sorted + batched** | Fixed order (unique violation when replacing a collection). We use a dependency graph |
| Ecto | The Adapter behaviour defines the minimal API of an adapter, and queries etc. are split into separate behaviours such as `Ecto.Adapter.Queryable` | Driver and dialect interfaces split into **small Protocols per capability** | |
| Prisma | (design notes §2) sidecar query engine → moved to pure TS | | A separate engine process. Everything of ours is in-process |
| Django | Model methods hit the DB directly, and signals are wired as global side effects | | Global signals. Extension only through explicitly registered plugins |

### 10.3 Package structure

```
platina/
├── core/                    # ── no IO (enforced by import-linter) ──
│   ├── model/               # declarations: Entity / @value / @event, field specifiers, field descriptors (Column[Owner, T] / T), @usecase / @step, Repository, load declarations (Load/Profile/when/after/recursive), `Registry`, seal's pure checks
│   ├── schema/              # frozen entity metadata: fields, relations, evaluated Check / Index expressions, type mapping, sealed entity map; Id
│   ├── expr/                # immutable expression AST (frozen dataclass + slots), structural hash
│   ├── snapshot/            # snapshot storage and states (new / loaded / ref / chain view), move marks, invocation context
│   ├── changes/             # field operations (.to/.add/items.add…), RowSet, Bound, + within a step, chain, final diff computation
│   ├── plan/                # load paths, sealed load plan and its stage DAG, run options, sealed use-case records
│   ├── planner/             # commit planner: dependency graph → topological sort → batching
│   ├── engine/              # execution engine: state machine that yields Commands (including retry and backoff)
│   └── errors.py            # exception hierarchy (with structured fields)
├── sql/                     # ── no IO ──
│   ├── compiler/            # shared AST → SQL parts, compilation cache
│   └── dialects/
│       └── postgresql/      # capabilities, PostgresCompiler; PG dialect (MySQL later goes here as a sibling)
├── app/                     # ── shell ── App, seal orchestration, run/query (ADR-0001)
├── runners/                 # ── shell ──
│   ├── async_.py            # anyio + a driver AsyncSession (source)
│   └── sync_.py             # generated automatically from async_.py (do not edit by hand)
├── drivers/                 # driver contract (capability Protocols, statement shape, replies), SQLSTATE → exception mapping; no psycopg (ADR-0013)
│   └── psycopg/             # the only psycopg importer: connection pool, pipeline, COPY, per-pool type adapters
├── outbox/                  # event log, consumer checkpoints (xid watermark), projection/process/then dispatchers
├── migrate/                 # [extra] sealed entity map (core/schema) → SQLAlchemy MetaData conversion, Alembic integration, drift checks
├── codegen/                 # TypedSQL type inference, platina pull, import-linter contract generation
├── testing/                 # test kit for users + dialect compatibility suite
├── integrations/fastapi/
└── cli/                     # platina check / gen / migrate / pull / contracts
```

The order in which the core's subpackages import each other is [ADR-0012](../adr/0012-layering-inside-the-core.md) (#9): the declarations (`model`) and the engine are independent siblings on top, the values in the middle, the frozen metadata (`schema`) and the AST (`expr`) below. The `SealedRegistry` of 10.9 lives in `app`, which builds it, so the packages below `app` receive its core parts (the entity map of `schema`, the sealed use-case records of `plan`). The dialect port (`Dialect`, `CompiledSQL`, `DialectCapabilities`) sits in `engine`, its only caller: the load plan and the commit planner give data and name no dialect (#16).

### 10.4 Layer rules

```toml
# pyproject.toml — contracts of the Platina repository itself
[[tool.importlinter.contracts]]
name = "platina layers: shell -> core only"
type = "layers"
containers = ["platina"]
exhaustive = true            # every direct child of platina must be placed
layers = [
    "cli | integrations | testing",
    "app",                   # App, seal orchestration (ADR-0001)
    "runners | outbox | migrate | codegen",
    "drivers",
    "sql",
    "core",
]

# Inside the core (ADR-0012); TYPE_CHECKING imports count
[[tool.importlinter.contracts]]
name = "core layers: declarations | engine -> values -> metadata (ADR-0012)"
type = "layers"
containers = ["platina.core"]
exhaustive = true
layers = [
    "model | engine",        # declarations | the engine: independent siblings
    "planner | plan",
    "changes",
    "snapshot",
    "schema",                # frozen entity metadata, type mapping, evaluated checks and indexes
    "expr",                  # AST, Pred, ColumnRef
    "errors",
]

[[tool.importlinter.contracts]]
name = "core: declarations never import the commit planner (ADR-0012)"
type = "forbidden"
source_modules = ["platina.core.model"]
forbidden_modules = ["platina.core.planner"]
```

- import-linter checks the layering between our own packages. Which *external* modules each zone may use is enforced by `tools/guards/archlint.py`: the core (`core`, `sql`) imports only an allowlist of standard-library modules (so no psycopg, anyio, asyncio, socket, threading, time, random, os, logging, sqlalchemy, alembic, ...), contains no `async`, and calls no clock or random-ID function; psycopg is imported only in `drivers.psycopg` (the driver contract and the SQLSTATE mapping in `drivers` import no psycopg, ADR-0013), SQLAlchemy and Alembic only in `migrate` (the optional extra).
- Why even `time` is forbidden: the core does not even wait for backoff itself; it requests it with a `Sleep` command. Thanks to this, engine tests do not use real time. Nothing time- or chance-dependent is produced inside the core: the clock arrives as the `Now` parameter (§4.5), the jitter's randomness as an engine argument, and new IDs from an injected ID source (ADR-0002).

### 10.5 Execution engine: a sans-IO state machine

The engine is a generator that **yields a Command** whenever it needs IO and proceeds when it receives the result (Reply). A runner is just a loop that turns commands into real IO.

<!-- skip: next "a sketch of the internals; the code is platina.core.engine" -->
```python
# core/engine/commands.py   (`bounded`: whether the run's deadline applies before the command; ADR-0008)
@dataclass(frozen=True, slots=True)
class Pipeline:     statements: tuple[CompiledSQL, ...]; bounded = True   # a load stage; the first one begins, sets the budget and claims
class CommitBatch:  statements: tuple[CompiledSQL, ...]; bounded = True   # budget, writes, a caller key's result, xid, COMMIT, LSN (one round trip); after the rows, the projections, then the events
class Rollback:     statements: tuple[CompiledSQL, ...]; bounded = False  # its reply is not read; a session whose rollback failed is closed
class ResolveClaim: statements: tuple[CompiledSQL, ...]; bounded = False  # after a lost commit: BEGIN + claim only; not an attempt (ADR-0008 Decision 6)
class FreshLsn:     statements: tuple[CompiledSQL, ...]; bounded = False  # xid and LSN outside a transaction
class Sleep:        seconds: float; bounded: bool = True                  # backoff; bounded by its end, now + seconds. The waits between two ResolveClaims are not bounded
class StoredResult: statements: tuple[CompiledSQL, ...]; bounded = False  # BEGIN READ COMMITTED, read run_result, COMMIT (caller keys, #22)
# Later: Copy (insert_all, outside any pipeline, ADR-0013)

# what the runner answers: facts
class Ran:             results: tuple[Result, ...]                        # Result(status, rows); rows that could not be read are a DatabaseError
class StatementFailed: results; error: DatabaseError; deadline_passed: bool   # the failed statement is number len(results)
class ConnectionLost:  results; error: DatabaseError                     # a present result proves its statement ran
class DeadlineReached: ...                                                # the command was not begun

# core/engine/run.py  (no IO); record: the sealed use case of core/plan (ADR-0012)
def run_usecase(record, arguments, run_id, settings, sources, entities, dialect
               ) -> Generator[Command, Reply, RunResult]:
    for attempt in count(1):
        try:
            return (yield from attempt_once())              # below; raises how the attempt ended
        except Ended as end:                                # claimed / conflict / deadline / unknown
            ended = end
        except Exception:                                   # the user's exception, NotFound, 23503, ... leave unchanged
            yield from rollback()
            raise
        yield from rollback()                               # only when a transaction may be open
        match ended:
            case Claimed():                                 # 23505 of the claim: a run with this ID committed
                return ...                                  # job: already_done; caller: the stored result, or IdempotencyKeyReuse; auto: an error
            case Deadline():                                # DeadlineReached, or a budget 57014 before COMMIT
                raise RunTimeout(stage=...)                 # never retried
            case Conflict():                                # 40001 / 40P01, 53200 of SSI, and 23505 with on_unique
                require_attempts(attempt)                   # RetryExhausted
                if (yield Sleep(backoff(attempt))) is DeadlineReached: raise RunTimeout(stage="backoff")   # the last conflict is the cause
            case Unknown():                                 # connection lost before COMMIT was answered
                if (yield from committed_after_all()):      # ResolveClaim; 23505: it committed
                    return ...                              # result in memory + fresh LSN
                require_attempts(attempt)                   # it did not: a normal attempt, from BEGIN and the claim

def attempt_once():
    values = {**arguments, **now}                           # Now is fresh for each attempt
    for number, stage in enumerate(record.loads.stages):    # the number of stages is fixed at seal
        refs = named_rows(stage, values)                    # Load.after functions run here (pure)
        reply = yield Pipeline(head(number) + reads(stage, refs))   # head: BEGIN, budget, claim / budget
        values |= stage_values(stage, refs, reply)          # rows -> snapshots; NotFound, VersionMismatch
    with installed(sources.ids):
        changes = record.invoke(values)                     # the user's use case (pure)
    reply = yield CommitBatch(budget, *writes(plan_commit(changes)), xid, COMMIT, lsn)
    return RunResult(...)                                   # COMMIT's tag is COMMIT; an error after it still means committed
```

<!-- skip: next "a sketch of the internals; the code is platina.runners" -->
```python
# runners/async_.py  (shell: the loop that turns commands into IO; it reports facts, it decides nothing)
async def drive_async(engine, source, *, usecase, budget=None):
    held = _AsyncHeldSession(source, usecase, Deadline(budget))   # the budget counts from here
    try:
        command = next(engine)
        while True:
            reply = await held.answer(command)
            try:
                command = engine.send(reply)
            except StopIteration as stop:
                return stop.value
    finally:
        engine.close()
        await held.release()                                  # shielded too; the driver rolls back what is still open

# held.answer(command)
if deadline.stops(command):                                   # the Command says whether a deadline applies; a Sleep ends at now + seconds
    return DeadlineReached()
if isinstance(command, Sleep):
    await sleep(command.seconds)
    return Ran()
session = ...                                                 # the one of the run, or a new one after a lost connection; no connection to be had is ConnectionLost
statements = deadline.bind(command.statements)                # the remaining milliseconds
if isinstance(command, (CommitBatch, Rollback)):
    with shielded():                                          # an anyio cancellation arrives after it
        reply = await session.pipeline(statements)
else:
    reply = await session.pipeline(statements)
return facts(reply)                                           # Completed / Failed / Lost (ADR-0013) -> Ran / StatementFailed / ConnectionLost
```

The driver never raises for a statement error, so the runner has no `except psycopg.Error`; `facts` types each fault with `database_error(fault, usecase=...)` and adds whether the deadline had passed.

- **What the engine decides beyond the sketch** (#17). A `RelationNotLoaded` the use case raises gets the use case and what each parameter declared for that entity (§4.13). A run that is cancelled closes the generator, which asks for nothing more: the session's release rolls back. `Now`, new IDs and the jitter come from three functions the runner passes (`Sources`). The bodies of the inline projections run right after the use case, in the engine (`engine/projections.py`, #23).
- **When the outcome itself cannot be read** (#17; ADR-0008 Decision 6): `ResolveClaim` is tried up to 8 times, with waits of up to 100 ms doubling to 5 s and full jitter, not bounded by the deadline. If none is answered the run ends with `OutcomeUnknown`, which carries the run ID: it took effect once or not at all, and a retry under a new ID could repeat it. A `FreshLsn` that fails is no error, because the run is committed: the token's position is `None`, and a query that is given such a token reads from the primary.
- **A job ID's lost commit** is `already_done` too when the claim is taken: another worker may have been waiting for it, so the events of this run are not claimed as committed.
- **sync/async semantics are 100% the same.** Both drive the same engine generator. The only differences are the loop's `await` and the shield.
- **The runner never catches a driver exception.** The driver (`platina.drivers`) returns one reply per round trip: every statement ran, statement *i* failed (the ones before it ran, the ones after it did not), or the connection was lost or left unclean and is closed (a present result proves its statement ran, a missing one proves nothing). The engine reads the commit outcome off it, checking the `COMMIT` result's tag (`COMMIT` in an aborted transaction answers `ROLLBACK`). Errors are mapped by `platina.drivers.errors.database_error`, to which the runner passes the use case ([ADR-0013](../adr/0013-psycopg-driver-replies.md)).
- **Cancellation points are explicit.** Only the places where the engine yields can be cancelled.
- **The engine can be tested without a DB.** Just `send` prepared replies (§11.4).
- The runner code itself, in the same way as psycopg, keeps `async_.py` as the source and generates `sync_.py`; the psycopg driver's two variants too. Humans do not maintain two copies. `tools/syncgen.py` works on tokens instead of the AST, which would lose the comments (#19); `make sync-gen` writes the modules and `make check` fails when one is out of date.
- **The shield holds back anyio's cancellation only** (#19). A native `task.cancel()` interrupts the commit batch: psycopg cancels the statement, and the transaction still commits as a whole or not at all, which the caller of a cancelled run cannot tell either way.
- **A cancelled load ends on the server too** (#19). A cancelled anyio scope interrupts every `await` in it, so psycopg's own clean-up would be cut off as well, and the statement would run on in its open transaction. From the moment psycopg starts to clean up, the driver shields the rest of the round trip, for at most 2 seconds: after them the connection is closed, because a network that does not answer must not hold the caller. A native `task.cancel()` in the middle of the clean-up is not held back: it closes the connection, and the statement runs until it ends, or until the `statement_timeout` of a run with a budget.
- **A lost connection makes the pool replace its idle ones** (#19): after a failover they are usually gone too, and each would cost the engine one of its tries to find out whether a commit took effect. They are dropped without being asked, since asking takes as long as the network does. Losses of connections that were lent before that do not repeat it.

### 10.6 SQL compiler: immutable AST + dialect capabilities

- **Compiled statements bind with `%s` placeholders**, and a literal `%` is always written `%%`: the driver always passes the parameters, an empty sequence too, so one escaping rule holds ([ADR-0013](../adr/0013-psycopg-driver-replies.md)).
- **AST nodes are `frozen=True, slots=True` dataclasses.** Structural equality and hashing come by default, so the AST itself, minus bind values, becomes the compilation cache key. User-defined expressions also participate in the cache automatically as long as they follow the node rules.
  - **The node rules** (#10): a node's fields hold nodes, tuples of nodes and constants that belong to the statement's text (strings and bytes, column and relation references, `int`, `bool`, enum members, classes, `None`; no `float`, nothing else); every value to bind is a `Param`. `cache_key.split(node)` gives the key and the bind values apart, and raises on a field that breaks the rules: left in the key it would make a cache that never hits. Every field takes part under the node's own class, so a subclass never shares its base's key; an `IN` holds plain `Param`s only.
  - **What the compiler must keep** (#16): the text depends on the key only, so on nothing about a bound value - not its type (equal keys may bind an `int` and a `float`), not its size. A cast comes from the column's type, so a value without a column beside it needs one of its own. The values come from the node in hand, in field order, depth first; the compiled entry keeps an index into them for each placeholder, so text may name them in another order or twice.
  - **`in_` binds one array** (a list: psycopg binds a tuple as a composite). The number of values, zero included, is not part of the key; an empty array matches no row.
  - **Boolean logic**: `where(a, b)` and `.where(a, b)` are combined with AND (`And`). The nodes `Or` and `Not` exist, but no public syntax builds one yet; it comes with the query surface (#52). `server_now()` is a server default only, never an operand: a predicate reads the time from the `Now` parameter, which a test can pin.
- **Compilation is per-dialect `match` dispatch.** `PostgresCompiler` inherits the shared `Compiler` and overrides only the nodes that differ. A compiler belongs to one app: it takes the sealed entity map and keeps the compile cache.
- **What a load stage reads** (#16): one statement per parameter and per relation, sent together. A relation's rows are found through the condition on its parent's rows (`WHERE order_id IN (SELECT id FROM orders WHERE number = $1)`; when the parent is named by the very column the relation points to, `WHERE order_id = $1`), never through keys Python has seen, so nesting adds no round trip and no JSON (a parent named by a Finder's column may not exist and its relation still find a row, which is attached to nothing): each column arrives in its own type. The statements of a stage see one snapshot. Rows of a collection are ordered by `order_by=`, then by key, so every attempt reads the same order. `Load.when` is a `LEFT JOIN` from its source row: no row is a false condition, a row of `NULL`s a missing one.
- **What a commit statement binds** (#16): one array per column (`INSERT ... SELECT * FROM unnest($1::uuid[], $2::text[])`, `UPDATE ... FROM unnest(...)`, `DELETE ... = ANY($1)`), so the text does not depend on the number of rows, nor meets the limit of 65,535 parameters.
- **Values are bound as the plain class of their column** (#16): an enum member as its value, an `int` in a `float` column as a `float`, a subclass of `str` or `int` as the class itself; the driver needs no adapter for them, and an array holds one class. Every parameter has a cast from its column's type; a `varchar(n)` column casts to `text`, because a cast to `varchar(n)` cuts a longer value silently where storing it is an error (PostgreSQL drops only spaces past the end). An entity's constructor checks no value at run time, so the commit does: a value the value check of §8.2 refuses is a `UsageError` that names the field, also inside an embedded value; the casts would store `1.9` or `True` in an `int` column. `None` is left to the column's `NOT NULL`.
- **Every identifier is quoted**, always (`"Users"` and `"users"` are two tables), with `"` doubled and `%` written `%%`.
- **Dialect differences are strategies, not if statements.**

<!-- skip: next "a sketch of the internals; the code is platina.core.expr" -->
```python
@dataclass(frozen=True)
class DialectCapabilities:
    update_returning: bool          # PG ✓, MySQL ✗, MariaDB 13+ ✓
    data_modifying_cte: bool        # PG ✓, MySQL ✗
    pipeline: bool                  # PG(libpq 14+) ✓
    copy: bool
    ssi: bool                       # optimistic SERIALIZABLE

# the planner picks a strategy by looking at the capabilities
set_update_strategy = CteWithOutbox if caps.data_modifying_cte else LockSelectUpdateInsert
```

MySQL support then becomes a matter of adding a few of these strategies and a dialect compiler. `if dialect == "mysql"` does not spread throughout the core.

### 10.7 Commit planner (corresponds to the Hibernate ActionQueue)

```
ChangeSet
  → list of RowOps (Insert / Update / Delete / AggregateDelete / LinkAdd / LinkRemove)
  → dependency graph
       · FK: parent INSERT → child INSERT,  child DELETE → parent DELETE;
           INSERT of a row → an UPDATE that points an FK to it;
           an UPDATE that changes or clears an FK → DELETE of the row it pointed to
       · unique key: operation that frees a value (DELETE, value change) → operation that takes the same value
       · AggregateDelete(root table, root keys) - ADR-0010: one statement deleting every
           owned relation by the root keys and the roots (WITH ... DELETE);
           a DELETE of a row with an FK into the aggregate's tables, an UPDATE that changes or
           clears such an FK → AggregateDelete;
           AggregateDelete → INSERT into an owned table, UPDATE of its unique columns, only for
           unique constraints without the parent_fk column (it frees values the planner cannot
           see: the children are not loaded);
           AggregateDelete(X) → AggregateDelete(Y) when a table of X has an FK into a table of Y
           (from the registry; the rows are not loaded); aggregates that reference each other are
           merged into one statement (checked on PostgreSQL 18)
  → topological sort (ties sorted so that table, operation and column set group together)
  → batching: multi-row INSERT / unnest UPDATE / DELETE … WHERE id = ANY($1)
  → Pipeline command (COPY is a separate command)
```

- If a cycle occurs, a `CommitCycle` error reports which rows and constraints caused it and points to `DEFERRABLE INITIALLY DEFERRED` constraints. DELETEs that wait only for each other are not a cycle: they run in one statement. Two tables that point at each other (`users.default_address_id` and `addresses.user_id`) are not one either: the edges are between rows, and a column that did not change orders nothing.
- The planner knows the rows the changes name, not the owned rows of a deleted root. Where such a row could hold a unique value or an FK target, the edge is there; so a `CommitCycle` through a deleted root can be reported although the data at hand would have allowed an order. The answer depends on the changes, never on rows nobody loaded. When a change names the child, its root stays, so it waits for no delete of a root. The message marks a wait that is only possible. Two new rows that point at each other are a cycle too, although one INSERT could write both: nothing merges inserts for it.
- A write of an owned child increments its root's `version` with an UPDATE of the root, planned with the others; a new root starts at `version` 1. No statement compares `version`: SERIALIZABLE does that work, and `expected_version` was checked at load.
- An ID from the fallback space (a stub's, or that of an entity built outside a run) in a key or a written column is a `UsageError`: "a test-only ID reached a commit" ([ADR-0002](../adr/0002-injected-id-source.md)). So is a value of another type than its column's (§10.6).
- `LinkAdd` / `LinkRemove` come with `many_to_many`, set changes with #33.
- `insert(root, *children)` is an Insert of the root and one per child, ordered by the FK edge. `root.delete()` is one `AggregateDelete` per root table, batched over the deleted roots (`WITH c1 AS (DELETE FROM items WHERE order_id = ANY($1)), c2 AS (DELETE FROM tickets WHERE order_id = ANY($1)) DELETE FROM orders WHERE id = ANY($1)`); a root's FK into its own owned table and FKs between owned tables need no order inside it, because NO ACTION FKs are checked after the whole statement. RowOps on owned children of a deleted root that come from earlier chain steps (an Update, a Delete from `remove`, an Insert from `add`) are dropped: the statement covers them (no operation changes a child's `parent_fk`: `.to()` on that column is a `UsageError` at the call, #9); within one step such a pair is an error, never dropped ([ADR-0010](../adr/0010-writes-beyond-set.md)).
- The planner is a pure function, so it is the main target of property-based tests (§11.3).

### 10.8 Snapshots, refs, move marks

- **No class is generated per entity, and `Entity` has no metaclass** (maintainer, 2026-11-30, from [spike 0010](../spikes/0010-entity-base-shapes.md)). Any metaclass the type checkers see makes mypy, and with a `__new__` taking `**kwargs` pyright too, stop checking the table keywords. `Entity` declares one slot, `__platina_state__`, which holds a frozen state from `core/snapshot`: `NewRow` for a constructed entity, `LoadedRow` for a loaded one or a stub, `RefRow` for a ref and `ViewRow` for a chain view. The state's column values are a tuple in declaration order, `UNSET` for a column without a value. Each subclass keeps an unused `__dict__`, which `__setattr__` never writes. The members a checker must not see (`__init__`, `__eq__`, `__hash__`, `__setattr__`, ...) are set on `Entity` after its body: a visible `__setattr__` lets both checkers accept any attribute assignment. Entities are identified by identity, so `copy`, `deepcopy` and `pickle` of one are `UsageError`s. Field access goes through a descriptor, which returns `Column[Owner, T]` when accessed on the class and `T` when accessed on an instance. A `Col` learns its owner and name from `__set_name__`; the decorator or base that claims the class (`@value`, `@event` or `Entity`) installs, once, how instance values are read, and a `Col` on a class nobody claims raises `UsageError` on access. `Column` exposes no data (no owner, name or reference) and is built by a field's `__set_name__`, or by `path()` for a path into an embedded value (its `ColumnRef` nests the value's field, `ColumnRef(Order, "total", ColumnRef(Money, "amount"))`): the core reads its `ColumnRef` through `column_ref()`, the only form lower layers hold. The reference sits in a dunder-named slot (`__platina_ref__`), private by convention and read at run time; a class access is immutable, so `copy` and `deepcopy` give the same object. Its public members are the operations `.to()`, `.add()` and `.path()` (§4.4), the six comparison operators, `in_()` and, on a nullable column, `is_null()` / `is_not_null()` (§4.3); a comparison builds a `Pred` holding an AST node (`Compare`, `InValues`, `IsNull`) over `ColumnRef`s and `Param` values, and a column is unhashable and has no truth value (§8.2). Relations work the same way (#9): `Rel` / `Owned` learn their owner and name from `__set_name__` and build the class access, `Relation` / `OwnedRelation` / `RelColumn`, whose `RelationRef` the core reads through `relation_ref()`; `Entity` claims them, a relation on a class no entity claims raises `UsageError` on access, and relations stay out of the state, so equality, hash, `repr` and the constructor never see them. The descriptors are declarations and live in `core/model` with the field specifiers (#9: class access builds predicates and operations for the other core packages); `core/snapshot` holds the storage and the states they read. #9 builds the `NewRow` state of new entities, which its constructor, equality and hash need, and the `LoadedRow` state that #11's `stub` fills; refs, loaded relations, chain views and move marks are #11's. `Entity.ref` / `where` / `stub` / `set` / `delete` are declared by #9 with their final signatures, so a field with a reserved name is a type error and a class-creation error. All of them are built: `ref`, `stub` and the relation read by #11, `set` and `delete` by #13, `where` by #83. The order in which the core's subpackages import each other is [ADR-0012](../adr/0012-layering-inside-the-core.md), enforced by import-linter.
- **The ID source** of new entities is a `ContextVar` in `core/snapshot` (ADR-0002, the read side built by #9). `installed(source)` makes a source active in a block and restores the outer one on any exit. On free-threaded 3.14t a new thread starts with a copy of its parent's context (`sys.flags.thread_inherit_context` is 1; 0 on the GIL build; measured on 3.14.7), so a source installed before a thread starts is also active in that thread on 3.14t, and not on the GIL build. A source is installed only around a synchronous call, never across a `yield` of the engine's generator (#17). Tests therefore install a source inside the test body, never in a fixture.
- A **ref** is an "unloaded" instance of the same class. It holds only identifying information (PK or Finder key), and reading a field raises `UnloadedReference`. The runner collects refs when building the load plan.
- A **new entity** keeps a column that has no value yet (the `identity` key before commit, a server default, `version`, the parent key of an owned child the caller constructed) as unset, a state distinct from `None`: the descriptor raises a plain `UsageError` (`entity`, `field`, `hint`) when it reads one, `__eq__` treats unset as equal only to unset (#54), and `__repr__` shows it as unset without raising (#76). The engine never writes the parent key into the object the caller constructed; it builds the snapshots it hands back (`r.inserted(Item)`, the view of a later `chain` step) from the change, with the key filled.
- **What a step call does** (#13): `call_step()` runs the user's function in a step scope, installs the fallback ID source when no source is active (a direct call in a test, ADR-0002 Decision 3), collects the entities the function constructs with the line that built them, and after it returns checks that it returned a `Changes` and inserted every one of them, then runs the `@invariant` methods of the rows it wrote (ADR-0016). An error of a step that a use case runs carries that use case as `usecase`. `@step` and `@usecase` are thin wrappers around it, so a use case called directly inside another one, or with `c.run`, draws its IDs from the source of the outer call (#12). Seal turns each use case into a record of `core/plan` - name, place, options, parameters and an `invoke` that takes a value for every parameter - which is what the engine runs (#94, #17). Both take a plain `def`: a coroutine, a generator or a class is a `UsageError` when it is decorated. Annotations are read at seal, not by the decorator, so one may name a class defined later. A call gives a `StepResult`, whose `events` a test reads; `r.updated`, `r.inserted` and `r.removed` arrive with the test kit (#27).
- **chain views**: the values returned by `chain(order, wallet)` are view objects pointing to the latest state of the chain (the original entity at the type level). When passed to `c.run` they become the immutable snapshot of that moment; after leaving the block they are frozen at the final state, and `.set` and `.delete()` raise `ChainClosed`.
- **Move marks**: `chain(order, ...)` leaves "this snapshot object has been moved" in the current step's `contextvars` record. Rebinding the same names structurally removes most references to originals, and this mark blocks aliases created before the chain. When the descriptor reads a field, and when `__eq__` / `__hash__` run, they check this mark and raise `MovedSnapshotAccess`. The mark is per step scope, so it does not affect a coroutine or thread that is already running and uses the same snapshot; one *started inside* a step copies the context and keeps the marks (threads on a free-threaded build only), but a step is synchronous and has no reason to start one. A nested step starts with the marks of the step that runs it, and marks made inside a step are gone when it ends (`step_scope()`, #11).
- **Read tracking** has been removed from correctness responsibilities. It is turned on only in development and test modes, for the "declared but unused relation" warning and for showing the cause in `RelationNotLoaded`.
- Snapshots stay immutable to the end, so sharing them across threads is safe. Every write is expressed as a field operation value, so no proxies are needed.

### 10.9 Registry and seal

- A declaration registers nothing. At seal, `app` imports the modules of `App(modules=[...])` and builds an immutable `Registry` of the declarations they define - entities, values, events, Repositories, use cases and `Module(...)` declarations ([ADR-0014](../adr/0014-explicit-registry.md)); seal's pure checks take it as an argument.
- When all validations pass, `seal()` creates an **immutable `SealedRegistry`**; a class outside the registry is not part of the app. Even in a free-threaded environment, the metadata shared at runtime needs no locks.
- Seal validation stages: ① resolve entities, relations and constraints (evaluate deferred annotations) → ② resolve and compile load plans → ③ module boundaries → ④ conflicts between invariants and set changes → ⑤ the types of DTO fields and the return annotations of `@query` methods (the columns of a query are checked when it is built, and against the database when it runs) → ⑥ drift comparison against the DB catalog, which `seal()` never runs: it needs a database, so `platina check` runs it (#26) - required in CI for a project that uses `platina migrate`, optional for a core-only install.
- Where the stages live (ADR-0001, ADR-0012): the pure checks (①, ③, ④ and the parts of ⑤ that need no SQL) and the `Registry` they read are in `core/model`; `app` orchestrates seal and builds the `SealedRegistry`, which lives in `app`. Load plans are resolved at seal; the SQL text of a plan is compiled at its first use and cached (#21), because no mistake that seal has not checked can come up there. Stage ⑥ runs in the shell. Its frozen entity metadata is `core/schema`'s and its sealed use-case records are `core/plan`'s; `outbox`, `migrate` and `codegen` receive those parts, never the `SealedRegistry`. Public names are re-exported by `platina/__init__.py` from `core`, `sql` and `app` only.

### 10.10 Extension points: explicit plugins

There are no global signals. Plugins are registered explicitly with `App(plugins=[...])`, and there are only three kinds of interface.

| Protocol | What it does | Examples |
|---|---|---|
| `ChangesTransformer` | Transforms the ChangeSet into another ChangeSet right before commit (pure) | soft delete (DELETE → `deleted_at` UPDATE), adding audit rows |
| `QueryTransformer` | Adds conditions to load and query ASTs (pure) | soft delete filter, tenant filter |
| `Observer` | Observes run results (read-only, side effects allowed) | Metrics, logs, tracing |

Built so far: `Observer` (#23). `run_ended(report: RunReport)` is called once per `app.run`, after it ended, also when it was cancelled; a call that is refused as wrong is no run. The report has the use case, the seconds, the error and an `Attempt` each time the transaction was tried: `outcome` (`committed`, `conflict`, `claimed`, `deadline`, `unknown`, `cancelled`, `failed`; `unknown` is a commit whose answer was lost and that is not known to have happened), `sqlstate`, the `projections` it was to write and the `refused` ones, whose statement failed. A conflict that shows only at `COMMIT` belongs to no statement. What an observer raises is logged and changes nothing. A plugin with `consumed(report: ConsumerReport)` (`ConsumerObserver`, #31) is told each time a consumer has looked at the event log, or could not take its jobs (`projection` is then the handler, or `then`): `projection`, `outcome` (`applied`, `idle`, `moved`, `failed`, `stopped`), `events`, `seconds`, `error`, `lag` (the age of the oldest committed event that is not applied) and `held` (that of the oldest one that waits for an older open transaction). A plugin with `job_ended(report: JobReport)` (`JobObserver`, #32) is told after each attempt at a job: `job`, `handler`, `ending` (`done`, `later`, `dead`), `attempt`, `seconds`, `wait` and `error`.

Transformation plugins are pure functions too, so they are applied deterministically in registration order and can be unit-tested.

### 10.11 Performance optimization path

- v1 is pure Python. Row decoding is already handled by psycopg's C implementation.
- Hot paths (snapshot creation, planner, compilation cache lookup) are kept behind small interfaces. If needed, they are replaced later with a Rust (PyO3) extension.
- mypyc is not used. mypyc does not yet support free-threaded builds. PyO3, on the other hand, supports building extensions for free-threaded Python.

### 10.12 Exception hierarchy

```
PlatinaError
├── SealError                 # validation failure at startup (module boundaries, invariants, mappings)
│   └── ModuleBoundaryError   # a module uses an entity another module owns
├── UsageError                # programming error, not retried
│   ├── RelationNotLoaded
│   ├── UnloadedReference     # reading a field of a ref, .set, .delete(), == or hash() on a ref
│   ├── ChainClosed           # .set or .delete() on a view outside the chain block
│   ├── MovedSnapshotAccess   # reading (also == / hash()) an original moved by chain
│   ├── ConflictingWrites     # writing the same field twice in one step; .delete() and .set of one snapshot
│   ├── IntraUsecaseConflict
│   └── CommitCycle
├── InvariantViolation        # an @invariant returned False for a row a step wrote (ADR-0016; not retried; field invariant)
├── NotFound                  # row of the root ref or of a required dependent load is missing
├── IdempotencyKeyReuse       # caller key reused with different arguments (#58; not retried, a client's mistake)
├── ConsumerStopped           # a consumer of the event log met an event it cannot apply, or one of another server, or cannot take its jobs (#31, #32)
├── RunTimeout                # the run's timeout= budget ran out: deadline or 57014 before COMMIT (ADR-0008; not retried;
│                             #   fields budget, stage "load" / "backoff" / "commit", sqlstate)
├── OutcomeUnknown            # connection lost during the commit, and nobody could tell whether it committed (#17; field run_id)
├── ConcurrencyError
│   ├── RetryExhausted        # 40001/40P01 (or 53200 of SSI) retry limit exceeded
│   └── VersionMismatch       # expected_version mismatch (optimistic lock across requests)
└── DatabaseError             # other DB errors, SQLSTATE and the original exception preserved
    └── UniqueViolation, CheckViolation, ForeignKeyViolation (23503 / 23001, ADR-0010), ...
(user domain exceptions are not wrapped; they propagate as is)
```

`ForeignKeyViolation` (23503, and 23001 from a RESTRICT foreign key) is decided in [ADR-0010](../adr/0010-writes-beyond-set.md): a `DatabaseError` the driver types from the SQLSTATE like `UniqueViolation` and `CheckViolation`, not retried - it depends on rows the use case did not read. It is common once rows that are not owned are written directly with hand-passed keys and a delete leaves them to the use case. PostgreSQL's diagnostics name the referencing table and constraint; the error names the referencing entity and field where the constraint has the name of [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md) (otherwise the table) and hints to delete or re-point those rows first. The engine attributes it by statement position, not by the psycopg call that raised it (a later call in the pipeline can raise it). It is added with #18, which maps both SQLSTATEs onto it with that hint; the names of the constraints gave it the entity and field (#25), as they do for `UniqueViolation` and `CheckViolation` (a check has no one field); for another constraint the `Table:` line names the referencing table ([ADR-0013](../adr/0013-psycopg-driver-replies.md)). The `UsageError`s of writes (a `.set` or `.delete()` on a new entity, `insert` of a loaded snapshot, a direct write of an owned child, a created entity never inserted) are plain `UsageError`s with a `hint` (ADR-0010). So are the rejected comparisons and the child move of #9 (§8.2): a comparison with `None` (the hint names `is_null()` / `is_not_null()`), ordering on an enum column, a comparison on an embedded value column (the hint names `path(...)`), the truth value of a predicate, and `.to()` on a `parent_fk` column; each is raised by the operator that builds the predicate or the operation. When the operator runs inside a `Check`, `Index` or `@invariant(fields=...)` lambda that seal evaluates, seal raises a `SealError` naming the declaration, with the `UsageError` as `__cause__`. Reading a column of a new entity that has no value yet (#76, §8.2) is a plain `UsageError` too, raised by the descriptor, with `entity`, `field` and a `hint` (for the parent key of an owned child, the parent's id).

Besides the message, every exception has structured fields (`usecase`, `entity`, `field`, `location`, `hint`, and `details` for extra lines). No string parsing is needed for CLI or IDE integration or for test assertions. Their types, the constructor and the rendering are fixed by [ADR-0006](../adr/0006-exception-fields-and-rendering.md):

- The message is the only positional argument; the fields are keyword-only and read-only: `usecase: str | None` (the use case's registry name), `entity: type[object] | None` (the entity class), `field: str | None` (attribute path relative to `entity`, `"address.city"`), `location: SourceLocation | None` (`file`, `line`, `function`; `file` is the path from the top-level package, never absolute), `hint: str | None` (rendered as `Fix:`), and `details: tuple[tuple[str, str], ...]` for ordered lines the five fields cannot hold.
- One internal signal sits outside the hierarchy: `platina.drivers.interface.SessionUnavailable` (no connection could be had: pool closed, timed out, connection refused) carries a driver fault and is never shown to users - whoever opens the driver or a session (the runner, `App` when it opens the pool) turns it into `database_error(e.fault, usecase=...)` ([ADR-0013](../adr/0013-psycopg-driver-replies.md)). `platina.core.engine.reading.NoRows` is a `UsageError` for users (a statement in `app.query` that gives no rows); its class only tells the reader that the block is over.
- `DatabaseError` adds a required `sqlstate: str | None` (`None` for driver errors without one, such as a connection lost inside a pipeline) and has `connection_lost`, which is true when the connection was lost or none could be had; the original driver exception is its `__cause__`, not a field. `UniqueViolation` and `CheckViolation` fix it (`"23505"`, `"23514"`) and take no `sqlstate`; `ForeignKeyViolation` takes one of its two (`Literal["23503", "23001"]`). `platina.drivers.errors.database_error` builds them from the driver's fault with the use case the runner passes, adding `Constraint:` / `Table:` detail lines and never the server's `DETAIL` text, which holds key values ([ADR-0013](../adr/0013-psycopg-driver-replies.md)).
- Every exception survives `pickle`, `copy` and `deepcopy` with all its fields (one `__reduce__` on `PlatinaError`).

---

## 11. Test strategy

### 11.1 Principles

- **The core is tested without a DB.** This is the biggest reason the architecture is sans-IO.
- **DB semantics are tested against real PostgreSQL.** No in-memory fake DB is built. Semantics such as isolation levels, NULL handling and constraints differ, so it gives false reassurance.
- **Examples in the documentation are tests that run** (#29, `tests/integration/docs`). The examples of §4 are one application, except one in §4.12 that says whose entities it takes: a block that starts with a file name (`# shop/billing/repos.py`) stays for the later ones, any other sees it and leaves nothing behind, and one that runs something does so on PostgreSQL. Every use case is called with rows drawn for what it declares (`platina.testing.strategies`), every function of a `Load.after` on the way, and a function or a `type` alias that nothing evaluated is an error. A block that cannot run says why in a comment before it, `<!-- skip: next "..." -->`: it waits for an issue, sketches the internals, or shows forms that other tests cover. A translation has the same Python and SQL. ADRs and spike write-ups are records of their day and are not run.

### 11.2 Test layers

| Layer | Target | DB | Tools | When run |
|---|---|---|---|---|
| Core unit + property-based | Field operations, chain views and move marks, planner, load stage planning | ✗ | pytest, Hypothesis | Every PR |
| Compiler snapshots | AST → SQL string | ✗ | inline-snapshot | Every PR |
| Engine state machine | Retry, rollback, cancellation, error injection | ✗ | Prepared reply scripts | Every PR |
| Architecture | Layer and no-IO contracts, sync/async generated output in sync | ✗ | import-linter, generation script `--check` | Every PR |
| Types | Type inference of the public API, whether misuse is a type error | ✗ | pyright + mypy, `assert_type` | Every PR |
| Integration | Real SQL execution, migrations, outbox, codegen | ✓ | docker compose, pytest-xdist | Every PR (latest PG), nightly (PG 14 to 18) |
| Documentation | The Python examples of the README and of this document | ✓ | Sybil | Every PR |
| Concurrency | write skew, retry, deadlock, stress invariants | ✓ | Ordering controlled with anyio events | nightly |
| Differential testing | Semantic correctness of the compiler | ✓ | Hypothesis + reference evaluator | nightly (phase 2) |
| Compatibility suite | Shared capability-based tests per dialect | ✓ | `platina.testing.suite` | Per-dialect CI |
| free-threaded | Thread safety of the core | ✗ | 3.14t + pytest-run-parallel | Every PR |
| Performance | §9 benchmark scenarios, regression detection | ✓ | pytest-benchmark | nightly |
| Mutation testing | Effectiveness of planner and ChangeSet tests | ✗ | mutmut | Once a week |

### 11.3 Core: property-based tests

ChangeSets and the planner are tested by "laws". Rather than a few examples, we check that properties hold over thousands of inputs generated by Hypothesis.

<!-- skip: next "a sketch of our own tests, which are in tests/unit/core" -->
```python
from hypothesis import given, strategies as st
from platina.testing.strategies import snapshots
from tests.support.strategies import steps, changesets, fk_schemas, load_plans
from tests.support.laws import (
    apply_sequentially, executed_stage_counts, read_through_moved_alias,
    replay_on_reference, run_chain,
)

@given(snapshots(Order), steps(Order), steps(Order))
def test_chain_equals_sequential_apply(order, f, g):
    """chain of f, g == running g on the snapshot that f produced."""
    # when
    chained = run_chain(order, f, g)                    # helper: with chain(order) ... c.changes
    # then
    assert order.applied(chained) == apply_sequentially(order, f, g)

@given(snapshots(Order), steps(Order), st.sampled_from(Order.fields()))
def test_alias_of_moved_snapshot_is_always_rejected(order, f, field):
    """Reading any field through an alias made before chain is always MovedSnapshotAccess."""
    # when
    error = read_through_moved_alias(order, f, field)   # helper: alias before chain, read inside it
    # then
    assert isinstance(error, MovedSnapshotAccess)

@given(load_plans())
def test_stage_count_is_fixed_at_seal(plan):
    """The number of load stages does not depend on data: for every condition outcome it equals the depth computed at seal."""
    # when
    counts = executed_stage_counts(plan)                # helper: simulate every condition outcome
    # then
    assert counts == {plan.sealed_depth}

@given(fk_schemas().flatmap(lambda s: st.tuples(st.just(s), changesets(s))))
def test_planner_never_violates_constraints(schema_and_changes):
    """Replaying the planner's execution order on a reference model never breaks an FK or unique constraint."""
    # given
    schema, changes = schema_and_changes
    # when
    violations = replay_on_reference(plan_commit(changes, schema), schema)   # small constraint-only Python model
    # then
    assert violations == []
```

With ADR-0010 the generated schemas and change sets also cover deletes of roots whose owned children are not loaded (the reference model holds rows the change set never names), FKs between owned tables of one root, a root's FK into its own owned table, unique columns of roots and of child tables, rows added to roots that are loaded or new, the `version` of every root that was written, and rows outside the aggregate that reference owned children (unique keys over several columns come with the constraint that declares them); a `CommitCycle` is reported exactly when no valid order exists (for the rows the changes name; §10.7 for the rows a deleted root owns), and `chain` of a `.set` and a `.delete()` equals the delete.

The tests follow the repository's test style: Given/When/Then markers and no control flow in test modules. Loops (over condition outcomes, over row operations) live in helpers under `tests/support/`.

### 11.4 Engine: exhaustive error injection

Because the engine is sans-IO, **tests that inject an error at every yield point** can be run deterministically.

<!-- skip: next "a sketch of our own tests, which are in tests/unit/core/engine" -->
```python
FAULTS = [SerializationFailure(), Deadlock(), ConnectionLost(), Cancelled(), DeadlineReached()]
RETRYABLE = [SerializationFailure(), Deadlock()]
POINTS = yield_points(pay_usecase)                   # helper: every yield index of the happy path

@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("point", POINTS)
def test_fault_at_any_yield_point_never_commits_partial_state(point, fault):
    # given
    script = happy_path_script(pay_usecase)          # (command, reply) list of the normal flow
    # when
    trace = replay(run_usecase(pay_usecase, ARGS, POLICY, PG), script, inject=(point, fault))
    # then
    assert trace.commits_after_error() == 0
    assert trace.ends_with_rollback_or_retry()

@pytest.mark.parametrize("fault", RETRYABLE)
@pytest.mark.parametrize("point", POINTS)
def test_retryable_fault_restarts_from_begin(point, fault):
    # when
    trace = replay(run_usecase(pay_usecase, ARGS, POLICY, PG),
                   happy_path_script(pay_usecase), inject=(point, fault))
    # then
    assert trace.restarted_from_begin()              # a retry always starts again from the load
```

<!-- skip: next "a sketch of our own tests, which are in tests/unit/core/engine" -->
```python
@pytest.mark.parametrize("committed", [True, False], ids=["committed", "rolled-back"])
def test_commit_unknown_is_resolved_by_rerun_with_same_run_id(committed):
    """If the connection drops during the commit batch, a claim with the same run ID decides whether it committed."""
    # when
    trace = replay(run_usecase(pay_usecase, ARGS, POLICY, PG),
                   happy_path_script(pay_usecase), inject=("CommitBatch", ConnectionLost()),
                   server_state={"committed": committed})
    # then
    assert trace.second_attempt_run_id == trace.first_attempt_run_id
    assert trace.applied_once()                      # committed: 23505, the replay path; otherwise rollback, then a normal attempt
```

- In the same way, we check that when cancellation is injected, it is not delivered in the middle of `CommitBatch`/`Rollback` commands (shield).
- Thanks to the `Sleep` command, backoff tests take no real time.
- As built (#17, `tests/support/replay.py`): a fault is put at every **statement** of every command of an undisturbed run, not only at every yield, because the position decides what it means; the commands that follow a lost commit get one at their first statement. The property checked for each: the run ends with a result if and only if it committed (`OutcomeUnknown`, which cannot tell, has a test of its own), it committed at most once, no transaction stays open, and it claimed one ID. The kit also fails on a statement outside a transaction or a second `BEGIN`. A few runs repeat on real PostgreSQL (`tests/integration/engine/`).

### 11.5 Integration tests: real PostgreSQL

- Start PostgreSQL with docker compose (`make db-up`; measurements on the durable profile, `make db-up-durable`) and create a **template DB** with the test schema applied, once. Each test gets a DB cloned with `CREATE DATABASE … TEMPLATE`. Isolation by transaction rollback is not used, because our runner owns the transaction boundaries itself.
- Each pytest-xdist worker has its own template, for parallel execution (`make test-int`, 4 workers; `INT_WORKERS=0` runs in one process). A template is made when the first test asks for it, so a test that needs an empty database, or a schema of its own, gets that instead (#20).
- **A concurrency test states the plan it relies on** ([spike 0003](../spikes/0003-ssi-internal-tables.md)): a copy inherits the template's statistics, and a small analyzed table is read by a sequential scan, which makes unrelated writes conflict. Such a test loads enough rows and analyzes them itself.
- Every SQL statement stored in the compiler snapshots is actually `PREPARE`d in the integration stage to double-check that there are no syntax errors.
- Matrix: one latest PostgreSQL on PRs, all of PG 14 to 18 nightly.

### 11.6 Concurrency tests

Ordering is not left to luck; events pin down the points where two transactions interleave.

<!-- skip: next "a sketch; tests/integration/testing/test_app.py has such a test" -->
```python
async def test_write_skew_is_prevented(app_with_db):
    """Rule: at least one doctor must stay on call. Two doctors try to go off call at the same time."""
    # given
    both_loaded = asyncio.Barrier(2)

    async def go_off(doctor_id):
        with app_with_db.pause_after_load(both_loaded):            # wait point after loading
            return await app_with_db.run(go_off_call.bind(doctor=Doctor.ref(doctor_id), shift=SHIFT))

    # when
    await gather_settled(go_off(1), go_off(2))
    # then
    on_call = await app_with_db.query(doctors.on_call(shift=SHIFT))
    assert len(on_call) >= 1                                   # invariant holds
    assert app_with_db.stats.retries(go_off_call) >= 1         # SSI made one side retry
```

<!-- skip: next "the concurrency suite comes with #38" -->
```python
async def test_unrelated_commands_do_not_conflict_on_internal_tables(app_with_db):
    """Running hundreds of commands on different orders concurrently must cause zero serialization
    failures from run ID and outbox INSERTs (verifies the internal append-only table rule)."""
    # given
    calls = pay_calls_on_disjoint_orders(500)       # helper: pay.bind(...) on distinct orders and wallets
    # when
    await run_concurrently(app_with_db, calls)      # helper: gather over app.run
    # then
    assert app_with_db.stats.serialization_failures() == 0
```

- **Stress invariant test**: after N workers run thousands of random account transfers, check that the total balance is unchanged. The retry rate is also recorded and used as evidence for "the cost of the SERIALIZABLE default" in §9.
- Tests that check *whether* something happens can use the fast test database. Anything that reports a *rate* (retry rate, throughput) runs against the durable profile (`make db-up-durable`): with fsync off on tmpfs, commits are shorter, transactions overlap less, and conflicts would be understated.

### 11.7 Differential testing (phase 2)

Hypothesis generates random query ASTs over a fixed schema and data, and the results of executing them on PostgreSQL are compared with the results of a small Python reference evaluator. The goal is to catch bugs where the compiler changes semantics in NULLs and three-valued logic, joins and grouping. The reference evaluator is expensive to implement, so it is introduced after the compiler stabilizes.

### 11.8 Type tests

<!-- skip: next "type checkers read it, nothing runs it; tests/typing has the tests" -->
```python
# tests/typing/pass_composition.py — must pass both pyright and mypy
result = await app.run(pay.bind(order=Order.ref(oid), wallet=wallets.by_user(uid)))
assert_type(result.token, ConsistencyToken)
rows = await app.query(orders.summaries(user_id=uid))
assert_type(rows, list[OrderSummary])
assert_type(Order.status, Column[Order, OrderStatus])
assert_type(order.status, OrderStatus)
with chain(order, wallet) as (c, o2, w2):
    assert_type(o2, Order)
    assert_type(w2, Wallet)
money = Money(amount=Decimal("1000"))                            # values: the keyword constructor (#9)
assert_type(Money.amount, Column[Money, Decimal])
new = Order(number="A-1", total=money, user_id=uid)              # required-field check
item = Item(sku="A", price=money, position=1)                    # no order_id: the parent sets it
assert_type(order.set(Order.items.add(item)), Changes)
assert_type(insert(Transfer(amount=money), Transfer.legs.add(leg)), Changes)   # ADR-0010
assert_type(order.delete(), Changes)
assert_type(Wallet.user_id == Order.user_id, Pred[Wallet | Order])  # a predicate over both owners
assert_type(Order.paid_at.is_null(), Pred[Order])                # null tests on a nullable column (#9)

# tests/typing/fail_misuse.py — every line must be a type error with the named codes [pyright rule, mypy code]
# fmt: off
pay.bind(order=oid, wallet=w)                 # expect-error[reportArgumentType, arg-type]: UUID is not Order
pay.bind(ordr=Order.ref(oid), wallet=w)       # expect-error[reportCallIssue, call-arg]: parameter name typo
order.set(Order.status.to(123))               # expect-error[reportArgumentType, arg-type]: int is not OrderStatus
Order.number.add(1)                           # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: .add() takes int, float and Decimal columns
order.status = OrderStatus.PAID               # expect-error[reportAttributeAccessIssue, misc, arg-type]: snapshots are immutable
order.items.append(item)                      # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, attr-defined]: Sequence has no append
apply_coupon(o, c) + pay(o, w)                # expect-error[reportOperatorIssue, reportUnusedExpression, operator]: + not allowed between StepResults
orders.by_number(42)                          # expect-error[reportArgumentType, arg-type]: Finder[Order, str]
Order(number="A-1")                           # expect-error[reportCallIssue, call-arg]: required fields total, user_id missing
Money(Decimal("1000"))                        # expect-error[reportCallIssue, call-arg]: a value's constructor is keyword-only
money.amount = Decimal(1)                     # expect-error[reportAttributeAccessIssue, misc, arg-type]: values are immutable
Item(order_id=order.id, sku="A", price=money, position=1)  # expect-error[reportCallIssue, call-arg]: the parent sets an owned child's key
assert Order.total.path(Money.amount) >= 0    # expect-error[reportOperatorIssue, operator]: a value is exactly T, no widening
Order.where(Order.user_id == Wallet.user_id)  # expect-error[reportArgumentType, arg-type]: a predicate over Order | Wallet
rows = Order.where()                          # expect-error[reportCallIssue, reportUnknownVariableType, call-arg]: a row set needs a predicate
order.set(Order.payments.add(payment))        # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownArgumentType, attr-defined]: not owned, no write operations
insert(transfer, Transfer.amount.to(money))   # expect-error[reportArgumentType, arg-type]: insert takes owned-child add only
Order.number.is_null()                        # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: not nullable
Order.where(Order.paid_at == None)            # expect-error[reportArgumentType, arg-type]: == None is not a predicate; is_null()
assert Order.created_at >= None               # expect-error[reportOperatorIssue, operator]: ordering a non-null column against None
# fmt: on
```

- `tools/typetests.py` runs both checkers and checks every marked line: each checker must report an error there, and every error it reports on that line must carry one of the listed codes (pyright rules start with `report`, the others are mypy codes). Without the codes, a line that fails for an unrelated reason (a misspelled name) would pass.
- The codes above are the ones spike 0001 observed (§9.1), spike 0006 for the parent-key and comparison lines, spike 0007 for the write lines (`insert`, `delete`, `where`, relation operations; ADR-0010), spike 0008 for the null-test lines (#9), spike 0011 for the `.add()` line, the C2 probe of #9 (reproduced by the maintainer) for the relation lines of `tests/typing/pass_relations.py` / `fail_relations.py`, and the D probe of #9 (reproduced by the maintainer) for the comparison lines of `pass_comparisons.py` / `fail_comparisons.py`. The rejections of §4.4 and §8.2 that types cannot make - ordering a nullable column against `None`, enum ordering, comparisons on an embedded value, `.to()` on the primary key, a `parent_fk` column, `version` or through a path, `.add()` on a key, `version`, a whole embedded value, a nullable number or another value type (a `NewType` of `int` included), `.to()` and `.add()` on a field of a `@value` or an `@event`, a column or predicate as a value, `path()` on a receiver that is not an embedded value, is a nullable one or is itself a path, or with a field of another class, the truth value of a predicate, a relation declared with the wrong specifier or shape, and `add` / `remove` / `update` of an owned relation given what is not an entity of the child class or an operation that is not the child's column operation - are pinned by unit tests of the operators, operations and declarations (`tests/unit/core/model/test_column_{to,add,path,compare,null,in,values,truth}.py`, `test_relation_declaration.py`, `test_owned_relation_ops.py`), not here. Some lines carry more than one code per checker: mypy reports both `misc` (frozen) and `arg-type` (the `Never` instance of `__set__`) on the immutability line, and pyright strict adds `reportUnknownMemberType` to the `append` line and `reportUnusedExpression` to the bare `+` expression (as `_ = ...` it would be `reportUnknownVariableType` instead).
- A marker makes the line long; `ruff format` would wrap the statement and move the marker off the line that errors, so fail files fence their misuse block with `# fmt: off` / `# fmt: on`.
- A rejected comparison stands in an `assert` statement. pyright strict adds another code to every other use of an expression that failed to type (`reportUnusedExpression` on a bare expression, `reportUnknownVariableType` on an assignment, `reportUnknownArgumentType` on a call argument); in an `assert` both checkers report the operator code alone, and an accepted comparison reports nothing, so the line fails (spike 0006).

### 11.9 Compatibility suite

Following SQLAlchemy's approach, dialect-independent shared tests are published as `platina.testing.suite`, and dialects declare what they support through `DialectCapabilities`. Tests for unsupported features are not skipped; **they turn into tests of the reduced-mode strategy.** The PostgreSQL dialect is the first user of this suite, and passing this suite is a release condition for the MySQL dialect.

### 11.10 free-threaded verification

The unit tests, core first, are run on 3.14t with pytest-run-parallel. This plugin does not run the whole test suite in parallel; it runs the same test concurrently on several threads to find thread safety problems. This is where we confirm that the immutable snapshot and `SealedRegistry` designs are actually safe without locks. It runs on every PR, and the run also fails when the GIL is on: a dependency whose extension module re-enables it would turn the run into an ordinary GIL run.

### 11.11 Test kit for users (`platina.testing`)

| Provided | Purpose |
|---|---|
| `Entity.stub(...)` | Snapshots for use case unit tests without a DB |
| `Entity.ref(...)`, Finder calls | Placeholders to pass as `bind` arguments (integration tests) |
| `r.updated()`, `.inserted()`, `.removed()`, `.written`, `.events`, `Add` | Assertions on the changes of a step (§4.12) |
| `contents(row)`, `compiled(app, query)` | Comparing whole aggregates; SQL snapshots without a DB |
| pytest plugin: `pg_database`, `app_with_db` | Integration test fixtures based on template DB cloning |
| `app.freeze_now(at)` | Pin the `Now` injected value |
| `app.expect_roundtrips(max=N)` | Round-trip budget assertions (prevent N+1 regressions) |
| `app.pause_after_load(meeting)` | Reproduce concurrency scenarios |
| `app.stats` | How often runs were retried, and why |
| `strategies` (Hypothesis) | Generators of snapshots and of `.set` operations for user entities |

How it is built (#27):

- `app` above is a `TestApp(app, dsn)`: the user's `App` - its declarations, defaults and observers - on another database. Every run has a connection of its own, so runs can wait for each other in any number and nothing stays open after a test; the pool is not what it tests.
- `freeze_now`, `expect_roundtrips` and `pause_after_load` are `with` blocks and count for the runs started inside them, in the same task or a task started there. A thread opens its own block: what it runs without one is neither counted nor frozen. Only on a free-threaded Python, where a new thread inherits the context by default (§10.8), is it inside the block that started it.
- `pause_after_load` waits once per run, after the last load and before the commit batch (or before the rollback of a use case that refused); a repeated attempt does not wait, because the other side is gone by then. A run that nobody lets go on fails after `timeout` (10 s).
- The plugin is loaded by name, `pytest_plugins = ["platina.testing.plugin"]`, not by being installed. It takes the app and the migrations from `[tool.platina]`, and the server from `PLATINA_TEST_DSN` or libpq's variables. The template gets the project's migrations, or the declared tables when it has none; the fixture `platina_schema` replaces that for another tool's schema.
- `snapshots(Order, count=st.integers(1, 9))` draws any value a column's type allows; a `Check` or an `@invariant` is not read, so the test gives those columns a strategy. A relation is loaded only when it is given; its rows then get this row's key, and all rows of one draw have keys that differ, but for a key a strategy was given. `operations(Order)` draws `.to` for columns and whole embedded values and `.add` for numbers; writes of foreign keys and relations are the test's own.
- The extra `platina[testing]` brings pytest, Hypothesis and the schema tooling. Unit tests with `Entity.stub` and `r.updated` need none of them.

We give users the same test tools we use. No in-memory fake DB is provided. Pure use cases do not need a DB, and for tests that do need a DB, real PostgreSQL is the right choice.

---

## Sources

- Hibernate ORM 7.0 Apache 2.0 relicensing: https://in.relation.to/2025/03/14/orm-asl/ , https://docs.hibernate.org/orm/7.0/migration-guide/
- psycopg pipeline mode: https://psycopg.org/psycopg3/docs/advanced/pipeline.html
- psycopg 3.3 t-string support: https://www.postgresql.org/about/news/psycopg-33-released-3187/
- psycopg async (asyncio, gevent): https://psycopg.org/psycopg3/docs/advanced/async.html
- psycopg Trio support discussion: https://github.com/psycopg/psycopg/issues/29
- PostgreSQL serialization failure handling: https://www.postgresql.org/docs/16/mvcc-serialization-failure-handling.html
- PEP 779 (free-threaded supported status): https://discuss.python.org/t/pep-779-criteria-for-supported-status-for-free-threaded-python/84319/123
- PEP 649/749, annotationlib: https://docs.python.org/3/library/annotationlib.html
- PEP 810 (explicit lazy imports): https://peps.python.org/pep-0810/
- Python 3.15 release: https://docs.python.org/3.15/whatsnew/3.15.html
- MySQL RETURNING request: https://bugs.mysql.com/bug.php?id=117915
- MariaDB INSERT…RETURNING: https://mariadb.com/kb/en/insertreturning/ , MariaDB 13.0 UPDATE…RETURNING: https://mariadb.com/resources/blog/announcing-mariadb-community-server-13-0-ga.md
- triopg / pgtrio: https://awesome.ecosyste.ms/projects/github.com%2Fpython-trio%2Ftriopg , https://pypi.org/project/pgtrio/0.5.1/
- Atlas license and v0.38 change: https://atlasgo.io/features , https://dev.to/mickelsamuel/atlas-paywalled-their-migration-linter-here-are-your-free-alternatives-4god
- sqldef: https://github.com/sqldef/sqldef
- Prisma TypedSQL DB connection requirement: https://www.prisma.io/docs/orm/v6/prisma-client/using-raw-sql/typedsql
- sqlc DB-based analysis: https://docs.sqlc.dev/en/latest/howto/generate.html
- outbox polling and CDC: https://encore.dev/articles/transactional-outbox-pattern , https://oneuptime.com/blog/post/2026-07-22-transactional-outbox-duplicate-events/view
- import-linter contracts: https://import-linter.readthedocs.io/en/v2.0/contract_types.html
- PyPI name and wheel check: https://pypi.org (checked directly on 2026-11-24)
- psycopg internal design (generators and wait, automatic async→sync conversion): https://psycopg.org/articles/tag/psycopg3 , https://www.postgresql.org/message-id/CA%2Bmi_8YaYErxx0L56Z1HdXkMmdMd-TSYZ%3DUDjQZAOSQ4zUTKPQ%40mail.gmail.com
- SQLAlchemy compilation cache: https://docs.sqlalchemy.org/en/21/faq/performance.html
- SQLAlchemy dialect compliance suite: https://sources.debian.org/src/sqlalchemy/2.0.45%2Bds1-1/README.dialects.rst
- Hibernate ActionQueue: https://vladmihalcea.com/hibernate-facts-knowing-flush-operations-order-matters/ , https://docs.hibernate.org/orm/7.2/javadocs/org/hibernate/engine/spi/ActionQueue.html , https://forum.hibernate.org/viewtopic.php?p=2431155
- Ecto Adapter behaviour: https://hexdocs.pm/ecto/3.7.0/Ecto.Adapter.Queryable.html
- free-threaded extension tooling support (mypyc, PyO3): https://py-free-threading.github.io/dependencies , https://docs.rs/crate/pyo3/0.28.0/source/guide/src/free-threading.md
- pytest-run-parallel: https://pypi.org/project/pytest-run-parallel
- Python 3.14 uuid7: https://docs.python.org/3.14/library/uuid.html
- SSI read locks per B-tree leaf page: https://postgresql.org/message-id/CAHXaXTy%3DaJROA0pXXifb%3DjkvP%2B2_62s9%2BictzqkmfhOJVjHWxg%40mail.gmail.com , https://www.interdb.jp/pg/pgsql05/09.html
- Discussion of descriptor fields and dataclass_transform constructor types (2026-10): https://discuss.python.org/t/plain-annotations-for-descriptor-backed-fields-orms-dataclass-transform/109427
- txid_status for checking commit outcome (rationale of the earlier proposal): https://www.enterprisedb.com/blog/traceable-commit-postgresql-10
