# ADR-0016: An `@invariant` runs when a step returns, on the rows it wrote

- Status: Proposed
- Date: 2026-12-24
- Related: design sections 4.2, 4.3, 4.6, 8.2 ("Marking Python-only invariants"), 10.12; issue #91;
  ADR-0003, ADR-0006, ADR-0010

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
Seal rejects a set change that writes a field an `@invariant` protects, because no Python runs for
the rows it changes. The design never says when the method runs for the rows Python does write.
What constrains the answer:
- A row is written by several operations: `order.set(...) + order.set(...)` in one step, several
  steps in a chain. After one operation alone the row can be half written.
- A new entity has no parent key, `identity` key or server default yet (#76), and its owned
  children are known at `insert`, not in the constructor.
- A unit test calls a use case or step directly, without an engine (design 4.12).
- `fields=` is the only statement of what an invariant depends on, and it names columns.

## Decision
1. **When a step returns** - `@step` or `@usecase`, run by the engine, by `c.run` or directly in a
   test - its invariants run on each row its changes insert or update, in the state after all of
   the step's writes. Nothing runs on construction, on `.set`, on a stub or on a loaded row.
2. **Which ones:** an inserted row is checked against all invariants of its class; an updated row
   against those whose `fields=` overlap a written column. Owned children written through their
   root are rows like any other; an added child has its parent's key. A deleted row is not checked.
3. **The method sees only what it names:** the columns in `fields=`, the row's own key and its
   parent's key. Reading another column, `version` or a relation is a `UsageError`: a write to it
   would not run the invariant again, so the rule would silently have a hole. **What the database
   fills is refused too**, because a new row does not have it when the step returns: a column with a
   `server_default` in `fields=` is a `SealError`, and reading an `identity` key is a `UsageError`,
   for an update as well as for an insert. A rule over such a column is a `Check(...)`.
4. **A failure:** `False` raises `InvariantViolation` (a `PlatinaError` with `invariant`, `entity`,
   `usecase` and the method's location). An exception the method raises itself propagates
   unwrapped, like any domain exception. Neither is retried. A result that is not a `bool` is a
   `UsageError`: a forgotten `return` is not a broken rule.
5. **A `@value` or `@event` has no invariants.** An entity's invariant can name the embedded value
   or a part of it, and a `Check` covers what SQL can express.

## Consequences
- A step behaves the same in its own test and inside a chain; there is no state in which a broken
  row waits for a later step to repair it.
- Two steps that are only valid together have to become one step, or one `+`.
- A row that already breaks a rule in the database can still be written in its other fields.
- A test whose step writes a protected field has to give the stub every field the invariant names;
  the error says which one is missing. A field with a declared default has that default in a stub.
- "`expires_at` is after `created_at`" with `created_at` from the database is a `Check(...)`, or
  `created_at` is an ordinary column that the use case sets from `Now`.
- A rule over several rows (a root and its items) is not an `@invariant`; it belongs in the use
  case that writes them. This may be revisited when owned collections can be named in `fields=`.
- Residual gaps: a protected field and an unprotected one inside one embedded value are read
  together (`fields=lambda: (Order.total.path(Money.amount),)` lets the method read the
  currency); a read behind a branch is only refused when the branch runs.
- In a chain a rule runs once per step that writes its fields and again when the outer step
  returns. The methods are pure and small, so this is accepted.

## Alternatives considered
- **On construction and on every `.set`:** rejects valid changes that are written in two
  operations, and would run where a new row has no keys.
- **Once per row at commit, by the engine:** a direct call in a unit test would accept what
  `app.run` rejects, and the error would come after the step that caused it.
- **Only when the outermost step returns:** a step could pass inside a use case and fail in its own
  test.
- **Every invariant on every written row:** closes the hole of an unnamed field without decision 3,
  but a row that broke a rule before could not be written at all, and every stub would need the
  fields of every invariant.
- **Skipping, on insert, the invariants that name a column the database fills:** the rule would
  silently not hold for new rows, which are most of the rows it is written for.

## History
- 2026-12-24 - created (Proposed), with the implementation of #91.
