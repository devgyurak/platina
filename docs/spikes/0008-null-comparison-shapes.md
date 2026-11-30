# Spike 0008: Null tests, comparisons with `None`, enum ordering and embedded comparisons

- Design section: 9.6, Phase 1a (a follow-up of 9.1 and of spike 0006 O5 and O10 for the build
  issue #9)
- Issue: #9
- Date: 2026-11-26
- Code: `spikes/0008-null-comparison-shapes/` (throwaway; raw output in `results/`, git-ignored)

## Question
The maintainer decided on #9 (2026-11-26):
- **Decision 1.** A column compared with `None` is rejected: `col == None` and `col != None` are
  out, and explicit `is_null()` / `is_not_null()` are added.
- **Decision 2.** A nullable column ordered against `None` (`Order.guest_id >= None`) is rejected.
- **Decision 3.** Ordering on an enum column is rejected in Phase 1a, `IntEnum` and `StrEnum`
  included.
- **Decision 4.** A comparison on an embedded value column is rejected; comparisons go through
  `path(...)` only.

What types cannot reject is rejected at run time.

Spike 0006 recorded today's shapes:
- O5: on a nullable column, `== None`, `!= None` and `>= None` are `Pred[Order]` in both checkers.
  On a non-null column, `== None` is `bool` with no diagnostic.
- O10: enum ordering and embedded comparisons are `Pred[Order]` in both checkers.

This spike measures, under **both** pyright (strict) and mypy (`--strict`), with stub-only code
unless stated otherwise:

1. **Null tests on nullable columns only.** Does a self type,
   `def is_null[U](self: Column[_O_co, U | None], /) -> Pred[_O_co]` (and `is_not_null`), get the
   same verdict in both checkers: accepted on every nullable column, rejected on every non-null
   one (scalar, enum, embedded value, a path, a `parent_fk` key)?
2. **`== None` / `!= None` as a type error.** Does a shape of `Column`'s operators make
   `col == None` an error at the comparison in both checkers, or at least everywhere a predicate is
   required? Spike 0006 O8 predicts no for the comparison itself: when no `__eq__` overload
   matches, both checkers fall back to the reflected `object.__eq__` and type it `bool`.
3. **Ordering against `None` as a type error.** The same for `col >= None` (and `<`, `>`, `<=`).
   Ordering has no `object` fallback.
4. **Enum ordering and embedded comparisons** (added after the architect review: "argued, not
   probed"). Can a bounded self type (`E: Enum`; `V: DataclassInstance`, which `@value` classes
   satisfy) send them to a type that is not a predicate, with the same verdict in both checkers?

Each candidate shape must also keep the decided #51 comparisons (spike 0006) and spike 0007's
pinned files unchanged. A shape that makes the checkers disagree where they agreed before is
refuted. Where no shape holds, the decision is recorded as a runtime rejection, as the maintainer
ruled.

Not probed: removing `.to()` from a `parent_fk` column by type (decision 6). It needs another
annotation and changes the syntax, so it is out of scope by the maintainer's instruction.

## Setup
- Python 3.14.7 (`uv run python -V`), pyright 1.1.414 (`uv run pyright --version`), mypy 2.4.1
  compiled (`uv run mypy --version`). `dev` dependency group only; no database.
- Configuration from `pyproject.toml`:
  - pyright: `strict = [..., "spikes"]`, `pythonVersion = "3.14"`.
  - mypy: `strict = true`, and every command adds `--strict`.
- Repository at `8ae12bc` (`origin/develop`), branch `docs/issue-9-schema-decisions`.

## Method
Code under `spikes/0008-null-comparison-shapes/` (call it `$D`):

| File | What it is |
|---|---|
| `base/lib.pyi`, `base/domain.py` | Unchanged copies of spike 0007's round-6 stub, which carries spike 0006's decided comparison overloads, and spike 0007's domain. |
| `make_variants.py` | Builds the variant stubs from `base/lib.pyi` into `results/<variant>/lib.pyi`. Every added or changed line carries `# [0008]`. |
| `probe.py` | Every line of the question, labelled N1a-N11h, as `reveal_type(...)`, run directly under each variant. It declares one extra entity, `Ticket`, with an `IntEnum`, a nullable `StrEnum` and a plain-enum column. |
| `pass_null.py`, `fail_null.py` | The recommended shape (V-D6) pinned with `tools.typetests`. |
| `impl_check.py` | V-A + V-D6 written as an inline-typed `.py` class with overload implementations. The library is not a stub. |
| `summarize.py` | Turns the raw output into one table per variant (`results/summary.md`). |
| `run.sh` | Runs everything below, from the repository root. |

The domain's columns:
- Nullable: `Order.paid_with: Col[PaymentMethod | None]`, `paid_at: Col[datetime | None]`,
  `user_id: Col[Id[User] | None]`, `Payment.provider_ref: Col[str | None]`,
  `User.default_address_id`.
- Non-null: scalars, enums, embedded `Money`, and `Item.order_id` declared with `parent_fk`.

The variants:
- **V-A**: adds `is_null()` / `is_not_null()` to `Column` with the self type of question 1.
- **V-B**: V-A, plus a first overload on each of the six operators,
  `@deprecated("compare with None through is_null() / is_not_null()") def __eq__(self, other: None, /) -> Pred[_O_co]`.
- **V-C**: a separate class-access type for nullable fields.
  - `Col.__get__` gets a first overload,
    `def __get__[O, U](self: Col[U | None], instance: None, owner: type[O], /) -> NullableColumn[O, U]`.
  - `class NullableColumn(Column[_O_co, _T | None], Generic[_O_co, _T])` overrides the six
    operators with two column overloads and a value overload that takes `_T`, not `None`.
  - Only `NullableColumn` has `is_null()` / `is_not_null()`.
- **V-D**: V-A, plus a first overload on each of the six operators,
  `def __eq__(self, other: None, /) -> NullComparison`. `NullComparison` is neither an `Expr` nor a
  `Pred`.
- **V-D'**: V-D, but the four ordering `None` overloads take a self type that matches nullable
  columns only, `self: Column[_O_co, U | None]`. The architect review found that plain V-D turns
  the non-null `>= None` from an operator error into `NullComparison`.
- **V-D6**: V-A, plus the `None` overload on `__eq__` and `__ne__` only (the reproduction's E6).
- **V-E**: V-D', plus first overloads on all six operators:
  `self: Column[_O_co, V]` and `self: Column[_O_co, V | None]` with `V: DataclassInstance`
  (from `_typeshed`), taking `other: object` and returning `ValueComparison`. On the four ordering
  operators it adds the same pair with `E: Enum`, returning `EnumOrdering`.
- **V-E'**: V-E without the `V | None` / `E | None` self forms.
- **V-F**: the reproduction's E9 (round 2). V-D6, plus first overloads keyed on the *other*
  operand's type instead of a bounded self type:
  - `def __eq__(self, other: DataclassInstance, /) -> ValueComparison` on all six operators;
  - `def __lt__(self, other: Enum, /) -> EnumOrdering` on the four ordering ones;
  - each with `# type: ignore[overload-overlap]` for mypy (an enum member or a value is also a
    `_T`), 10 in all.

```sh
spikes/0008-null-comparison-shapes/run.sh
# 1. builds results/<V>/ and checks each stub with its domain:
#      (cd results/V && uv run pyright lib.pyi domain.py)
#      (cd results/V && uv run mypy --strict --show-error-codes --no-incremental lib.pyi domain.py)
# 2. the probe in each variant:
#      (cd results/V && uv run pyright --outputjson probe.py)
#      (cd results/V && uv run mypy --strict --show-error-codes --no-incremental probe.py)
# 3. V-B again, with mypy --enable-error-code deprecated
# 4. regression:
#    - spike 0007's round-6 build through tools.typetests with each stub (results/regress-<V>.txt):
#      pass_shapes, fail_shapes, probe_runtime_only, pass_r6, fail_r6 and the ten use cases,
#      18 files in all
#    - spike 0006's #51 operand tables (domain, pass_operands, fail_operands) with each stub,
#      compared with the base stub's output (results/regress0006-*.txt)
# 5. pass_null.py / fail_null.py with V-D6 through tools.typetests (results/pinned-vd6.txt)
# 5b. impl_check.py under pyright and mypy --strict (results/impl_check-*.txt)
# 6. results/summary.md
```

## Observations

### Stubs
- V-A, V-B, V-C, V-D, V-D' and V-D6 are clean under both checkers.
- V-C needs `# type: ignore[override]` on its six operators: they narrow `Column`'s parameters.
  Without the ignores, mypy reports `override` on all six (corrected by the reproduction).
- V-E is not clean:
  - pyright: 8 × `reportOverlappingOverload`.
  - mypy: 96 errors, 84 × `overload-overlap` and 12 × `misc` ("unsafely overlapping" reflected
    operators).
- V-E' is clean in pyright and has 52 mypy errors, of the same two kinds.
- V-F is clean under both checkers with its 10 `# type: ignore[overload-overlap]` lines.

### Null tests (questions 1)
These verdicts are the same in V-A, V-B, V-D, V-D', V-D6 and V-E.

| Line | pyright | mypy |
|---|---|---|
| N1a-N1e: `is_null()` / `is_not_null()` on a nullable column (enum, `datetime`, `Id`, `str`, a nullable `fk`) | `Pred[Order]` (`Pred[Payment]`, `Pred[User]`) | same |
| N1f: `Order.where(Order.paid_with.is_null())` | `RowSet[Order]` | same |
| N2a-N2g: `is_null()` / `is_not_null()` on a non-null column (`str`, enum, embedded `Money`, `path(Money.amount)`, `int`, a `parent_fk` key) | error `reportAttributeAccessIssue` + `reportUnknownMemberType`: `Could not bind method "is_null" because "Column[Order, str]" is not assignable to parameter "self" ... Type parameter "_T@Column" is invariant, but "str" is not the same as "U@is_null \| None"`. The type is `Unknown`. | error `misc`: `Invalid self argument "Column[Order, str]" to attribute function "is_null" with type "Callable[[Column[_O_co, U \| None]], Pred[_O_co]]"`. The result is still `Pred[Order]`. |

In V-C, mypy reports the non-null lines as `attr-defined` and types them `Any`; pyright reports
the same codes as above.

### Comparisons with `None` (questions 2 and 3)

| Line | base / V-A | V-B (pyright; mypy) | V-C | V-D | V-D' | V-D6 |
|---|---|---|---|---|---|---|
| N3a, N3b: nullable `== None`, `!= None` | `Pred[Order]`, - | `Pred[Order]`, `reportDeprecated`; mypy - (`deprecated` only with `--enable-error-code deprecated`) | `bool`, - | `NullComparison`, - | `NullComparison`, - | `NullComparison`, - |
| N3c, N3d: non-null `== None`, `!= None` | `bool`, - | as N3a | `bool`, - | `NullComparison`, - | `NullComparison`, - | `NullComparison`, - |
| N3e: `None == Order.paid_with` | `bool`; pyright `reportUnnecessaryComparison`, mypy - | same | same | same | same | same |
| N4a, N4b: nullable `>= None`, `< None` | `Pred[Order]`, - | as N3a | `reportOperatorIssue` / `operator` | `NullComparison`, - | `NullComparison`, - | `Pred[Order]`, - |
| N4c: non-null `>= None` | `reportOperatorIssue` / `operator` | as N3a | same as base | `NullComparison`, - | same as base | same as base |
| N5a: `Order.where(Order.paid_with == None)` | accepted | as N3a | `reportArgumentType` / `arg-type` | rejected, same codes | rejected, same codes | rejected, same codes |
| N5b: `Order.where(Order.number == None)` | `reportArgumentType` / `arg-type` | as N3a | same | same | same | same |
| N5c: `Check(lambda: Order.paid_at == None)` | accepted | as N3a | `reportArgumentType` / `arg-type` + `return-value` | same as V-C | same as V-C | same as V-C |

"-" means no diagnostic. pyright reports `reportDeprecated` with severity `error` under the
project's strict setting. mypy 2.4.1 `--strict` enables neither the `deprecated` error code nor
`--strict-equality-for-none` (the reproduction checked `mypy --help`).

**Optional-typed operands (N10, added after the reproduction).** `opt_dt()` returns
`datetime | None` and `opt_str()` returns `str | None`.

| Line | base / V-A | V-D / V-D' | V-D6 |
|---|---|---|---|
| N10a, N10b: `Order.paid_at >= opt_dt()`, then inside `Order.where` | `Pred[Order]`, accepted in both | pyright `Pred[Order] \| NullComparison` and `reportArgumentType` in `where`; mypy `Pred[Order]`, accepted - **the checkers disagree** | `Pred[Order]`, accepted in both |
| N10c, N10d: `Order.paid_at == opt_dt()`, then inside `where` | `Pred[Order]`, accepted in both | same | same |
| N10e, N10f: `Order.number == opt_str()`, then inside `where` | pyright `Pred[Order]`, accepted; mypy `bool`, `arg-type` in `where` - the checkers disagree (comes from #51's overloads) | mypy type `Pred[Order] \| NullComparison`, same verdicts | same as V-D |
| N10g: `Order.paid_with.in_([None])` | `Pred[Order]` in both | same | same |

### Enum ordering and embedded comparisons (question 4)

| Line | base / V-A / V-D6 | V-E (pyright; mypy) | V-E' (pyright; mypy) |
|---|---|---|---|
| N8a, N8c, N8e: non-null plain `Enum`, `IntEnum`, enum column against enum column | `Pred[...]` in both | `EnumOrdering`; `EnumOrdering` | same as V-E |
| N8b, N8d: nullable plain `Enum`, nullable `StrEnum` | `Pred[...]` in both | `EnumOrdering`; `ValueComparison` | `Pred[...]`; `EnumOrdering` - **the checkers disagree** |
| N8f, N8h: enum `==`, `in_` | `Pred[Ticket]` | unchanged | unchanged |
| N8g: `Order.where(Order.status >= OrderStatus.PENDING)` | accepted | `reportArgumentType` / `arg-type` | same |
| N9a-N9c: `Order.total >= Money(...)`, `== Money(...)`, `Wallet.balance < Order.total` | `Pred[...]` in both | `ValueComparison` in both | same |
| N9d: `Order.where(Order.total == Money(...))` | accepted | `reportArgumentType` / `arg-type` | same |
| N9e-N9g: a path `>= Decimal(0)`, `Order.total.to(...)`, `Order.number >= "A"` | unchanged | unchanged | unchanged |
| N6a, N6b, N6c, N6e: #51's nullable comparisons (`Order.paid_with == PaymentMethod.CARD`, `Order.paid_at >= datetime(...)`, nullable against non-null column, nullable against nullable) | `Pred[...]` in both | pyright `Pred[...]`; **mypy `ValueComparison`** | `Pred[...]` in both |

In V-E, mypy resolves the `V | None` self form for any nullable column, whatever the
`DataclassInstance` bound says. In V-E', mypy resolves the bounded non-`None` form `Column[_O_co, E]`
for a nullable enum column; pyright does not.

**V-F, keyed on the operand (N8, N9, N11; found by the reproduction, round 2, rerun here).** Both
checkers agree on every line:

| Line | V-F (pyright = mypy) |
|---|---|
| N8a-N8d: enum column against an enum member (plain, nullable, `IntEnum`, nullable `StrEnum`) | `EnumOrdering` |
| N11d, N11e: reflected, `PaymentMethod.CARD > Order.paid_with`, `Prio.LOW > Ticket.prio` | `EnumOrdering` |
| N8g, N11g: inside `Order.where` | `reportArgumentType` / `arg-type` |
| N8e: enum column against enum column | `Pred[Ticket]` - not caught by type |
| N11a, N11b: an `int` / `str` column against an `IntEnum` / `StrEnum` member | `EnumOrdering` - rejected too (#51 accepted them: an `IntEnum` member is an `int`) |
| N9a, N9b: `Order.total >= Money(...)`, `== Money(...)` | `ValueComparison`; N9d inside `where`: `reportArgumentType` / `arg-type` |
| N9c: `Wallet.balance < Order.total` (column against column) | `Pred[Wallet \| Order]` - not caught by type |
| N11h: `Money(...) == Order.total` (value on the left) | `bool`; pyright `reportUnnecessaryComparison` (the value's own `__eq__`) |
| N8f, N8h, N9e-N9g, N1-N6, N10 | as V-D6 |

The difference from V-E: there the type sits in a bounded self type, whose bound mypy does not
enforce when it matches the overload; here it sits on the ordinary `other` parameter, where both
checkers agree. The reproduction also tried column-against-column overloads (`other: Column[O2,
E]` with `E: Enum`, its E7): the stub then has 56 mypy and 4 pyright overlap errors; not
pursued.

### Unchanged in every variant except V-E
- N6a, N6b: `Order.paid_with == PaymentMethod.CARD` and `Order.paid_at >= datetime(...)` are
  `Pred[Order]`.
- N6c: `Order.user_id == Wallet.user_id` is `Pred[Order | Wallet]`.
- N6d: `Wallet.user_id == Order.user_id` is `Pred[Wallet | Order]`. In V-C mypy gives
  `Pred[Order | Wallet]`: with a subclass on the right, Python tries the subclass's reflected
  operator first, and mypy models that.
- N6f: `Order.paid_with.in_([...])` is `Pred[Order]`.
- N7b: `Order.paid_with.to(None)` is `Op[Order]`.
- N7a: class access `Order.paid_with` is `Column[Order, PaymentMethod | None]`, except in V-C,
  where it is `NullableColumn[Order, PaymentMethod]`.

### Regression
- **Spike 0007's round-6 build:** `typetests: 0 problem(s) in 18 file(s)` with the base stub, V-A,
  V-C, V-D, V-D', V-D6 and V-F. V-E gives 39 problems, V-E' 22.
- **Spike 0006's operand tables:** the base stub already reports 4 problems there. 0006's domain
  declares `one_to_many(owned=True)`, and its pass file expects `SetChange` from `Order.where`;
  spike 0007 changed both. V-A, V-C, V-D, V-D', V-D6 and V-F give output identical to the base.
  V-E (41 problems) and V-E' (26) do not.
- **Pinned files:** `typetests: 0 problem(s) in 4 file(s)` for V-D6's `lib.pyi`, `domain.py`,
  `pass_null.py` and `fail_null.py`, and the same with V-F's stub.

### The `.py` form (`impl_check.py`)
V-A + V-D6 as an inline-typed `Column` class type-checks in both checkers. As a sample, it
implements `__eq__` and `__ge__` only. It needs three library-side suppressions (the reproduction
found the third):
- mypy: `# type: ignore[override]` on the first `__eq__` overload. This is spike 0001's L2:
  `__eq__` does not return `bool`.
- pyright: `# pyright: ignore[reportIncompatibleMethodOverride]` on the `__eq__` implementation.
  Without it, pyright reports `Method "__eq__" overrides class "object" in an incompatible manner`.
- both: `__hash__ = None  # type: ignore[assignment]`. A class that defines `__eq__` is unhashable
  at run time anyway; declaring it stops the checkers from treating a column as hashable.

The implementation takes `other: object`, raises `UsageError` on `None` and returns a `Pred`. At
the use sites:
- `nullable.is_null()` is `Pred[Order]`.
- `== None` is `NullComparison` on both columns.
- `nullable >= None` is `Pred[Order]`.
- `nullable == plain` and `plain == nullable` are `Pred[Order]`.
- `plain >= None` is an operator error in both checkers (pyright `reportOperatorIssue`, mypy
  `operator`).

### Other observations (from the reproduction, round 1)
- **Optional variables are caught only at run time.** The type-level rejection of `== None` holds
  only for an operand typed `None`. A `None` that arrives through an optional variable is caught
  only at run time (N10).
- **`Col[object]`:** pyright rejects `is_null()` on a `Col[object]` column and mypy accepts it.
  `Col[Any]` and an alias that contains `None` (`Col[Json]`) are accepted by both. For `Col[Json]`
  this mixes up JSON null and SQL NULL.
- **Nullable embedded values:** a path through a nullable embedded value
  (`Shop.alt.path(Addr.line1)` with `alt: Col[Addr | None]`) is typed non-null in both checkers, so
  `is_null()` is rejected on a column that is nullable in SQL.
- **`assert` and `if`:** `assert col == None` and `if col >= None:` give no diagnostic in either
  checker. In every variant, pyright narrows the column to `Never` after `assert Order.paid_with ==
  None` and stops reporting on the code after it.
- **Other `None` sites:** none of these makes `== None` an error at the comparison in both checkers:
  - a `None` overload returning `Never` (worse: `Never` is accepted wherever a predicate is
    required);
  - `NullComparison.__bool__ -> Never` (pyright only, on `assert` / `if`);
  - a keyword-only `Never` parameter (mypy rejects the stub);
  - a self-type split of the value overload (no change);
  - mypy `--strict-equality-for-none` (mypy skips the check for a class with its own `__eq__`).
- **Run time:** `None == col` calls `NoneType.__eq__`, which returns `NotImplemented`, and Python
  then calls `col.__eq__(None)`. A rejection in `Column`'s operators therefore also covers N3e.

## Verdict
1. **Null tests on nullable columns only: holds.** The self type `Column[_O_co, U | None]` is
   accepted on every nullable column and rejected on every non-null one, in both checkers:
   pyright `reportAttributeAccessIssue` + `reportUnknownMemberType`, mypy `misc`. It works because
   `Column`'s value parameter is invariant (ADR-0004 Decision 3). The exception is `Col[object]`,
   where the checkers split; a column of type `object` is not a designed column type.
2. **`== None` / `!= None` as an error at the comparison: does not hold.**
   - No shape agrees under both checkers' strict defaults. Without a matching overload both fall
     back to `bool`, and a `@deprecated` overload needs mypy's opt-in `deprecated` code.
   - **V-D6 holds as a type-level rejection where a predicate is required.** For an operand typed
     `None`, `==` and `!=` give `NullComparison` on every column, which `Order.where`, `Check`,
     `Load.when`, `Relation.where`, `select(...).where`, `Profile`, `Index` and
     `@invariant(fields=...)` reject in both checkers (reproduction).
   - It changes no verdict elsewhere: N6, N10a-d, spike 0007's 18 files and spike 0006's tables
     all stay as they were.
   - Decision 1 is therefore a runtime rejection at the operator (`UsageError`), with V-D6 as the
     type-level backstop.
3. **Ordering against `None` as an error at the comparison: does not hold without a cost.**
   - **V-C** makes it an operator error in both checkers. The costs:
     - a second class-access type for nullable columns (`NullableColumn[O, T]` instead of
       `Column[O, T | None]`, which changes 11.8's `assert_type` lines);
     - six overrides that narrow `Column`'s parameters;
     - a reflected-operator order that mypy shows differently;
     - with `datetime | None` operands, it rejects comparisons that both checkers accepted before
       (N10a, N10b).
   - **V-D and V-D'** make the checkers disagree on an optional-typed operand (N10a, N10b), where
     both agreed before, so they are refuted.
   - Decision 2 is therefore a **runtime rejection only**. A nullable `>= None` stays `Pred[Order]`
     to both checkers; a non-null one stays the operator error it is today.
4. **Enum ordering and embedded comparisons by type: partly holds.**
   - **By a bounded self type (V-E, V-E'): does not hold.**
     - V-E makes mypy reject every nullable comparison.
     - V-E' makes the checkers disagree on nullable enum columns.
     - Both stubs carry mypy `overload-overlap` errors (96 and 52).
     - Both break the spike 0006 and 0007 regressions.
   - **By the operand's type (V-F): holds for a value operand.** An enum member on either side of
     an ordering operator, and a value object on the right of any comparison, give a non-predicate
     in both checkers. Every place that requires a predicate rejects it, and V-F changes nothing
     else. Its costs:
     - 10 `# type: ignore[overload-overlap]` lines in the library;
     - `DataclassInstance` comes from `_typeshed` (imported under `TYPE_CHECKING` in a `.py`);
     - an `int` / `str` column ordered against an `IntEnum` / `StrEnum` member is rejected too;
     - a column against a column (enum against enum, `Wallet.balance < Order.total`) and a value
       on the left of `==` are not caught by type.
   - Decisions 3 and 4 are therefore runtime rejections in every case. Whether to add V-F as a
     type-level rejection of value operands is the maintainer's choice (#9).

**Recommended shape for #9 (V-D6, pinned by `pass_null.py` / `fail_null.py`; add V-F on top if
the maintainer wants the value operands of decisions 3 and 4 rejected by type):**
- `is_null()` / `is_not_null()` with the self type.
- One first overload on `__eq__` and on `__ne__`, taking `None` and returning a type that is not a
  predicate.
- No `None` overload on the ordering operators.
- At run time, `Column`'s six operators and `in_` raise `UsageError` when given `None`, naming
  `is_null()` / `is_not_null()`.

Consequence for the design:
- 8.2 "Comparison gaps" becomes #9's decisions.
- 11.8 gains the null-test lines.
- The `Col[object]`, nullable-embedded and optional-operand cases are listed as residual gaps.
- 4.2 / 4.3 are unchanged: no example compares with `None`.

**The maintainer's answers (2026-11-30, on #9).** The observations above are unchanged.
- V-D6 without V-F: decisions 3 and 4 are runtime rejections only.
- `NullComparison` is named `UseIsNull` in the library and is not exported from `platina`.
- A nullable embedded value is a `SealError` in Phase 1a, so the nullable-embedded case does not
  arise.
- The `Col[object]`, `{Order.amount}` and optional-operand gaps are accepted. Seal rejects a
  `Col[object]` field, because the type mapping has no column type for it.
- How a predicate on a `bool` column is written is decided after a probe when #9 builds the comparison operators.

*Superseded in two points (design 8.2, maintainer 2026-12-01):* `Column` is unhashable spelled
`__hash__: None = None`, because the `__hash__ = None  # type: ignore[assignment]` above leaves
pyright with `object`'s hash, so both checkers accepted `{Order.amount}` (measured on the real
`Column`); and a predicate on a `bool` column is written with `==` (`Order.active == True`, with
`# noqa: E712` under ruff). The real form of V-D6 is `src/platina/core/model/fields.py`.

## Reproduction

### Round 1 - V-A, V-B, V-C, V-D
- **Who:** type-reviewer (Claude agent; did not run the spike), 2026-11-26. Repository at `8ae12bc`,
  branch `docs/issue-9-schema-decisions`. Python 3.14.7, pyright 1.1.414, mypy 2.4.1 (compiled).
- **Ran:**
  - `spikes/0008-null-comparison-shapes/run.sh` as written.
  - Its own probes in `results/repro/`:
    - `probe2.py` (R1-R9) and `probe3.py` (Q1-Q11);
    - extra columns: nullable `int` / `Decimal` / embedded / path; non-null `float`, `bool`, pk,
      `int | str`, `Col[object]`, `Col[Any]`, `Col[Json]`;
    - `!=`, `<=`, `>`, `<` against `None`, and `None` on the left;
    - operands typed `T | None`, and `in_([None])`;
    - `Load.when`, `Relation.where`, `SelectFrom.where`, `invariant`, `Profile`, `Index`;
    - `assert` / `if` forms and `--disallow-any-expr`;
    - its own variants E1-E6.
  - Both checkers in each variant directory, exactly as the Method states.
  - `mypy --strict --strict-equality-for-none`, `mypy --help`.
  - `tools.typetests` on the pinned files and on the 18 round-6 files with its own E2 stub.
- **Result:** agree with every claim and verdict of the first version (V-A holds; no site error for
  `== None`; V-C as stated; V-D's `NullComparison` rejected wherever a predicate is required; the
  regressions). One correction: V-C needs the override ignore on all six operators, not four
  (applied above).
- **Discrepancies it reported, and what changed:**
  1. **MAJOR - V-D makes the checkers disagree on ordering against an optional-typed operand.**
     `Order.paid_at >= dt` with `dt: datetime | None`: pyright `Pred[Order] | NullComparison`,
     mypy `Pred[Order]`. Inside `Order.where`, pyright rejects and mypy accepts. With the `None`
     overload on `==` / `!=` only (its E6), both agree. -> Adopted as V-D6; N10 added to the probe;
     V-D' (the architect's variant) shows the same disagreement.
  2. **MAJOR - the type-level rejection holds only for an operand typed `None`.** `Order.number ==
     s` with `s: str | None` is accepted by pyright and rejected by mypy, already on the base stub
     (#51's overloads). -> Verdict 2 narrowed; listed as a residual gap.
  3. **MINOR - Col[object].** The self type gives different answers on `Col[object]`. -> Recorded.
  4. **MINOR - nullable embedded values.** A path through a nullable embedded value is typed
     non-null. -> Recorded; nullable embedded values are undecided.
  5. **MINOR - `in_([None])`.** It is accepted. -> Added to the runtime rejection.
  6. **MINOR - `assert` / `if`.** These forms get no diagnostic, and pyright narrows to `Never`.
     -> Recorded.
  7. **MINOR - V-C's override ignore.** It is needed on all six operators. -> Corrected.
- **Overall: agree**, with the recommendation changed as in item 1 before the box is ticked.

### Round 2 - V-D', V-E, V-E', V-D6, N8-N10 and the `.py` form
- **Who:** type-reviewer (the same agent, independent of the run), 2026-11-26. Same toolchain and
  commit as round 1.
- **Ran:**
  - `run.sh`, reading the stub, summary, regression, pinned and `impl_check` outputs in
    `results/`.
  - `impl_check.py` with one suppression removed at a time.
  - Its own operand-keyed shapes, built from `results/vd6/lib.pyi` by
    `results/repro/build_enum.py`:
    - E7: `other: Enum` plus `other: Column[O2, E]` / `Column[O2, E | None]`, on ordering;
    - E8 / E8b: `other: Enum` on ordering, without and with the overlap ignores;
    - E9: E8b plus `other: DataclassInstance` on all six operators.
  - The probe plus X1-X10: `int` and `str` columns against `IntEnum` / `StrEnum` members,
    reflected enums, an enum column against a nullable enum column, controls, `where`.
  - `tools.typetests` with E8b and E9 on the 18 round-6 files, the 0006 operand files and the
    pinned null files.
- **Result:**
  - **Claims 1-4: agree.**
    - V-D' and V-D disagree on N10a/b.
    - V-D6 agrees on N10a-d and keeps everything else.
    - N10e/f were already split on the base stub.
    - V-E does not hold. It also sends N8b and N8d to `ValueComparison` in mypy.
  - **Claim 6: agree, with one addition.** A third suppression is needed,
    `__hash__ = None  # type: ignore[assignment]` (applied above).
  - **Claim 5: disagree with its conclusion,** that decisions 3 and 4 stay runtime-only. E8b and
    E9 key the overload on the operand instead of a bounded self type, and they agree in both
    checkers for value operands.
    -> Rerun here as V-F, with the same results. Verdict 4 now reads "partly holds", and adopting
    V-F is left to the maintainer.
  - **Minor:** V-E and V-E' also change spike 0006's output, and `impl_check.py` implements only
    two operators (both now stated above).
- **Overall: agree** with claims 1-4 and 6, and with V-D6 as the recommendation for decisions 1
  and 2. Claim 5's conclusion is corrected as above.
