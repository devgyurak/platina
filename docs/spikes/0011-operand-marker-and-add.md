# Spike 0011: The public operand marker and the typing of `.add()`

- Design section: 8.2 "Field type surface" (`Column` has no base class yet; the marker's name and
  owner-typed form "are settled in the design check of #9's relations and operations part, by type
  tests under both checkers"); no section 9 checkbox
- Issue: #9 (part C1, the marker, embedded paths and column operations)
- Date: 2026-11-30
- Code: `spikes/0011-operand-marker-and-add/` (throwaway; raw output in `results/`, git-ignored)

## Question
1. **The marker.** Design 8.2 decided the direction (maintainer, 2026-11-30): one public operand
   marker that `Column`, `Pred` and orderings share, covariant in its owner, which AST node fields
   never name. The stubs had two classes, an unowned `Expr` and `OwnedExpr[O](Expr)`. Is one
   covariant generic class `Expr[O]` (with `Expr[object]` where the stubs took the unowned `Expr`)
   enough, or do the two shapes behave differently somewhere? With `Column` deriving from the
   marker, do the existing type tests (owner covariance, value invariance) still hold?
2. **`.add()`.** The maintainer decided that `.add(delta)` (an increment) is a type error on every
   column whose value is not `int`, `float` or `Decimal` (#9 C1 decision 4f). Two shapes: three
   self-typed overloads (`self: Column[O, int]` / `float` / `Decimal`), or one constrained type
   variable. Which one rejects strings, `bool`, enums, `IntEnum`, nullable numbers, keys and whole
   embedded values in both checkers?

The marker holds with one class if every probed line gets the same verdict as with two. A `.add()`
shape holds if both checkers reject every `R` line and accept every `A` line.

## Setup
Python 3.14.7, pyright 1.1.414 (strict, the project configuration), mypy 2.4.1 (`--strict`, the
project configuration). The probes run on a scratch worktree of e19191b (the real `Entity`,
`@value`, `Col` and field specifiers of #96, so `dataclass_transform` is the real one), patched by
the spike's scripts:
- `marker/make_variant.py`: renames the AST base `nodes.Expr` to `Node` (`column(server_default=...)`
  takes `Node`), adds `platina/core/expr/operand.py` with the marker, makes `Column` and `Pred`
  derive from it, and gives `Column` probe-only `to()`, `path()` and `desc()` (returning an
  `Ordering[O]` that derives from the marker).
  - **V1:** `class Expr(Generic[_O_co])` (declared covariant).
  - **V2:** `class Expr` and `class OwnedExpr(Expr, Generic[_O_co])`, as in the stubs.
- `add/patch_add.py`: on V1, adds `.add()` in shape **A** (three overloads) or **B**
  (`_N = TypeVar("_N", int, float, Decimal)`, `def add(self: Column[_O_co, _N], delta: _N)`).

## Method
`spikes/0011-operand-marker-and-add/run.sh WORKTREE`, where `WORKTREE` is
`git worktree add --detach <dir> e19191b`. For each marker variant it copies the probe templates
(`marker/*.py.tmpl`, `OWNED` and `ANY_EXPR` filled in) to the worktree's `tests/typing/`, runs
`pyright` and `mypy` on them, then removes them and runs `python -m tools.typetests` (the ten
existing type-test files). For each `.add()` shape it runs both checkers on `add/probe_add.py`
and prints one row per `# A..` / `# R..` line (`tabulate.py`).

## Observations

### The marker (V1 = one class, V2 = two classes)
Every line has the same verdict and the same codes in V1 and V2. "Both" means pyright and mypy.

| Line | Verdict (both checkers, both variants) |
|---|---|
| `Column[Order, T]`, `Pred[Order]`, `.desc()`, `path(...)` passed as `Expr[Order]` and as the unowned type | accepted |
| `Index`-style `lambda: (Order.number, Order.total, Order.number.desc())` as `Callable[[], tuple[<unowned>, ...]]` | accepted; mypy does not read the columns through `Col.__get__`'s instance overload there |
| `emit_each(**fields: Expr[O])` on a `SetChange[Order]`, a column of `Order` and a path | accepted |
| the same with a predicate and an ordering of `Order` | **accepted**: a receiver-fixed marker parameter is broad |
| another entity's column as `Expr[Order]` / in `emit_each` | rejected: pyright `reportArgumentType`, mypy `arg-type` (mypy names the value type `Money`: its column-as-value reading, spike 0001) |
| a value (`"A-1"`) as the unowned type | rejected (`reportArgumentType` / `arg-type`) |
| `Pred[Wallet]` as `Expr[Order]` | rejected (same codes) |
| `Expr[object]` returned as `Expr[Order]` (covariance only) | rejected (`reportReturnType` / `return-value`) |
| `Expr[Order]` returned as `Column[Order, Any]` or as `Pred[Order]` | rejected (same codes) |
| `where(Order.number)`, `where(Order.number.desc())` with `where(*preds: Pred[Order])` | rejected (`reportArgumentType` / `arg-type`) |
| `Order.total.path(Wallet.balance)`, `Order.number.to(1)` | rejected (`reportArgumentType` / `arg-type`) |
| `column(server_default=Order.number)` with `server_default: Node` | rejected (pyright `reportArgumentType`, mypy `call-overload`) |
| an ownerless operand typed `Expr[Never]` passed as `Expr[Order]` | **accepted** (covariance) |
| `select_from(**columns: Expr[O])` with columns of `Order` and `Wallet` | pyright solves `Order \| Wallet`, mypy `Entity` (ADR-0004 Decision 4, unchanged) |
| the ten existing type-test files with the marker as `Column`'s base | `typetests: 0 problem(s) in 10 file(s)`, both variants (the variance pins of `Column` hold) |

### `.add()`

| Line | Shape A (three overloads) | Shape B (constrained type variable) |
|---|---|---|
| A1-A4 `int` / `float` (also an `int` delta) / `Decimal` column | accepted, both | accepted, both |
| A5 `Order.total.path(Money.amount).add(Decimal(1))` | accepted, both | accepted, both |
| A6-A8 an `identity` key, an fk to one and `version_column()`, all `Col[int]` | accepted, both | accepted, both |
| R1 `str` | rejected: pyright `reportAttributeAccessIssue` (+ `reportUnknownMemberType`), mypy `misc` (+ `call-overload`) | pyright rejects, **mypy accepts** |
| R2 `bool` | rejected: pyright as R1, mypy `misc` | **both accept** |
| R3 `Enum`, R5 `StrEnum` | rejected as R1 | pyright rejects, **mypy accepts** |
| R4 `IntEnum` | rejected: pyright as R1, mypy `misc` | **both accept** |
| R6 `int \| None` | rejected: pyright as R1, mypy `misc` | pyright rejects, **mypy accepts** |
| R7 a `uuid7` key, R8 an `Id` fk | rejected as R1 | pyright as R1; mypy `arg-type` for the `UUID(int=1)` delta, but **accepts** a delta of the key's own type (`Order.id.add(order.id)`, found by the reproduction) |
| R9 a whole embedded value (`Order.total.add(Money(...))`) | rejected as R1 | pyright rejects, **mypy accepts** |
| R10 an `int` delta on a `Decimal` column, R11 a `float` delta on an `int` column | rejected: `reportArgumentType` / `arg-type` | same |

## Verdict
- **The marker: one covariant class holds.** V1 and V2 give the same verdict and codes on every
  probed line, and V2's unowned `Expr` plays exactly the part of V1's `Expr[object]`. With the marker as
  `Column`'s base the existing pins hold. Two facts come with it:
  - an operand typed `Expr[Never]` passes every receiver-fixed place, so an ownerless expression
    is `Expr[object]` and nothing builds an `Expr[Never]`;
  - a receiver-fixed `Expr[O]` parameter also takes a predicate or an ordering of `O`; each such
    place picks a narrower type when it is built.
- **`.add()`: shape A holds, shape B does not.** The three self-typed overloads reject every `R`
  line in both checkers. The constrained type variable lets both checkers accept `bool` and
  `IntEnum`, and mypy most of the rest. Keys and `version` typed `Col[int]` (A6-A8) pass the types
  in either shape, so the run-time rule stays.

**Consequence:** the maintainer's decisions of 2026-11-30 (#9 C1) stand as taken: the marker is
`Expr[O]` in `core/expr`, the AST base is `Node`, and `.add()` is shape A plus the run-time rule.
They are recorded in design 8.2 and ADR-0004 (amended in place).

## Reproduction
- **Who / when:** type-reviewer (Claude agent), 2026-11-30, from this write-up only; the spike's
  own code was read only after every probe below had run (to locate the two differences).
- **Versions:** Python 3.14.7, pyright 1.1.414, mypy 2.4.1 (compiled), the project's uv
  environment; pyright with the project configuration (strict on `tests/typing`), mypy with the
  project configuration (`strict = true`, `mypy_path = "src"`), both run from the worktree root.
- **Rebuilt:** a scratch worktree of e19191b (since removed) patched by my own script: `nodes.Expr`
  renamed `Node` (`ServerNow`, `server_now()`, `FieldSpec.server_default` and
  `column(server_default=...)` take `Node`); `core/expr/operand.py` with V1 `Expr(Generic[_O_co])`
  or V2 `Expr` + `OwnedExpr(Expr, Generic[_O_co])`, and `Ordering` deriving from the owned form;
  `Column` and `Pred` deriving from the marker; probe-only `to(value: T) -> Op[O]`,
  `path(sub: Column[T, U]) -> Column[O, U]`, `desc() -> Ordering[O]`; `.add()` shape A (three
  self-typed overloads returning `Op[O]`) or B (`_N = TypeVar("_N", int, float, Decimal)`). Both
  checkers were clean on `src/platina/core` after every patch. The probes (my own lines, about 50
  for the marker and 50 for `.add()`) sat in `tests/typing/probe_*.py` and used the real `Entity`,
  `@value`, `@event`, `Col` and specifiers; a deliberately wrong `assert_type` confirmed that
  `tools.typetests` resolved the patched `src` of the worktree.

**The marker.** Every row of the table reproduces in both variants with the same codes:
`Column` / `Pred` / `.desc()` / `path(...)` as `Expr[Order]` and as the unowned type (accepted);
the `Index`-style lambda (accepted); `emit_each` with a column and a path (accepted), and with a
predicate and an ordering (accepted, broad); another entity's column as `Expr[Order]` and in
`emit_each` (`reportArgumentType` / `arg-type`, mypy names `Money`); `"A-1"` as the unowned type,
`Pred[Wallet]` as `Expr[Order]`, `where(Order.number)`, `where(Order.number.desc())` (also the real
`Order.where`), `Order.total.path(Wallet.balance)`, `Order.number.to(1)` (`reportArgumentType` /
`arg-type`); the three return-type rows (`reportReturnType` / `return-value`); `Expr[Never]` as
`Expr[Order]` (accepted); `select_from` (pyright `Rows[Order | Wallet]`, mypy `Rows[Entity]`);
`typetests: 0 problem(s) in 10 file(s)` in V1 and in V2. Agree.

One code differs by form, not by verdict: `column(server_default=Order.number)` as a bare call
gives pyright `reportArgumentType` and mypy `call-overload`, as written; as the default of a
declared field (`x: Col[str] = column(server_default=Order.number)`, in a class body or at module
level) pyright adds `reportUnknownVariableType`. A `fail_*.py` marker on the field form must list
both pyright codes.

**`.add()`.** Shape A reproduces on every row, codes included (A1-A8 accepted by both; R1-R9
pyright `reportAttributeAccessIssue` + `reportUnknownMemberType`, mypy `misc` "Invalid self
argument", plus `call-overload` exactly when the delta is none of `int` / `float` / `Decimal`;
R10, R11 `reportArgumentType` / `arg-type`). Shape B reproduces on R1-R6, R9-R11, with one
difference:

- **R7 / R8 under B depend on the delta.** The write-up's "mypy `arg-type`" reproduces with a plain
  `UUID` delta (the spike's probe uses `UUID(int=1)`); mypy's message is `incompatible type "UUID";
  expected "Id[Order]"`, so it rejects the delta, not the column. With the key's own type as the
  delta (`Order.id.add(order.id)`, an `Id` fk with an `Id` delta) mypy **accepts**, like R1, R3, R5,
  R6, R9. Under B mypy binds `_N` to the column's value type through `self` and ignores the
  constraints (`reveal_type(Order.number.add("x"))` is `Op[Order]`), so every B row is rejected by
  mypy only when the delta's type differs from the column's. Shape A rejects R7 / R8 with every
  delta tried (`Id`, `UUID`, `int`, `Decimal`). This makes shape B worse than recorded and leaves
  the verdict unchanged.

**Added (not in the write-up).**

| Probe | V1 | V2 |
|---|---|---|
| `isinstance(x, Expr)` with `x: object`, then `x` passed as the owned `Expr[Order]` | narrows to `Expr[Unknown]` / `Expr[Any]`; pyright `reportUnknownArgumentType`, **mypy accepts** (an `Any` leak) | narrows to `Expr`; rejected by both (`reportArgumentType` / `arg-type`) |
| `isinstance` to the owned class, to `Column` or to `Pred` from `object` | `Unknown` / `Any` parameters in both checkers, same in both variants (any generic class) | same |
| `isinstance` from a declared `Column[Order, str] \| str` | keeps `Column[Order, str]` in both checkers | same |
| `def is_operand(x: object) -> TypeIs[Expr[object]]`, then as `Expr[Order]` | narrows to `Expr[object]`; rejected by both (`reportArgumentType` / `arg-type`) | not needed |
| `isinstance(x, Expr[Order])` | pyright `reportArgumentType` (+ `reportUnnecessaryIsInstance`), mypy `misc`; `TypeError` at run time | `TypeError` at run time (`Expr` is not subscriptable) |
| run time: `isinstance(..., Expr)` for an entity column, a `@value` column, a `Pred`; `server_now()` | `True`, `True`, `True`; `False` (it is a `Node`) | same; `OwnedExpr` also `True` |
| an `@event` column (`OrderPaid.order_id`) as `Expr[Order]`; in `select_from` | rejected (`reportArgumentType` / `arg-type`, mypy names `Id[Order]`); solves `OrderPaid` in both | same |
| a `@value` column (`Money.amount`) as `Expr[Order]`; as the unowned type | rejected (same codes); accepted | same |
| `Pred[Order \| Wallet]` as `Expr[Order]` and in `Order.where`; `Order.number`, `Pred[Wallet]` as `Expr[Order \| Wallet]` | rejected (same codes); accepted | same |
| `server_now()` (a `Node`) as the unowned marker; `Ordering[Order]` returned as `Pred[Order]` | rejected (`reportArgumentType` / `arg-type`; `reportReturnType` / `return-value`) | same |
| `order.set(Order.number.to("A-2"))`; `order.set(Wallet.balance.to(...))`; `order.set(op: Op[Wallet])` | accepted; rejected; rejected (`reportArgumentType` / `arg-type`) | same |

`.add()` extras (shape A / shape B): an `int` delta on a `float` column is accepted by both and
reveals `Op[Order]` in both; an `int` column passed where `Column[Order, float]` is expected is
rejected by both (value invariance, no promotion through `Column`); a `Decimal` delta on a `float`
column and a `float` delta on a `Decimal` column are rejected by both checkers in both shapes;
`Order.count.add(True)` is accepted everywhere (a `bool` delta is an `int`); `Col[Decimal | None]`
is rejected by A (`misc`), by pyright only under B; `bool` and `IntEnum` columns with an `int`
delta under B: pyright accepts, mypy `arg-type`; the `.add()` of another entity's, a `@value`'s or
an `@event`'s column in `order.set(...)` is rejected by both. **`Col[UserNo]` with
`UserNo = NewType("UserNo", int)`: shape A rejects it in both checkers (`reportAttributeAccessIssue`
/ `misc`), shape B accepts it** - a cost of shape A not listed above: the value parameter is
invariant, so a `NewType` over `int` (like `bool` and `IntEnum`) is not an `int` column.

**Verdict: agree.** Both verdicts reproduce: one covariant `Expr[O]` holds (every row of the
table gives the same verdict and codes in V1 and V2, and the ten type-test files pass), and shape
A holds while shape B does not. The differences are precise, not reversals: the R7 / R8 shape-B
mypy result depends on the delta (with an `Id` delta mypy accepts the key), and the
`server_default` row adds `reportUnknownVariableType` when written as a field default. The one
place where V1 and V2 differ is `isinstance` narrowing from `object`: V1 yields `Expr[Unknown]` /
`Expr[Any]`, which mypy then accepts as any `Expr[O]`; code that dispatches on the marker should
narrow through a `TypeIs[Expr[object]]` helper. `NewType` columns are rejected by shape A.
