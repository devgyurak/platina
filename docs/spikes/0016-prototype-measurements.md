# Spike 0016: What the prototype costs

- Design section: 9.5 (pipeline effect; overhead of snapshots, `.set` operations, move marks and
  read tracking; how often `Load.after` is needed; the verbosity of `.set(Column.to(...))`; seal
  time)
- Issue: #28
- Date: 2026-12-25
- Code: `spikes/0016-prototype-measurements/` (throwaway; raw output in `results/`, git-ignored)

## Question
Five assumptions of the design that needed a working prototype to test. What would refute each was
written before anything ran.

1. **Pipeline** (8.3, 10.5): the statements of a stage go to the server in one round trip, so the
   latency of a command is its number of stages, not its number of statements. Refuted if a command
   sent statement by statement is less than 1.5 times slower at 1 ms between client and server.
2. **Overhead** (2, 10.3): immutable snapshots, operations as data and move marks cost little next
   to the database. Refuted if the Python work of a command on snapshots (the use case itself, not
   the engine) is more than 10 % of the command's latency on a local database.
3. **`Load.after`** (4.7): most commands need one load stage, and those that need a dependent load
   need one more. Refuted if more than half of the ten use cases of spike 0002 need it, or if one
   needs a third stage.
4. **Verbosity** (4.4): `.set(Order.status.to(PAID))` is acceptable next to `order.status = PAID`.
   A measurement cannot decide that. It can say how much longer real use cases get, in tokens of
   the same function written with attribute assignment.
5. **Seal** (5, 10.9): checking everything at startup is affordable. Refuted if an app of 500 use
   cases takes more than 2 s to seal.

## Setup
- Host: Apple M5 Pro (15 cores), Docker VM; client and server on the same machine.
- PostgreSQL 18.6 (Debian 18.6-1.pgdg13+2, aarch64), the durable profile (`fsync`,
  `synchronous_commit` on, `shared_buffers` 256 MB).
- Python 3.14.7, psycopg 3.3.9 with psycopg-binary (its C implementation), psycopg-pool 3.3.3.
- **The machine was not quiet**: a load average of 12 to 14 on 15 cores, from other containers and
  sessions. Absolute times are therefore upper bounds of what this machine can do; ratios between
  runs that took turns, and everything counted, do not depend on it.

## Method
`PYTHONPATH=. uv run python spikes/0016-prototype-measurements/bench.py <part>`. The database parts use the
durable profile (`make db-up-durable`), a database of their own, and the sample apps `tests/market`
and `tests/venue`.

1. `trips`: `transfer` (one load stage) and the coupon `checkout` (two; the coupon
   takes nothing off, so that it can be repeated), through `App.run_sync` on
   an open connection, 200 runs each (40 at 75 ms). A TCP proxy adds half of a round-trip time of 0, 1, 10 and
   75 ms in each direction (0 is the proxy alone; 1 stands for another availability zone, 10 for a
   near region, 75 for another continent). Each is measured as Platina sends it, and with every
   statement in a round trip of its own. Three of them are Platina's own (the run ID, the
   transaction ID, the WAL position), so another library without a pipeline would need 7 trips for
   `transfer` and 8 for `checkout`. Reported: round trips, p50 and p95.
2. `overhead`: `timeit`, the best of 7 repeats, without garbage collection. (a) Single
   operations: reading a field of a snapshot, of a chain view and of a dataclass; one `.set`; a
   chain of two steps. (b) Whole use cases, called directly on snapshots made with `stub`: `transfer`,
   `merge`, `checkout`; next to each the same rules on mutable dataclasses, written for this
   comparison. Those are a floor and no mutable ORM: nothing in them tracks a change. (c) The CPU time and the wall time of the client for a `transfer` through
   `run_sync` without added latency. (d) `share.py`: the same use cases timed inside `run_sync`,
   1,000 runs, so that both numbers come from the same moments; median against median and tenth
   percentile against tenth percentile. It times the body of the function, and the whole call, which
   also has the scope of the move marks and the check of the invariants:
   `PYTHONPATH=. uv run python spikes/0016-prototype-measurements/share.py`.
3. `loads`: the load declarations of the ten use cases, counted from their files in spikes 0002 and
   0007; the number of stages of those that exist as code (3, 5, 6, 8 and 9) from the sealed plans.
   `folds.py` has the loads of 4 and 7 twice, with a `Load.after` and without.
4. `verbosity`: `transfer`, `merge`, `checkout` and its two steps against `mutable.py`, the same
   functions with attribute assignment and list operations. Tokens of `tokenize` without comments, docstrings and
   layout; lines after `ruff format`.
5. `seal`: generated apps of 50, 200, 500 and 1,000 use cases, one entity with a child, a
   repository and an invariant per five use cases; each use case has one or two loaded rows, every
   fifth a `Load.after`. Each app in a new process, 5 times. Reported: importing the modules, and
   `app.seal()` without the import.
   `PYTHONPATH=. uv run python spikes/0016-prototype-measurements/profile_client.py` splits the client's CPU
   time of a `transfer` by package with `cProfile`.

## Observations
### 1. Round trips
Milliseconds per command. "Measured" is the median of a `SELECT 1` through the same proxy
(`time.sleep` ends late, so it is more than what was asked for).

| Case | RTT asked / measured | As sent: trips, p50, p95 | One statement per trip: trips, p50, p95 | p50 ratio |
|---|---|---|---|---|
| `transfer` | 0 / 0.3-0.5 | 2, 1.9, 3.0 | 10, 7.5, 19.4 | 3.9 |
| | 1 / 1.9 | 2, 5.8, 6.7 | 10, 22.3, 29.9 | 3.8 |
| | 10 / 13 | 2, 27.5, 32.4 | 10, 128.8, 150.9 | 4.7 |
| | 75 / 84 | 2, 167, 180 | 10, 841, 880 | 5.0 |
| `checkout` | 0 / 0.4-0.5 | 3, 4.4, 6.1 | 11, 5.6, 8.6 | 1.3 |
| | 1 / 1.8 | 3, 7.2, 8.1 | 11, 21.4, 23.3 | 3.0 |
| | 10 / 12-14 | 3, 40.4, 46.4 | 11, 141.2, 164.5 | 3.5 |
| | 75 / 84 | 3, 254, 277 | 11, 919, 944 | 3.6 |

From 10 ms on, the time is the number of round trips times the measured round-trip time, to within
10 %. Without added latency the ratio of the table is unstable (an earlier run of the same script: 4.5
and 2.9), because the proxy itself takes longer than the network. Without the proxy, with the two forms
taking turns, the review measured 1.9 to 2.1.

Three of the 10 and 11 trips are statements that only Platina sends. Against the 7 and 8 trips of a
library without them, the 2 and 3 of Platina are 3.5 and 2.7 times fewer.

### 2. Overhead
Microseconds, the second of two runs; the first differed by up to 1.5 times on the chains.

| Operation | us |
|---|---|
| read a field: dataclass / snapshot / chain view | 0.01 / 0.30 / 0.34 |
| `account.set(Account.balance.to(v))` | 6.8 |
| the same as a `@step`, called directly | 12 |
| the same step in a `chain`; two of them | 24-35; 43-63 |

| Use case, called directly | On snapshots | On mutable dataclasses | `run_sync`, wall | Client CPU |
|---|---|---|---|---|
| `transfer` | 96 | 2.0 | 2,417 | 1,078 |
| `merge` | 73-103 | 3.1 | - | - |
| `checkout` | 101 | 0.9 | 3,392 | 1,511 |

The third column cannot be divided by the fifth: the one is the best of repeated calls in a loop,
the other a median under load. Timed inside the run, on a database on the same machine, the share of
the use case depends on how long the rest takes, so on how busy the machine is:

| Median of the command | Body of the function | Whole call |
|---|---|---|
| 3.2-5.1 ms (the review, load average above 24) | 4.0-5.8 % | 4.9-6.9 % |
| 2.7-2.9 ms (the review) | 6.2-6.3 % | 6.8-7.5 % |
| 1.3-1.7 ms | 6.7-7.4 % | 7.3-8.8 % |
| 1.0-2.4 ms (the review) | 6.0-7.8 % | 6.5-9.3 % |

Medians and tenth percentiles together. Building the snapshots and turning the changes into SQL are not in
it. On a quiet machine, which nobody measured, the share would probably be higher still. The review also ran it on
the fast profile, whose commits do not reach the disk: 0.9 to 1.1 ms, and 9.2 to 10.5 % for the call.

The mutable forms build their input in each call, and ours do not. Without that, the review found the
snapshots 86, 54 and 346 times slower for `transfer`, `merge` and `checkout`.

The client as a whole takes 0.6 to 1.5 ms of CPU for a command, depending on what else the machine
does: at best some 1,800 a second on one core. By package: Platina's own about 41 % together
(`core.model` 7 %, `core.planner` 7 %, `core.changes` 5 %, no other above 4 %), psycopg 33 %,
Python's own functions and library 26 %. No single function stands out. (`cProfile` slows Python
code more than C code, so psycopg's share is if anything too low.)

Read tracking, which design 9.5 names, does not exist in the prototype, so nothing was measured.

### 3. `Load.after`
| Use case | Dependent loads | Stages |
|---|---|---|
| 1 payment, 6 order merge, 8 transfer, 9 profile edit, 10 approval | none | 1 |
| 2 refund | the wallet and the coupon of the order | 2 |
| 3 coupon checkout | the customer, their redemptions | 2 |
| 4 stock reservation | the variants of the lines | 2 |
| 5 seat hold | the holds of others, the seats near | 2 |
| 7 expire orders | the coupon used | 2 |

Five of ten are written with one, and two of these need not. The functions of 4 and 7 return refs of a
foreign key of a loaded row. For 7, `Load.when` says the same (design 4.7); for 4, a path through the
many-to-one from the line to its variant, a relation that the domain of spike 0002 does not declare.
Both then seal to one stage (`folds.py`). So three of ten need a dependent load: 2, 3 and 5. Each of
them has two functions or more whose loaded arguments all come from stage 1, so they share a stage; none needs a third.

None of the thirteen functions in spikes 0002 and 0007 and in `tests/venue` takes only parameters that are not
loaded. So folding such a function into stage 1 (design 4.7) would save nothing here. The stages of 3, 5, 6, 8 and 9 are those of the sealed plans, the others follow from what
their functions take (only loaded parameters of stage 1).

### 4. Verbosity
Bodies only; ours / mutable.

| Function | Tokens | Lines | Characters |
|---|---|---|---|
| `transfer` | 185 / 168 | 15 / 17 | 564 / 536 |
| `merge` | 320 / 224 | 25 / 21 | 912 / 688 |
| `apply_coupon` | 149 / 101 | 15 / 13 | 515 / 398 |
| `pay` | 49 / 28 | 5 / 4 | 177 / 122 |
| `checkout` | 42 / 18 | 4 / 2 | 135 / 74 |
| all | 745 / 539 (1.38) | 64 / 57 (1.12) | 2,303 / 1,818 (1.27) |

The factor is largest where a function is only writes (`pay`, 1.75) or only composition
(`checkout`, 2.3), and small where it has rules (`transfer`, 1.1). Signatures and load declarations
are not counted; the mutable form would need queries in their place.

### 5. Seal
Milliseconds, five processes each.

| Use cases | Entities | Importing the modules | `seal()` |
|---|---|---|---|
| 50 | 20 | 7-12 | 7-12 |
| 200 | 80 | 25-27 | 22-23 |
| 500 | 200 | 60-82 | 53-62 |
| 1,000 | 400 | 126-137 | 132-145 |

Linear, and about as long as importing the same modules from warm `.pyc` files. The generated apps
have no events, projections or queries, and the SQL of a use case is compiled at its first run, not
at seal.

## Verdict
1. **Holds.** At 1 ms (1.9 measured) the statement-by-statement form is 3.0 to 3.8 times slower, at a distance 3.5
   to 5, and about 2 on the same machine. The latency of a command is its number of round trips. That
   compares Platina with itself. A library that sends 7 and 8 statements one by one makes 3.5 and 2.7
   times as many trips.
2. **Holds, by a small margin**: the call of the use case on snapshots is 5 to 9 % of a command on a local
   database, and the bar is 10 %. The faster the database, the higher the share. It is 50 to 350 times slower than
   the same rules on plain mutable objects. That is lost beside a round trip and
   a commit; a computation over many thousands of rows inside a use case would notice. The client's
   whole CPU time is the number to watch (#43); no hot spot asks for #45 now.
3. **Holds**: three of ten use cases need a dependent load (five are written with one), each one more
   round trip, and none a third stage.
4. **Measured, not decided**: 1.4 times the tokens over the bodies of the use cases, up to 2.3 in a function that only
   writes or composes. Whether that is acceptable stays the maintainer's judgement.
5. **Holds** with a wide margin: 500 use cases seal in about 60 ms.

No decision of the design changes.

## Reproduction
By a second agent (`pg-researcher`) on 2026-12-25, on the same machine at a load average of 10 to 17:
every part of `bench.py`, the profile, and scripts of its own. No verdict changed; four statements of
the first version of this document did, and are corrected above.

- **Round trips: agrees.** Ratios 3.8, 4.9, 4.9 (`transfer`) and 3.0, 3.6, 3.6 (`checkout`) at 1, 10
  and 75 ms. A proxy that decodes the protocol saw 2 and 3 flights as sent, 10 and 11 split. Without
  added latency 1.8 and 2.2.
- **Overhead: the bar holds, the number did not.** The first version divided the best time of a loop
  by a median under load and said 3 to 4 %; timed inside the run it is 5.8 to 6.9 % (`share.py`,
  which is now part of this spike).
- **`Load.after`: the stages agree**; that use case 7 does not need one was its finding.
- **Verbosity: agrees**, with a shorter mutable `merge` than the first one, which made the factor
  1.38 instead of 1.30.
- **Seal: agrees**: 8-9, 23-28, 55-80 and 128-144 ms.

A review on the same day ran every part again. It changed the number of use cases that need a
`Load.after` from four to three, counted the whole call in the share, and gave the rows marked with
it above. The decoding proxy and the other scripts of the reproduction and the review are not in this folder;
the factor of about 2 without the proxy and that of 50 to 350 rest on them.

Not checked by anyone: a quiet machine, a real network, the async runner, commands at the same time.
