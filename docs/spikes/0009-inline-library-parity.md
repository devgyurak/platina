# Spike 0009: Stub verdicts on an inline-typed library

- Design section: 11.8 (type tests under pyright and mypy) - a check before the first `src/`
  typing of #9; no section 9 checkbox
- Issue: #9 (part B1, the field descriptors)
- Date: 2026-11-30
- Code: `spikes/0009-inline-library-parity/` (throwaway; raw output in `results/`, git-ignored)

## Question
Spikes 0001, 0006 and 0007 checked the public surface only against `.pyi` stubs, but the library
is inline-typed `.py`. Three assumptions follow; this spike tests them.
1. **Stub parity.** Do the pinned pass/fail files give the same verdicts when the stub is a `.py`
   module?
   - Confirmed if the same `tools.typetests` command ends with 0 problems in both forms and every
     error (file, line, checker, code) is identical.
   - Refuted by any difference.
2. **How `Column`'s variance is fixed** (ADR-0004 Decision 3 leaves this to the implementation).
   Does it hold in a real module with only the members the first build PR has? The two
   candidates:
   - old-style type variables with declared variance;
   - PEP 695 with inferred variance.
3. **`annotationlib` in `FORWARDREF` format.** What does it give for a field whose names are not
   all defined yet (decision 2 of #9, 2026-11-30)?

## Setup
- Python 3.14.7, pyright 1.1.414, mypy 2.4.1.
- pyright runs in strict mode under the project configuration; mypy runs with
  `--strict --show-error-codes --no-incremental`.

## Method
`bash spikes/0009-inline-library-parity/run.sh` from the repository root.

1. **Stub parity.** `make_py.py IN.pyi OUT.py` rewrites a stub into a module that a caller sees
   the same way. It changes three things and keeps every comment and suppression byte for byte:
   - A function body that is only `...` becomes `raise NotImplementedError`.
   - Each overload group gets an implementation after its last overload:
     `(self, *args: Any, **kwargs: Any) -> Any`, with the group's other decorators, such as
     `@staticmethod`.
   - A `= ...` default outside an overload becomes `_DEFAULT`, a module constant typed `Any`.

   For each pinned set the script copies the set twice, once with the stubs and once with
   converted modules. It runs the same `tools.typetests` command on both copies and diffs every
   error reported by `pyright --outputjson` and `mypy --strict` over the same files. The sets
   are the ones each write-up names:
   - **spike 0001, round 2:** `lib_final` and `lib_final_declared`, the two domains, and the
     final, declared-final and variance pass/fail files;
   - **spike 0006:** the decision tables, the observations and the regression files;
   - **spike 0007:** the main shape files, `probe_runtime_only.py` and the ten use cases;
   - **spike 0007 round 6:** built as spike 0007's `run.sh` builds it, plus `pass_r6.py` and
     `fail_r6.py`.
2. **Variance.** `variance/` holds three `Column[O, T]` modules:
   - `col_declared.py`: old-style `_O_co` covariant, `_T` invariant, `Generic[_O_co, _T]`,
     `# noqa: UP046`, members `owner` and `name`;
   - `col_pep695_b1.py`: PEP 695, the same members;
   - `col_pep695_final.py`: PEP 695 plus `to(value: T)`, `path(field: Column[T, U])` and
     `value_type -> T`.

   Each has a pass file (`Column[Sub, int]` to `Column[Base, int]`) and a fail file with four
   assignments that must be rejected: a wider value (`object`), a narrower value (`bool`), a
   nullable value (`int | None`), and a base owner where the subclass owner is expected.
   Command: `uv run python -m tools.typetests <module> <pass> <fail>`.
3. **Annotations.** `cd annotations && uv run python probe_forwardref.py`. The probe reads a
   class's annotations with `annotationlib.get_annotations(cls, format=Format.FORWARDREF)` before
   and after the names it uses are defined.

## Observations
1. **Stub parity: identical in every set.**

   | Set | typetests, `.pyi` | typetests, `.py` | errors `.pyi` / `.py` | only in one form |
   |---|---|---|---|---|
   | spike 0001 round 2 (10 files) | 0 problems | 0 problems | 92 / 92 | none |
   | spike 0006 (11 files) | 0 problems | 0 problems | 77 / 77 | none |
   | spike 0007 (16 files) | 0 problems | 0 problems | 94 / 94 | none |
   | spike 0007 round 6 (18 files) | 0 problems | 0 problems | 113 / 113 | none |

   - The converted modules are clean themselves under both checkers.
   - The one adjustment the converter needed: an overload implementation must repeat
     `@staticmethod`. Both checkers reported the inconsistency (pyright
     `reportInconsistentOverload`, mypy `misc`) until it did. (A first version of this write-up
     said an `async` method needs an `async` implementation; the `empty-body` errors came from two
     plain `async` methods with `...` bodies, which the body rule covers. The reproduction found
     `async` overloads clean with a plain implementation.)
   - What this does not cover: an implementation signature written for real. Spike 0008's
     `impl_check.py` found that the comparison operators need three suppressions in a real
     implementation, which is the comparisons part of #9.
2. **Variance.**

   | Module | typetests | value parameter |
   |---|---|---|
   | `col_declared.py` | 0 problems | invariant in both checkers, owner covariant |
   | `col_pep695_b1.py` | 4 problems: the `bool` and `int \| None` lines are accepted by both checkers | inferred covariant in both checkers |
   | `col_pep695_final.py` | 0 problems | invariant, from the members `to`, `path` and `value_type` |

   ruff accepts `col_declared.py` with the inline `# noqa: UP046`.
3. **Annotations (Python 3.14.7).**

   | Field | before the name exists | after |
   |---|---|---|
   | `user_id: Col[Id[User]]` | `Col[Id[ForwardRef('User', is_class=True, owner=Order)]]` | `Col[Id[User]]` |
   | `later: Col[Later \| None]` | `Col[ForwardRef('Later \| None', is_class=True, owner=Order)]` | `Col[Later \| None]` |
   | `nested_union: Col[Id[User] \| None]` | `Col[Id[ForwardRef('User')] \| None]` | `Col[Id[User] \| None]` |
   | `missing: Col[Nowhere]` (never defined) | `Col[ForwardRef('Nowhere')]` | unchanged |

   - `Format.VALUE` raises `NameError` while any name is missing.
   - A later `FORWARDREF` call resolves the names defined in the meantime: the annotate function
     runs again, and nothing is cached.

## Verdict
1. **Stub parity: holds for the pinned surface.** The `.pyi`-only verdicts of spikes 0001, 0006
   and 0007 carry over to an inline-typed module. Real implementation signatures are still
   checked as they are written: the comparison operators in #9's comparisons part, starting from
   spike 0008's three suppressions.
2. **Variance: declared old-style type variables.** PEP 695 inference depends on the members
   present, and with the first build PR's members it gets the value parameter wrong in both
   checkers. The declared form does not depend on members that later parts add. Consequence:
   `Column` uses `_O_co` / `_T` with an inline `# noqa: UP046` naming this spike, and a type test
   pins both directions (ADR-0004 Decision 3, design 11.8).
3. **Annotations: as decision 2 assumes.**
   - When a parameter's name is missing, `FORWARDREF` keeps the value type's own class and wraps
     only the missing name.
   - When the value type itself is missing, the whole argument of `Col` is one `ForwardRef`.
     That is the case decision 2 turns into an immediate `UsageError`.
   - Results are not cached, so a later resolution sees names defined in the meantime.

## Reproduction
- **Who / when:** type-reviewer (Claude agent), 2026-11-30, Python 3.14.7, pyright 1.1.414,
  mypy 2.4.1, working tree on af98a1c (branch `add/issue-9-field-descriptors`).
- **Independence:** from this write-up only. `make_py.py`, `run.sh`, the `variance/` and
  `annotations/` files and `results/` were neither run nor reused. The converter, the three
  variance modules and the annotation probe were rewritten in a scratch directory outside the
  repository.
- **What was run:**
  1. *Stub parity.* A new `ast`-based converter applies the three rules of Method 1. The four
     sets were rebuilt from the file lists in Method 1, round 6 as the spike 0007 directory with
     `round6/` laid over it. Each was copied once with stubs and once with converted modules.
     pyright ran with a scratch `pyrightconfig.json` (`strict: ["."]`) and mypy with `--strict`.
     Both outputs were judged with `tools.typetests.judge`, and every error was diffed as (file,
     line, checker, code).
  2. *Variance.* Three new modules, as in Method 2. A fourth had exactly the members of the real
     `src` `Column` (only `__platina_ref__`). Each module had the same pass and fail files.
  3. *Annotations.* A new probe with the five fields of the table, reading `FORWARDREF`, `VALUE`
     and `STRING` three times: before `User` is defined, after `User`, and after `Later`.
- **Observed:**
  1. **Stub parity.**
     - Typetests report 0 problems in both forms for every set.
     - Errors `.pyi` / `.py`: 92 / 92, 77 / 77, 94 / 94 and 113 / 113, none in only one form,
       and none inside a converted module.
     - Dropping the repeated `@staticmethod` gives pyright `reportInconsistentOverload` and mypy
       `misc`.
     - The `async` remark did not reproduce: `async` overloads with a plain implementation are
       clean in both checkers. The pinned stubs have no `async` overloads, so this does not touch
       the verdict.
  2. **Variance.**
     - The declared module: 0 problems.
     - PEP 695 with the first build PR's members: the `bool` and `int | None` lines are accepted
       by both checkers (4 problems).
     - PEP 695 with `to`, `path` and `value_type`: 0 problems.
     - PEP 695 with the real `src` members: the same 4 problems.
     - ruff accepts the `# noqa: UP046` line.
  3. **Annotations:** as in the table.
     - `VALUE` raises `NameError` naming the first missing name.
     - A later `FORWARDREF` call resolves names defined in the meantime.
     - `STRING` gives the source text.
- **Verdict:** agree with all three verdicts. One caveat for part 1: the generated
  implementations are `*args: Any`, which callers never see, so for overloaded functions parity
  is close to true by construction. The real evidence is that the converted modules are clean
  in strict mode under both checkers. Real implementation signatures are checked as they are
  written; #9's `Col.__get__`, `column` and `fk` implementations are clean in both checkers
  without suppressions.
