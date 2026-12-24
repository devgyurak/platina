# ADR-0012: Layering inside `platina.core`

- Status: Accepted (maintainer, 2026-11-30)
- Date: 2026-11-30
- Related: design sections 4.2, 4.6, 10.3-10.9; ADR-0001, ADR-0002, ADR-0004, ADR-0010,
  ADR-0011; issue #9 (and #10-#15, which build on the order), #16 (the dialect port); spike 0008

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- **Today:** import-linter orders `platina` as a whole and treats `core` as one layer (design
  10.4). The core subpackages may import each other in any direction, cycles included, and the
  guards check only external modules. #9 is the first change that imports across them.
- **The declarations sit above the value packages.** Class access to a field builds values for
  nearly every other core package (architect review on #9, design 10.8):
  - `Column.__eq__` builds a `Pred` (`expr`);
  - `.to()` builds an `Op` (`changes`);
  - `Relation` derives from `LoadPath` (`plan`, ADR-0004 Decision 3);
  - `Entity.set` / `where` build `Changes` / `RowSet` (`changes`);
  - instance access reads snapshot storage (`snapshot`).
- **The sealed metadata sits below the packages that read it.** The engine, the planner, the SQL
  compiler, the driver's type adapters (#18), `migrate` and `codegen` read what seal produced. It
  must be immutable after seal (design 10.9, free-threading). It also holds expressions:
  - an entity's `Meta.checks` / `Meta.indexes` lambdas, which seal evaluates into `Pred`s and
    orderings and `migrate` turns into constraints (design 4.2);
  - server defaults.
- **The engine and the planner take a dialect.** `run_usecase(uc, args, policy, d: Dialect)`,
  `stage.compile(d, ...)` and `commit_plan(changes, d, ...)` (design 10.5). The core may not import
  `sql` (10.4).
- **The questions.** In its design review on #9 the architect proposed one linear order, from
  the top: `schema > engine > planner > plan | changes > snapshot > expr > <meta> > errors`. The
  declarations were in `schema` and a new package at the bottom held the metadata. The maintainer
  agreed with the direction and asked:
  - (a) why `schema` must be above `engine` / `planner`, compared with independent siblings;
  - (b) whether the bottom should instead keep the name `schema`, in 10.3's original sense
    (metadata, type mapping, registry), with a new name for the declarations.

## Decision
A second layers contract orders the subpackages of `platina.core`, from the top:

```toml
[[tool.importlinter.contracts]]
name = "core layers: declarations | engine -> values -> metadata (ADR-0012)"
type = "layers"
containers = ["platina.core"]
exhaustive = true
layers = [
    "model | engine",
    "planner | plan",
    "changes",
    "snapshot",
    "schema",
    "expr",
    "errors",
]
```

A `forbidden` contract `platina.core.model -> platina.core.planner` joins it. `TYPE_CHECKING`
imports count: there is no `exclude_type_checking_imports`.

| Package | Holds |
|---|---|
| `model` (new) | the declaration surface: `Entity`, `@value`, `@event`, field specifiers, `Col` / `Rel` / `Owned` and their class-access objects `Column` / `Relation` / `OwnedRelation`; `@usecase` / `@step`, `Repository` / `Finder`, `Load` / `Profile` / `LoadAfter`, `@dto`; the `Registry` (ADR-0014); seal's pure checks (ADR-0001) |
| `engine` | the engine (10.5), Commands, `RunResult` |
| `planner` | the commit planner (10.7) |
| `plan` | `LoadPath`, the sealed load plan and its stages; the run options `@usecase` takes (`Isolation`, `Retry`, the timeout) as plain data; `Now` / `INJECTED`; the sealed use-case record the engine runs |
| `changes` | `Op`, `RelOp`, `AddOp`, `Changes`, `RowSet`, `Bound` (`then` adds one to a `Changes`, 4.6), `insert` / `emit` / `then`, `+`, `chain`, the final diff |
| `snapshot` | snapshot storage and states (new / loaded / ref / chain view), move marks, and the invocation context the engine installs (ADR-0002's ID source) |
| `schema` | frozen entity metadata: field, relation and entity information; the `Check` / `Index` / server-default expressions seal evaluated; the type mapping as data; the sealed entity map |
| `expr` | the expression AST (base `Node`), the operand marker `Expr[O]` (not exported) that `Column` and `Pred` derive from, `Pred`, `ColumnRef`, `RelationRef`, `UseIsNull` |
| `errors` | the exception hierarchy (imports nothing from `platina`) |

**Queries** (`select` / `join` / `@query`) are not placed yet; #52 places them.

**The dialect port** (`Dialect`, `CompiledSQL`, `DialectCapabilities`), which `sql` implements,
sits in `engine` (#16). The engine is its only caller: `plan` gives AST nodes and `planner` gives
statements as data, and neither names a dialect. The port's signatures use both, so it could not
sit below them. (Until #16 this ADR assumed that `plan` and `planner` would call it, and
constrained it to `changes` or lower.)

1. **(a) Declarations and the engine are independent siblings.**
   - **What differs from the linear order.** Both orders forbid `engine -> model`, since a lower
     layer never imports a higher one. They differ only in `model -> engine`.
   - **Why forbid it.** Siblings keep a declaration from reaching the engine's state machine,
     Commands or retry loop, so the engine can change without touching what users declare.
   - **The cost.** The vocabulary both use must live below both:
     - the run options of `@usecase(isolation=..., retry=Retry(...), timeout=...)` (4.6) are data
       in `plan`;
     - the engine takes the sealed use-case record, never the `Usecase` object `@usecase`
       returns;
     - the invocation context that the engine installs and `Order(...)` reads (ADR-0002) is in
       `snapshot`.
   - **`planner`** sits below `engine` because the engine calls it. The `forbidden` contract then
     closes `model -> planner`, which the layers alone would permit.
2. **(b) The bottom keeps the name `schema`; the declarations get the new name `model`.**
   - **What is the same either way.** The structure. Today's `schema` docstring ("Entity, value
     and event metadata, type mapping, the registry and seal validation") splits under both
     options: the registry and seal's pure checks go to the declarations, and the rest
     stays at the bottom.
   - **What differs.** Which half keeps the existing name.
   - **Why the bottom.** The bottom is what every core package below `model`, and `sql`,
     `drivers`, `migrate` and `codegen` too, import. What they read is a schema in the database
     sense: tables, columns, types, constraints. This option keeps the existing name for that
     half.
   - **Neither option is visible to users.** `platina` re-exports the declarations (ADR-0001),
     so only contributors see the name.
   - **The name `model`** covers entities, values, events and use cases. `entity` would cover
     only the first.
3. **The registry splits three ways.**
   - The `Registry` (ADR-0014) lives in `model`, with the pure checks that read it, so no lower
     package can import it.
   - The sealed entity map lives in `schema`.
   - The `SealedRegistry` of design 10.9 also holds use cases, Repositories and the load plans
     `sql` compiled, so it lives in `app`, which builds it (ADR-0001).
4. **Lower values hold references, not declaration objects.**
   - AST nodes hold `ColumnRef(owner, name)`, never a `Column` (already decided on #9).
   - A relation operation names its relation the same way, so `changes` needs nothing from
     `plan`.
   - `plan` uses only `LoadPath`'s interface, never `Relation`.
   - A Finder ref holds the Finder's `ColumnRef` and its argument, and an AST operand is never a
     snapshot.
5. **`plan` sits above `changes`.** `Load.after` returns a `RowSet` (ADR-0011). `RowSet` belongs
   in `changes`: `Entity.where` builds it, and it receives `.set` / `.delete()` (ADR-0010).
6. **`schema` sits above `expr`,** because entity metadata holds evaluated expressions (Context).
   `expr` needs nothing from `schema`: a column's SQL type comes from the registry at seal
   (ADR-0011 point 5), and seal runs in `model` / `app`.

**Evidence** (import-linter 2.17, scratch package tree with this contract and the `forbidden`
one, 2026-11-30):
- **Kept:**
  - `model` -> `plan`, `changes`, `snapshot`, `schema`;
  - `engine` -> `planner`, `plan`;
  - `planner` -> `changes`;
  - `plan` -> `changes`;
  - `changes` -> `snapshot`;
  - `snapshot` -> `schema`;
  - `schema` -> `expr`;
  - `expr` -> `errors`.
- **Broken:**
  - `engine` -> `model`, including through a `TYPE_CHECKING` import;
  - `model` -> `engine`;
  - `model` -> `planner`;
  - `planner` <-> `plan`;
  - `changes` -> `plan`;
  - `snapshot` -> `changes`;
  - `schema` -> `snapshot`;
  - `expr` -> `schema`.
- In the repository both contracts hold on the empty packages, `model` included.
- The dialect port is not in the evidence: #16 placed it later.

## Consequences
- **Enforcement.** Import cycles between core subpackages fail import-linter from now on. Cycles
  inside one subpackage still pass. The packages are empty, so the contracts hold today; #9 is
  the first change checked against them.
- **The shell gets core parts, not the `SealedRegistry`.** `SealedRegistry` lives in `app`, and
  `outbox`, `migrate` and `codegen` sit below `app`, so they cannot name its type. They are given
  the core parts they need:
  - the sealed entity map of `schema` (`migrate`'s registry to `MetaData`, `codegen`);
  - the sealed use-case records of `plan` (the `outbox` dispatcher's executor, ADR-0001).
- **Made with the acceptance:**
  - the empty `platina.core.model` package (docstring only);
  - the `forbidden` contract;
  - the `schema` and `snapshot` docstrings rewritten to this ADR;
  - ADR-0001 amended in place: the pure checks and the mutable registry are in `core/model`, and
    `SealedRegistry` is in `app`; the split by purity is unchanged;
  - design 10.3, 10.4, 10.8 and 10.9 (+ KO). The first record of #9's decisions put the
    descriptors in `core/schema`. The architect's placement stays (descriptors next to the
    declarations, not in `snapshot`); only the package name changes.
- **Left to others:**
  - design 10.5's sketch `run_usecase(uc: Usecase, ...)` reads as the sealed use-case record;
  - #9's title and body name `core/schema`; the maintainer edits them.
- **Reversibility.** Relaxing an independence later is a one-line contract change plus an
  amendment here. Tightening one after code depends on it would mean moving code.
- **To watch:**
  - If the engine turns out to need a declaration, move the data it needs into `schema` (entity
    data) or into the sealed use-case record in `plan` (run data). Do not merge the top layer.
  - If `select` lives in `expr`, `.join(Order.items)` needs a type in `expr` or lower that
    `Relation` implements (#52).
  - A `Bound` (`changes`) holds the use case's registry name or its `plan` record, never the
    `Usecase` object, not even as a `TYPE_CHECKING` generic parameter. Injection markers
    (`Now` / `INJECTED`) reach the engine as data in the sealed use-case record.

## Alternatives considered
- **The architect's linear order** (`schema` with the declarations on top, a new bottom package):
  - the structure is equal or looser: it permits `schema -> engine` and `schema -> planner`;
  - the existing metadata name goes to the other half, and the bottom needs a weaker name
    (`meta`, `info`);
  - it keeps ADR-0001, design 10.9 and #9's title literally true, which is its whole advantage.
- **No contract inside the core:** cycles pass, and #10-#15 would set the order by accident.
- **Declarations at the bottom:** impossible. Class access builds `Pred` / `Op` / `LoadPath`
  values, so the bottom would import the packages above it.
- **`plan | changes` as siblings** (the architect's order): `RowSet` would have to sit below both,
  where its `.set` / `.delete()` could not build `changes` values (ADR-0010).
- **`expr` above `schema`** (the first draft of this ADR): entity metadata could not hold the
  checks and indexes seal evaluates.

## History
- 2026-11-30 - created (Proposed), from the architect's design review on #9 and the maintainer's
  questions (a) and (b). Revised after an architect review of the draft: `schema` above `expr`,
  `SealedRegistry` in `app`, the run options, the invocation context and the dialect port placed
  below both top siblings, the use-case surface placed, and the contract checked edge by edge.
- 2026-11-30 - the maintainer's review: the dialect port is no longer placed in `expr`, only
  constrained to `changes` or lower until #16 fixes its signature; a Consequence says the shell
  receives core parts, not the `SealedRegistry`; the `model` package and the `forbidden`
  contract are created with the acceptance.
- 2026-11-30 - accepted by the maintainer.
- 2026-11-30 - amended in place (#9's column operations, spike 0011): the `expr` row names the AST base
  `Node` and the operand marker `Expr[O]` (one class, covariant in its owner).
- 2026-11-30 - amended in place (#9's relations): the `expr` row adds `RelationRef`, which relation
  operations hold, and calls `Expr[O]` the operand marker, not exported (design 8.2).
- 2026-12-01 - amended in place after ADR-0014: the registry is an explicit `Registry` that
  seal builds from the app's modules and the pure checks read, not a mutable registry the
  declarations register into (point 2(b), point 3, the `model` row). Same direction.
- 2026-12-24 - amended in place (#94): `Now` and `INJECTED` are in `plan`, not in `model`, because the sealed
  use-case record says which parameter is filled with what. Same direction.
- 2026-12-24 - amended in place (#14): `Load`, `Profile` and `LoadAfter` are in `model`: `Load.after`
  is typed over `Entity`, which `plan` cannot import. `plan` keeps `LoadPath` and the sealed plan.
  Same direction.
- 2026-12-24 - amended in place (#16, not yet read by the maintainer): the dialect port is placed in
  `engine`, because the plan and the planner give data and the engine is the only caller.
