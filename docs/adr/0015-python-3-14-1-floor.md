# ADR-0015: The lowest supported Python is 3.14.1, and CI tests exactly that release

- Status: Proposed
- Date: 2026-12-24
- Related: design sections 4.2, 6, 8.6 ("Minimum Python"); issue #95; ADR-0003

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
`requires-python` is `>=3.14`. #95 asked for the floor because CI ran whatever patch release the
runner shipped (3.14.4), and one unit test failed there only: writing an undeclared attribute of a
`@dataclass(frozen=True, slots=True)` instance raises `TypeError` instead of
`FrozenInstanceError`.

The unit tests of `develop` (f430aaf) on every early patch release, macOS arm64, 2026-12-24:

| CPython | result |
|---|---|
| 3.14.0 | 15 failed, 4053 passed |
| 3.14.1, 3.14.2, 3.14.3, 3.14.4, 3.14.5 | 4068 passed |

The 3.14.0 failures are not about exception types. `annotationlib`'s `FORWARDREF` format, which
the declarations read annotations with, evaluates less there. An ordinary entity declares on
3.14.0, `id: Col[Id[Order]]` inside `class Order` included. What differs is a class with an
undefined name inside `Annotated`, such as `Col[Annotated[Later, 7]]`, or a missing attribute of a
bound module, such as `Rel[typing.Missing]` (an error on every release): on 3.14.0 that annotation
comes back as one unevaluated reference, and so do the class's other annotations that name
something undefined, its own key among them. From 3.14.1 on, everything but the name is kept.
On 3.14.0 therefore:
- a supported declaration is refused: `Order` with such a field is a `UsageError`, on 3.14.1 it is
  declared (3 of the 15 failures are this case for an entity, an event and a value; a fourth is a
  value with a later name in another form);
- errors about a name that is not defined yet blame the wrong thing: the refused `Order` is told
  that `Order.id` could not be evaluated because `Order` is not defined, which is not the cause
  (the other failures pin which field, name and hint such an error gives).

## Decision
1. `requires-python = ">=3.14.1"`.
2. The `py3.14` CI job and the release build's Python are pinned to **3.14.1**, so the floor is
   what is tested; the free-threaded job and local development keep the newest 3.14. The job's
   name does not change (the `main` ruleset requires it by name).
3. The exception type of a write to an undeclared attribute is not part of the contract: the write
   is rejected on every release.

## Consequences
- A 3.14.0 installation gets a resolver error naming the version, instead of a library that refuses
  one supported form of declaration and then names the wrong field.
- 3.14.0 users are excluded although most declarations work for them; they have to install a later
  patch release.
- `make check` (type checkers, type tests, unit tests with the GIL) no longer runs on the newest 3.14
  in CI: it runs on 3.14.1 and 3.15. The newest 3.14 is covered by local development, the
  free-threaded job (unit tests) and the integration job.
- Raising the floor later touches the same places as this change: `pyproject.toml`, the two
  workflows, README, workflow and design documents with their translations, and this table.
- The table is from macOS arm64; CI runs Linux x86_64. The first CI run on 3.14.1 is the check
  there, and should be green before this ADR is accepted.

## Alternatives considered
- **Keep 3.14.0 and document the limitation**: costs users nothing if they never put a later name
  inside `Annotated`, but the error they get when they do is misleading, and 15 tests would have to
  expect one thing on 3.14.0 and another after it. A supported release that behaves differently is
  worse than a floor one patch release higher.
- **Keep 3.14.0 and work around it**: read the annotation's source and evaluate the outer
  subscript ourselves. That is a second implementation of `annotationlib`, for one release.
- **Raise the floor to 3.14.5**, the first release on which the write to an undeclared attribute
  raises `FrozenInstanceError` (3.14.0-3.14.4: `TypeError`; measured on .0 to .7): excludes four
  releases on which everything works, for an exception type nobody should depend on.

## History
- 2026-12-24 - created (Proposed), from the measurement above.
- 2026-12-24 - Context, Consequences and Alternatives corrected after review: the first version said
  that no entity could declare its key on 3.14.0, which is false. The decision is unchanged.
