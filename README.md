# Platina

Translations: [Korean](README-KO.md)

> *Platina* is the old Spanish name of platinum. Platinum resists acids and does not react;
> domain code does not react with the database.

Platina is an ORM for Python 3.14.1+ and PostgreSQL built on one rule: **domain code never knows
the database exists.** Use cases declare the data they need in their signature, run as pure
functions over immutable snapshots and return their changes as data. All I/O happens in one
place (`app.run` / `app.query`), in a transaction the library owns, with SERIALIZABLE and
automatic retries by default.

```python
type PayableOrder = Annotated[Order, orders.payable]

@usecase
def pay(order: PayableOrder, wallet: Annotated[Wallet, Load()], now: Now = INJECTED) -> Changes:
    if order.status is not OrderStatus.PENDING:
        raise AlreadyPaid(order.id)
    return (
        order.set(Order.status.to(OrderStatus.PAID), Order.paid_at.to(now))
        + wallet.set(Wallet.balance.path(Money.amount).add(-order.total.amount))
    )

await app.run(pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(user_id)))
```

## Status

**Under construction; nothing is released.** `App` runs use cases on PostgreSQL: loads, writes,
SERIALIZABLE with retries, async and sync ([`tests/market`](tests/market/) is a small
application). Before the first run, `platina
internal-schema apply --dsn ...` creates the tables Platina keeps for itself; `platina migrate`
(the extra `platina[migrate]`) writes and applies the migrations of the entities' tables. Events
are stored with the changes of a run, and projections keep read models: inline in the same
transaction, or async in a worker, `platina work`. `app.query` runs
queries written in Python or SQL, and `platina gen` makes typed functions of `.sql` files.
`platina check` compares the app, the generated code and the database in CI. A use case is tested
by calling it; `platina.testing` (the extra `platina[testing]`) runs the app on a database per test.
What follows a commit is done by the same worker: `then(...)` runs another use case, and a
`@process` handler talks to services outside the database. The syntax is that of the design document; it
can still change. Platina depends on `anyio` and on `psycopg[pool]` without a
bundled libpq: install `psycopg[binary]` next to it, or a system libpq 14+
([ADR-0013](docs/adr/0013-psycopg-driver-replies.md)). The experiments are in
[`docs/spikes/`](docs/spikes/), among them the type surface
([`docs/spikes/0001-type-surface.md`](docs/spikes/0001-type-surface.md)), ten real use cases on
paper ([`docs/spikes/0002-use-cases-on-paper.md`](docs/spikes/0002-use-cases-on-paper.md)), SSI
concurrency ([`docs/spikes/0003-ssi-internal-tables.md`](docs/spikes/0003-ssi-internal-tables.md))
and the Alembic round trip
([`docs/spikes/0004-alembic-round-trip.md`](docs/spikes/0004-alembic-round-trip.md)).

- Design document: [`docs/design/design.md`](docs/design/design.md)
- Current architecture: [`docs/architecture.md`](docs/architecture.md)
- Decisions after the design document: [`docs/adr/`](docs/adr/)
- How the repository is developed (coding agents + a human maintainer):
  [`docs/workflow.md`](docs/workflow.md)

## Quickstart

[`examples/quickstart.py`](examples/quickstart.py) is one file with an entity and two use cases. It
places an order, pays it once although the request comes twice, and needs Python 3.14.1+ and a
PostgreSQL. Until the first release, install from a checkout:

```bash
git clone https://github.com/devgyurak/platina
cd platina/examples
pip install "psycopg[binary]" ..             # or a system libpq instead of psycopg[binary]
export DATABASE_URL=postgresql://user:password@localhost:5432/database
platina internal-schema apply --dsn "$DATABASE_URL"
python quickstart.py
```

## Development

Requires [uv](https://docs.astral.sh/uv/) and, for integration tests, Docker; the free-threaded tests need a system libpq.

```bash
uv sync              # dependencies (libpq from psycopg-binary, the `binary` group)
make check           # fast gate: lint, pyright + mypy, guards, unit and type tests
make db-up           # PostgreSQL 18 on localhost:26432
make check-all       # everything: + free-threaded unit tests, integration tests, the wheel
make test-wheel      # the built wheel, installed alone, runs the quickstart
make test-unit-ft    # unit tests on free-threaded CPython 3.14t
make help            # all targets
```

Agents and humans follow the same rules: [`AGENTS.md`](AGENTS.md).

## License

Apache-2.0.
