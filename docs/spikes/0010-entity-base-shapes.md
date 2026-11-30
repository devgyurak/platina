# Spike 0010: How `Entity` builds its classes without losing type checks

- Design section: 10.8 ("the slots class is made by the `Entity` metaclass or as a separate
  snapshot class"); no section 9 checkbox
- Issue: #9 (part B2, entities)
- Date: 2026-11-30
- Code: `spikes/0010-entity-base-shapes/` (throwaway)

## Question
Design 10.8 says an entity snapshot is a slots class, made either by the `Entity` metaclass or
as a separate snapshot class. ADR-0003 Decision 1 relies on the type checkers rejecting a missing
or wrong table keyword (`class Order(Entity, table=...)`). Two things are asked:
- Does a metaclass keep pyright's and mypy's checks of the table keywords, of the synthesised
  constructor and of the reserved names?
- Do methods that `Entity` defines and the checkers can see (`__init__`, `__setattr__`) change
  the synthesised surface?

The design's assumption holds if a metaclass costs no check in either checker, and fails if any
check is lost.

## Setup
Python 3.14.7, pyright 1.1.414 (strict, project configuration), mypy 2.4.1
(`--strict --show-error-codes --no-incremental`). The fields come from `platina` itself (#93:
`Col`, `column`, `pk`, `version_column`).

## Method
Five `Entity` variants. Each carries
`dataclass_transform(kw_only_default=True, frozen_default=True, field_specifiers=(column, pk, version_column))`:
- **A** `base_variant.py`: the decorator on the base class, and the keywords through
  `__init_subclass__(cls, *, table: str, aggregate_root: bool = False)`. No metaclass. This is
  the spike stubs' shape.
- **B** `meta_variant.py`: the decorator on a metaclass, and the keywords through its `__new__`
  (`table: str | None = None`; `Entity` itself has no table).
- **C** `hybrid_variant.py`: A, plus a run-time-only metaclass whose `__new__` takes
  `**kwargs: Any`.
- **D** `prepare_variant.py`: A, plus a metaclass that overrides only `__prepare__`.
- **E** `dunders_variant.py`: A, plus `__slots__ = ("__platina_state__",)` and an `__init__` and
  `__setattr__` on `Entity` that the checkers can see. It also has all five reserved methods
  (`ref`, `where`, `stub`, `set`, `delete`).

`probe_<v>.py` declares an `Order` and probes these lines:
- the class access, the instance access and `Order.__init__`;
- `{o}`;
- `Order()`, `Order(number=..., id=...)` and `Order(number=..., version=...)`;
- `o.number = ...`;
- a class without `table=`, and one with `table=1`;
- a field named `set`;
- `Order.ref(...)`.

E adds `o.extra = 1` and fields named `ref`, `where`, `stub` and `delete`.

Command, from `spikes/0010-entity-base-shapes/`: `uv run pyright probe_<v>.py` and
`uv run mypy --strict --show-error-codes --no-incremental probe_<v>.py`.

## Observations

| Line | A | B (metaclass `__new__`) | C (+ run-time metaclass) | D (+ `__prepare__` only) | E (visible dunders) |
|---|---|---|---|---|---|
| `Order.number` / `o.number` / `Order.__init__` | `Column[Order, str]` / `str` / `(*, number: str, note: str = "")`, both | same | same | same | same: the visible `__init__(**values)` does not replace the synthesised one |
| `Order()`, `id=`, `version=` | rejected, both (`reportCallIssue` / `call-arg`) | same | same | same | same |
| `o.number = ...` | rejected, both (pyright `reportAttributeAccessIssue`, mypy `misc` + `arg-type`) | same | same | same | same |
| no `table=` | rejected, both (pyright `reportCallIssue` + `reportGeneralTypeIssues`, mypy `call-arg`) | **accepted by both** | **accepted by both** | pyright rejects, **mypy accepts** | rejected, both |
| `table=1` | rejected, both (pyright `reportGeneralTypeIssues` + `reportArgumentType`, mypy `arg-type`) | pyright rejects, **mypy accepts** | **accepted by both** | pyright rejects, **mypy accepts** | rejected, both |
| a field named `set` | rejected, both (`reportIncompatibleMethodOverride` / `assignment`) | same | same | same | same, and also for `ref`, `where`, `stub`, `delete` |
| `o.extra = 1` | - | - | - | - | **accepted by both**: a `__setattr__` the checkers can see allows any assignment |
| `{o}` | accepted, both | same | same | same | same |
| `Order.ref(...)` | `Order`, both | same | same | same | same |

Notes:
- B's missing-`table=` cell comes from its optional `table: str | None = None`. If `__new__`
  requires `table: str` (and `Entity` itself passes `table=""`), pyright rejects a missing
  keyword and `table=1`, and mypy still accepts both: mypy does not check a metaclass `__new__`'s
  keyword arguments (found by the reproduction).
- D's `__prepare__` returns `dict[str, object]`. A return type of `Mapping[str, object]` makes
  mypy report `override` in the variant module itself; the probe lines are the same either way.

## Verdict
**The design's metaclass option does not hold.**
- Every metaclass variant loses the table-keyword checks in mypy: B, C and even D, which only
  overrides `__prepare__`. C loses them in pyright too.
- A base class with `__init_subclass__` and no metaclass (A) keeps every check in both checkers.
- `__setattr__` (and other runtime dunders) must not be visible to the checkers. Install them after
  the class body, as `@value` does (#93).
- A visible `__init__` does no harm, but is unnecessary for the same reason.

**Consequence:** design 10.8's "slots class made by the `Entity` metaclass or as a separate
snapshot class" needs an amendment, which is the maintainer's decision. The architect's proposal
(#9 B2 design check): no metaclass. `Entity` declares one slot that holds a frozen state object
from `core/snapshot`; subclasses keep an unused `__dict__` that `__setattr__` never writes.

## Reproduction
- **Who / when:** type-reviewer (Claude agent, did not run the spike), 2026-11-30.
- **Versions:** Python 3.14.7, pyright 1.1.414, mypy 2.4.1, working tree on 3a4b16e.
- **What was rebuilt:** all five variants and the shared probe template, from this write-up only, in
  a scratch directory outside the repository with a strict `pyrightconfig.json`. The probe also put
  an `o.extra = 1` control in A.
- **Observed:** every cell of the table agrees in both checkers, with the same codes. The
  reproduction added:
  - the `Order.ref` row and the `o.number` codes;
  - the required-`table` variant of B (note above);
  - D's `__prepare__` signature (note above);
  - **C2:** C with the metaclass hidden from the checkers (`if TYPE_CHECKING: _Meta = type`) gets
    every table check back with A's codes. That confirms the cause, a metaclass the checkers see,
    though the checkers then reason about another class than the one that runs.
  - **X, the extra check for the implementation:** `__setattr__` / `__delattr__` set on `Entity`
    after its body, with `setattr` in a loop. Both checkers still reject `o.extra = 1` (pyright
    `reportAttributeAccessIssue`, mypy `attr-defined`), and every other cell is A's. `del o.note`
    is rejected by pyright and accepted by mypy, the residual gap already recorded in design 8.2.
- **Verdict:** agree.
