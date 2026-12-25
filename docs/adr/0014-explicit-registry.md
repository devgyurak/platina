# ADR-0014: The registry is an explicit object built at seal, not module state

- Status: Accepted (maintainer, 2026-12-01)
- Date: 2026-12-01
- Related: design sections 4.1, 4.12, 8.2 ("Validation time: import time -> seal time", "Module
  boundary declaration"), 10.3, 10.9; ADR-0001, ADR-0006, ADR-0012 (points 2 and 3); issues #9
  (part E2), #21 (`App`), #94 (use cases), #25 / #70 (migrations), #24 (`@query`), #16 (the
  compiler)

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- **What the documents say.**
  - Design 10.9: "During import, entities, Repositories and usecases are registered in a mutable
    registry", and a registration after seal is an error.
  - ADR-0012 point 3: "The mutable registry lives in `model`, with the declarations that
    register into it".
  - `.agents/rules/architecture.md`: "The registry is mutable during import and becomes an
    immutable `SealedRegistry` at `seal()`; registering after seal is an error. No module-level
    mutable state that changes after seal".
- **What the code does.** Nothing registers today. No `__init_subclass__` or decorator writes
  to module state; `Entity`, `@value` and `@event` only build per-class data
  (`__platina_layout__`, the field specs). The only module-level mutable state in the core is
  ADR-0002's fallback ID sequence. E2 is the first change that needs a registry.
- **Shared state is what decides.** Design 4.1 already has seal import `modules=`, which would
  fill a registry written at class creation too, so lazy imports alone do not decide. A
  process-wide registry would be:
  - written during import from any thread (free threading);
  - shared by tests: every unit test runs on 8 threads (design 11.10). The suite has 96 entity
    declarations - lines in `tests/**/*.py` that open a class with `Entity` as its first base
    (`class X(Entity`), any indentation, counted on 2026-12-01; `Order` and `User` 13 times
    each. 43 of them are in `tests/support/`, run by unit tests on 8 threads (the other 53 are
    type tests), and the fresh-module sources among them are built again by every test that
    uses them. A global registry would mix them and need clearing between tests, which threads
    make unsafe;
  - shared by two `App`s in one process.
- **Lazy imports (PEP 810), checked on CPython 3.15.2 (2026-12-01):**
  - after `lazy import shop.billing.models` the module has not run, so a registry written at
    class creation is empty until the first attribute access;
  - `importlib.import_module` at seal runs the module, and its classes are found in
    `vars(module)` by `__module__`;
  - `vars(module)` and iterating its items do not reify the module's own lazy imports: they
    appear as `lazy_import` objects, and the imported module runs only when the attribute is
    read. So reading a namespace runs no import.

## Decision
1. **No module state.** A declaration registers nothing anywhere. There is no global or
   module-level registry and no registration API.
2. **The registry is an explicit, immutable object** in `core/model` (`Registry`): the
   declarations an app consists of - entities, `@value` and `@event` classes, use cases
   (#94) and Repository classes (#14: the class, not the module-level instance, which holds
   nothing; seal checks its Finders and profiles) now; the `Module(...)`
   declarations of stage ③. Tests build one from classes (`Registry.of(...)`). `Registry`,
   `Registry.of`, `collect` and `seal_entities` are not exported from `platina`: an app says
   what it consists of only through `App(modules=[...])`.
3. **The core's contract: `collect(modules)` takes imported module objects and keeps the
   declarations each module defines.**
   - A class is attributed by its `__module__` and found in the module's namespace: a class
     re-exported from elsewhere belongs to the module that defines it.
   - A declaration that is not a class is attributed by the issue that adds it (#94's
     `@usecase` records the wrapped function's `__module__` / `__qualname__`, which is also
     ADR-0006's registry name; `Module(...)` is found by type in the package namespace).
   - An object bound under two names, or a module given twice, is collected once; the order is
     module order, then definition order.
   - Lazy-import objects in a namespace are skipped, never reified.
   - Attribution decides only what is collected. The boundary module that owns an entity
     (stage ③) stays design 8.2's: the nearest enclosing package that declares `Module(...)`,
     whichever entry of `modules=` found the class.
4. **`app` fills it at seal from `App(modules=[...])`** (#21): it imports the modules with
   `importlib.import_module`, then calls `collect` and the pure checks. Importing is the
   shell's part - `core` receives module objects or classes, never names to import - and what
   to import when a package is listed is #21's (below).
5. **Seal's pure checks take the `Registry` as an argument** and return the sealed entity map of
   `core/schema` (`seal_entities(registry)`, raising `SealError`). The map holds frozen metadata
   and classes, never the `Registry`. `app` adds the SQL-dependent stages and builds the
   `SealedRegistry` (ADR-0001, ADR-0012), unchanged.
6. **A class outside the registry is not part of the app.** A sealed declaration that reaches a
   declaration class through its annotations or specifiers - a relation target, an `Id[E]`
   key, an event's aggregate, a `@value` class used by an `embedded()` field or an event's
   field, a value inside a value - and finds it outside the registry is a `SealError` that names
   the class and its module. The hint depends on why the class is outside:
   - a class declared at module level in a module not given to `collect`: list that module in
     `App(modules=...)`;
   - a class nested in another class or built in a function (its `__qualname__` has a `.` or
     `<locals>`): it is never collected, even when its module is listed, so the hint is to
     declare it at module level.

   Using one at run time is #21's to reject. "Registering after seal is an error" disappears:
   there is nothing to register into (remove rather than detect).
7. **Code reads sealed metadata from arguments.** Class-level operations (`Order.status == x`,
   `.to()`, `.path()`, class creation) never read a registry; code that needs sealed data (the
   engine, the planner, `sql`, the driver's adapters, `migrate`) receives it as an argument
   (ADR-0012).

**Left to #21: what a listed package imports.** `modules=["shop.billing"]` may name a package;
the contract of point 3 holds either way, and the maintainer comments on #21.

The two ways that were open:
- (a) Seal imports the package and every submodule under it (`pkgutil`). The list stays short
  and names boundaries, as design 4.1 does. Cost: seal imports the package's test modules and
  `__main__` too, and when one of those imports fails, seal fails.
- (b) The list names every module that holds declarations; seal imports exactly those. Nothing
  depends on import side effects. Cost: the list grows with the modules; design 4.1 is amended
  (`modules=` then names Python modules, not boundaries); an entity in a module left off the
  list that no listed declaration names is silently absent (below).

**Decided with #21 (Proposed, 2026-12-24): (a), without `__main__`: a package stands for itself
and every module under it**, imported in the order of their names. Design 4.1 writes
`modules=["shop.billing"]`, and with "only what is listed" a forgotten module is found when a use
case of it first runs. The cost is that seal imports test modules kept inside the package; an
import that fails there is a `SealError` that names the module and says to list the package's
modules one by one. That is the way to leave a module out, so there is no `ignore=` option.
Probed on CPython 3.14: `pkgutil.iter_modules` lists `__main__`, does not list a directory without
an `__init__.py`, and works for a namespace package; `walk_packages` swallows an `ImportError` of a
subpackage, so it is not used. A write of an entity outside the registry is a `UsageError` of the
run, as is running a use case outside it.

## Consequences
- **Easier:** each test builds its own registry, so tests stay independent on 8 threads; two
  apps in one process never share state; a lazy import in the app cannot empty the registry.
- **Harder:** an app must list its modules. An entity in an unlisted module that a listed
  declaration names is a `SealError` with the hint; **one nobody names is silently absent**
  from the app. A class built in a function, nested in another class, or whose `__module__`
  was rewritten is never collected; only `Registry.of(...)` can include it.
- **To watch:**
  - An absent entity's table looks unused to `migrate`: autogenerate would emit `drop_table`
    and the drift check would misreport it. #25 / #70 make sure migrate never drops a table
    without saying so.
  - Design 4.12's `orders.summaries(user_id=uid).compile()` renders SQL with no sealed-data
    argument, against point 7: `@query` (#24) and the compiler (#16) decide whether `compile`
    takes the sealed map, or the test kit supplies it. Design 4.12 is left as it is.
- **The rewording made with the acceptance:**
  - **Design 10.9** (+ KO), first two bullets: "A declaration registers nothing. At seal, `app`
    imports the modules of `App(modules=[...])` and builds an immutable `Registry` of the
    declarations they define - entities, values, events, Repositories, use cases and
    `Module(...)` declarations (ADR-0014); seal's pure checks take it as an argument. When all
    validations pass, `seal()` creates an immutable `SealedRegistry`; a class outside the
    registry is not part of the app. Even in a free-threaded environment, the metadata shared at
    runtime needs no locks." The fourth bullet: "the pure checks ... and the `Registry` they
    read are in `core/model`". Design 10.3's tree: `model/` "mutable registry" -> "`Registry`".
  - **ADR-0012**, amended in place: point 3, "The `Registry` (ADR-0014) lives in `model`, with
    the pure checks that read it, so no lower package can import it"; point 2(b), "the
    registry and seal's pure checks go to the declarations"; the `model` row of the table, "the
    `Registry`"; a History line.
  - **ADR-0001**, amended in place: "and the mutable registry" becomes "and the `Registry`
    (ADR-0014)"; a History line.
  - **`.agents/rules/architecture.md`**, "Data and metadata": "A declaration registers nothing:
    `app` builds an immutable `Registry` from `App(modules=[...])` at seal and the core's pure
    checks take it as an argument (ADR-0014); the result is an immutable `SealedRegistry`. No
    module-level state that a declaration or seal writes (free-threaded safety, design section
    10.9); a `ContextVar` is per context. The one exception is ADR-0002's fallback ID sequence
    ..." (then `make agents-sync`).
  - The `model` package docstring; `docs/architecture.md` (the ADR-0012 row, a new ADR-0014
    row); `CHANGELOG.md` Unreleased.
  - Smaller wording: design 8.2 "a registered entity" (`Load.after`) -> "an entity of the
    registry"; the `platina.migrate` docstring "registry -> MetaData" -> "the sealed entity map
    -> MetaData"; ADR-0006's "the issue that introduces `@usecase` and the registry" -> #94 and
    this ADR.

## Alternatives considered
- **A module-level registry filled at class creation** (design 10.9 as written): shared by
  every `App` and test, written from any thread, and empty under a lazy import until first use.
- **A registry passed at class creation** (`class Order(Entity, registry=r)`): explicit, but a
  second keyword on every declaration, and every model module must reach the registry object
  before its classes exist.
- **A global registry with a reset hook for tests:** still module state; a reset is unsafe while
  other threads declare classes.
- **Finding the missing entities by walking the live entity classes**
  (`Entity.__subclasses__()`): process-wide state - the classes of other tests and other apps
  show up too - and a class built in a function is still there after the function returns and
  `gc.collect()` runs (measured by the maintainer, 2026-12-01).

## History
- 2026-12-01 - created (Proposed), from the E plan of #9 (maintainer decision 1: an explicit
  registry). Revised after the maintainer's review (embedded values, issue numbers, the test
  count, submodules left to #21, reading sealed metadata) and an architect review (the contract
  covers declarations that are not classes, collection vs boundary ownership, a silently absent
  entity, design 4.12's `compile()`, `vars()` under lazy imports, the rewording list).
- 2026-12-01 - accepted by the maintainer: the silently absent entity is an accepted residual
  gap; a nested or function-local class gets its own `SealError` hint (declare it at module
  level); design 4.12's `compile()` is left to #24 / #16; `Entity.__subclasses__()` is rejected
  as an alternative.
- 2026-12-24 - amended in place with #11, which declares `Repository` with its Finders: Decision 2
  says when Repositories join the registry (when a seal check first reads one). Same direction.
- 2026-12-24 - amended in place with #94: use cases are in the registry, and Decision 6 covers the
  classes a use case's parameters name. Same direction.
- 2026-12-24 - amended in place with #14: Repositories are in the registry as their classes, found
  like every other class. Same direction.
- 2026-12-24 - amended in place with #21 (Proposed): what a listed package imports.
