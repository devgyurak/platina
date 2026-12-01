# Spike 0012: Column type mapping - what PostgreSQL and psycopg do with each Python type

- Design section: 8.2 (the type mapping and the run-time value check; "Items 8.2 leaves to #9")
- Issue: #9 (parts D and E1); facts handed to #103 (driver adapters) and #25 (migrations)
- Date: 2026-12-01
- Code: `spikes/0012-column-type-mapping/` (throwaway; the probes print to stdout - redirect to
  `results/<probe>.txt`, git-ignored, to keep a run)

## Question
Platina maps each declared `Col[T]` to a column type and checks values at the operators (design
8.2). Which mapping keeps a value's meaning between Python and PostgreSQL, and where does a
value change silently or fail only when it is read back? In particular: a `bool` against a
number column, a `datetime` against `date` / `timestamp` / `timestamptz`, enums stored as text
or as a native type, `Literal` and `list[str]`, number and string widths, and how a driver can
register adapters without touching psycopg's global map. A mapping row "holds" when a value of
its Python type round-trips unchanged and a mismatched value fails with an error, not silently.

## Setup
- PostgreSQL 18.6 (`postgres:18` image), fast profile (`make db-up`, port 26432), server
  `TimeZone` `Etc/UTC`; CPython 3.14.7; psycopg 3.3.9 with the binary implementation, libpq
  18.0.6; psycopg_pool 3.3.3. Default adapters unless a probe says otherwise.
- Each probe creates its own `probe_*` database and drops it. Single session, deterministic: no
  rates or timings are claimed.

## Method
```sh
make db-up
uv run python spikes/0012-column-type-mapping/bind/probe_bind.py           # D: values bound against other column types
uv run python spikes/0012-column-type-mapping/bind/probe_bind_float_tz.py   # D: float vs numeric, TimeZone, prepare
uv run python spikes/0012-column-type-mapping/mapping/p1_scalars.py         # E1: round trips per type and width
uv run python spikes/0012-column-type-mapping/mapping/p2_datetime.py        # naive / aware vs timestamp / timestamptz
uv run python spikes/0012-column-type-mapping/mapping/p2b_literal.py        # timestamp literals, ClientCursor
uv run python spikes/0012-column-type-mapping/mapping/p3_enum.py            # enums as text + CHECK and native
uv run python spikes/0012-column-type-mapping/mapping/p4_literal_list.py    # Literal as text + CHECK, text[], jsonb
uv run python spikes/0012-column-type-mapping/mapping/p5_adapters.py        # per-pool AdaptersMap, DDL elsewhere
```
"Sent" is the dumper `Transformer.get_dumper(v, PyFormat.AUTO)` picks, which is what a
server-side cursor sends; every case was also run with `ClientCursor`.

## Observations
**Values bound against another column type** (part D)
- A `bool` against `integer`, `bigint`, `numeric` or `double precision`: psycopg sends `boolean`
  (oid 16); `=`, `+` and `ANY` fail with 42883, `SET` with 42804.
- An `IntEnum` member is sent as its `int` value, a `StrEnum` member as its `str` value; both
  work against `integer` / `text`. A plain `Enum` member is sent as its **name** (psycopg's
  default `EnumDumper`): into `text` it is stored silently as the name.
- A `datetime` against a `date` column is compared as a timestamp: a non-midnight value never
  matches; `SET d = datetime` drops the time silently; an aware value lands on the date of the
  session `TimeZone`.
- An `int` above 2^53 against `double precision` is rounded silently; a `float` against
  `numeric` is compared as `float8` on the server side (exact on the client side).

**Round trips** (part E1)
| Python type -> column | Result |
|---|---|
| `int` -> `integer` | 2^31 fails with 22003; `bigint` holds up to 2^63 - 1, then 22003 |
| identity key | `GENERATED ALWAYS`: an explicit value is 428C9; `BY DEFAULT` accepts one without advancing the sequence |
| `float` -> `double precision` | exact, including NaN, inf, -0.0; `real` stores 16777217 as 16777216 silently and loads differently through text and binary cursors |
| `Decimal` -> `numeric` | exact, scale kept; `numeric(p, s)` rounds the scale silently (22003 only past the precision); `sNaN` becomes `NaN` silently |
| `str` -> `text` / `varchar(n)` | over length is 22001, except trailing spaces, which `varchar(n)` drops silently; an explicit `::varchar(n)` truncates |
| `date` -> `date` | round trip for years 1-9999; `infinity` or year 10000 is stored but fails on load (psycopg `DataError`) |
| `uuid.UUID` -> `uuid` | sent as `uuid` (2950), loaded as `uuid.UUID` |

**datetime** - a naive value into `timestamptz` is read in the session `TimeZone` (the same
value is a different instant under UTC and Asia/Seoul); an aware value into `timestamp` is
converted to the session zone; comparisons across the two give different match counts per
session, without an error. A loaded `timestamptz` is aware, in the session zone. Plain
`timestamp` / `timestamptz` keep microseconds; `timestamp(p)` rounds, across a year boundary.

**Enums** - `text` + `CHECK` on the members' values rejects a plain `Enum` (it sends the name,
23514); a native enum rejects it with 22P02 unless the labels are names. An unregistered native
enum loads as `str` through a text cursor and as `bytes` through a binary one. `register_enum`
maps by member *name* by default; with `mapping={m: m.value}` members dump and load correctly.
A native enum orders by declaration, text by collation.

**Literal and lists** - `text` + `CHECK (k IN (...))` rejects other values with 23514 (NULL
passes the CHECK). `text[]` round-trips a `list`; a tuple fails with 22P02. `jsonb` needs the
`Jsonb()` wrapper (a bare `list` is 22P02) and normalises its content.

**Adapters** - `AdaptersMap(psycopg.adapters)` passed as a connection `context` (or a pool's
`kwargs`) gives each connection its own copy; the global map is untouched. A copy does not see
later registrations on its template. A native enum created after connect must be registered by
oid (by name raises `KeyError`); a dropped and re-created type leaves registered loaders falling
back to `str` / `bytes` silently and dumpers failing with XX000. A prepared statement fails with
0A000 after `ALTER COLUMN TYPE` from another session until a rollback clears psycopg's cache.

## Verdict
Partly: no single Python type maps safely without a rule. The mapping Platina takes (design 8.2,
maintainer 2026-12-01): `int` -> `bigint`; `float` -> `double precision`; `Decimal` -> `numeric`
without precision; `bool` -> `boolean`; `str` -> `text` (`varchar(n)` with `length=`); `date` ->
`date`; `datetime` -> `timestamptz` only, and the value check rejects a naive value; `UUID` /
`Id[E]` -> `uuid`; an `Enum` whose member values are all `str` -> text (or native) storing the
values; `Literal`, generics and other types have no column type in Phase 1a. A `bool` on a
number column and a `datetime` on a `date` column are rejected at the call (part D).

For #103 (driver adapters): register a value dumper for enums (the default sends the name), register
native enums by oid on a per-pool `AdaptersMap`, and expect `bytes` from an unregistered enum in
binary results and 0A000 after migrations from elsewhere. For #25 (migrations): identity keys as
`GENERATED ALWAYS`, no `numeric(p, s)` or `real` by default, and `varchar(n)` drops trailing
spaces past `n`.

## Reproduction
The maintainer (2026-12-01) did not rerun these probe files; they checked the same facts with
scripts of their own, against PostgreSQL 18.6 and psycopg 3.3.9, and got the same results:
- a `bool` against `integer`, `bigint`, `numeric` and `double precision`: 42883 in `=`, `+` and
  `ANY`, 42804 in `SET`;
- a `datetime` against a `date` column: only midnight matches, `SET` drops the time, an aware
  value's date depends on the session `TimeZone`;
- an `IntEnum` against `integer`, a `StrEnum` against `text`, 2^53 + 1 against `double
  precision`;
- naive into `timestamptz` and aware into `timestamp`: what each session (UTC, Asia/Seoul)
  stores, and the match counts of comparisons across the two types;
- a plain `Enum` is sent as its name, a `StrEnum` as its value, an `IntEnum` as `smallint`; an
  `IntEnum` against `text` is 42883;
- 2^31 into `integer` is 22003, `numeric(6,2)` rounds, `numeric` without a typmod is exact;
- `varchar(3)`: 22001, and trailing spaces dropped; `real` loses precision;
- identity: `BY DEFAULT` gives 23505 after an explicit value, `ALWAYS` refuses one with 428C9.

Not checked by a second party: the adapters and the pool's `AdaptersMap`, registering a native
enum and its oid, 0A000 for a prepared statement after DDL, `Literal` / lists / `jsonb`, and
`infinity` dates. #103 and #25 recheck these before relying on them.
