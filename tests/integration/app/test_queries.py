"""The query path on PostgreSQL (#24, design 4.3, 4.6, 4.9)."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from platina import DatabaseError, RunTimeout, TxDefaults, UsageError, dto, raw
from tests.market.models import OrderStatus
from tests.market.reading import OrderLine, OrderSummary, VariantSales, order_queries
from tests.support.market import Broken, round_trips
from tests.support.queries import (
    begun,
    count_of,
    names,
    order,
    read,
    read_during,
    read_together,
    reader_after_its_block,
    rows,
)

both = pytest.mark.parametrize("variant", ["async", "sync"])


@dto
class Number:
    n: int


@dto
class Maybe:
    n: int | None


@dto
class Kinds:
    whole: int
    exact: Decimal
    double: float
    text: str
    yes: bool
    day: date
    moment: datetime
    status: OrderStatus


ITEMS = raw(Number, t"SELECT count(*) AS n FROM items")
ORDERS = raw(Number, t"SELECT count(*) AS n FROM orders")


@both
def test_a_select_gives_its_dto_with_joined_and_counted_rows(market, variant):
    # given
    market.execute("DELETE FROM items WHERE order_id = (SELECT max(id::text)::uuid FROM orders)")
    # when
    found = rows(market, variant, order_queries.summaries())
    # then
    assert found == [
        OrderSummary(
            id=order(22), status=OrderStatus.PENDING, total=Decimal(0), user_id=None, item_count=0
        ),
        OrderSummary(
            id=order(21), status=OrderStatus.PENDING, total=Decimal(0), user_id=None, item_count=2
        ),
    ]


def test_the_limit_and_the_order_reach_the_database(market):
    # when
    found = rows(market, "sync", order_queries.summaries(limit=1))
    # then
    assert (len(found), found[0].id) == (1, order(22))


def test_an_inner_and_an_outer_join_in_one_query(market):
    # when
    found = rows(market, "sync", order_queries.lines(order(21)))
    # then
    assert found == [
        OrderLine(order_id=order(21), variant="tea", first_name=None),
        OrderLine(order_id=order(21), variant="jam", first_name=None),
    ]


@both
def test_raw_sql_binds_its_values_and_keeps_its_percent_signs(market, variant):
    # when
    found = rows(market, variant, order_queries.sold(["tea", "jam", "rye"], 2))
    # then
    assert found == [
        VariantSales(variant="jam", quantity=Decimal(2)),
        VariantSales(variant="tea", quantity=Decimal(4)),
    ]


def test_an_empty_list_and_none_take_their_type_from_the_text(market):
    # given
    nothing, unknown = [], None
    query = raw(
        Number,
        t"SELECT count(*) AS n FROM items "
        t"WHERE variant = ANY({nothing}) OR {unknown}::text IS NOT NULL",
    )
    # when / then
    assert rows(market, "sync", query) == [Number(n=0)]


def test_every_kind_of_column_becomes_its_class(market):
    # given
    moment = datetime(2026, 12, 25, 9, tzinfo=UTC)
    status = OrderStatus.PAID
    query = raw(
        Kinds,
        t"""SELECT 1::smallint AS whole, 1.50 AS exact, 0.5::real AS double, 'a'::char(1) AS text,
            true AS yes, date '2026-12-25' AS day, {moment} AS moment, {status} AS status""",
    )
    # when
    found = rows(market, "sync", query)
    # then
    assert found == [
        Kinds(
            whole=1,
            exact=Decimal("1.50"),
            double=0.5,
            text="a",
            yes=True,
            day=date(2026, 12, 25),
            moment=moment,
            status=OrderStatus.PAID,
        )
    ]


def test_a_query_is_one_round_trip(market):
    # when
    with round_trips() as sent:
        rows(market, "sync", order_queries.summaries())
    # then
    assert (len(sent), len(sent[0])) == (1, 3)


@both
def test_a_query_cannot_write(market, variant):
    # given
    query = raw(
        Number, t"WITH gone AS (DELETE FROM items RETURNING 1) SELECT count(*) AS n FROM gone"
    )
    # when
    with pytest.raises(DatabaseError, match="read-only transaction") as caught:
        rows(market, variant, query)
    # then
    assert (caught.value.sqlstate, count_of(market.dsn, "items")) == ("25006", 4)


@pytest.mark.parametrize("consistency", ["snapshot", "serializable"])
def test_a_read_cannot_write(market, consistency):
    # given
    query = raw(
        Number, t"WITH gone AS (DELETE FROM items RETURNING 1) SELECT count(*) AS n FROM gone"
    )
    # when
    (found,) = read(market, "sync", query, consistency=consistency)
    # then
    assert "read-only transaction" in str(found)
    assert count_of(market.dsn, "items") == 4


@both
def test_sql_that_ends_the_transaction_ends_the_read(market, variant):
    # when
    found = read(market, variant, raw(Number, t"COMMIT"), ORDERS)
    # then
    assert isinstance(found[0], UsageError)
    assert "gives no rows" in str(found[0])
    assert "the read is over" in str(found[1])


def test_a_mistake_in_the_sql_names_the_query(market):
    # when / then
    with pytest.raises(DatabaseError, match="does not exist") as caught:
        rows(market, "sync", raw(Number, t"SELECT missing AS n FROM orders"))
    assert caught.value.usecase == f"{__name__}.Number"


@pytest.mark.parametrize(
    ("query", "message"),
    [
        (raw(Number, t"SELECT 1 AS m"), "no column for n; no field for m"),
        (raw(Number, t"SELECT 1 AS n, 2 AS n"), "two columns named n"),
        (raw(Number, t"SELECT 'a' AS n WHERE false"), "takes bigint, and the column is text"),
        (raw(Number, t"SELECT interval '1 day' AS n"), "a type Platina has no class for"),
        (raw(Number, t"SELECT NULL::bigint AS n"), "takes no None, and the query gave NULL"),
    ],
)
def test_columns_that_do_not_fit_the_class_are_refused(market, query, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        rows(market, "sync", query)


@both
def test_a_query_without_a_connection_says_why(market, variant):
    # given
    market.app = market.unreachable_app()
    # when / then
    with pytest.raises(RunTimeout, match="Database: cannot connect"):
        rows(market, variant, raw(Number, t"SELECT 1 AS n"), timeout="200ms")


@both
def test_the_budget_of_a_query_is_a_run_timeout(market, variant):
    # given
    slow = raw(Number, t"SELECT 1 AS n FROM pg_sleep(20)")
    # when
    with pytest.raises(RunTimeout, match=r"budget of 1\.5s") as caught:
        rows(market, variant, slow, timeout="1500ms")
    # then
    assert caught.value.sqlstate == "57014"


@both
def test_the_budget_of_a_read_covers_the_wait_for_its_moment(market, variant):
    # given: a serializable read waits until this transaction ends
    with market.open_writer():
        # when
        (found,) = read(market, variant, ORDERS, consistency="serializable", timeout="300ms")
    # then
    assert isinstance(found, RunTimeout)
    assert found.sqlstate == "57014"


@both
def test_the_budget_of_a_read_is_one_for_its_queries(market, variant):
    # given
    half = raw(Number, t"SELECT 1 AS n FROM pg_sleep(0.6)")
    # when
    found = read(market, variant, half, half, timeout="1s")
    # then
    assert names(found) == ["list", "RunTimeout"]


@both
def test_the_app_s_default_budget_holds_for_a_query(market, variant):
    # given
    market.app = market.app_with_defaults(TxDefaults(timeout="200ms"))
    # when / then
    with pytest.raises(RunTimeout, match=r"budget of 0\.2s"):
        rows(market, variant, raw(Number, t"SELECT 1 AS n FROM pg_sleep(20)"))


@both
def test_a_read_sees_one_moment(market, variant):
    # when
    found = read(
        market,
        variant,
        ITEMS,
        ITEMS,
        between=lambda: market.execute("DELETE FROM items"),
    )
    # then
    assert (found, count_of(market.dsn, "items")) == ([[Number(n=4)], [Number(n=4)]], 0)


@both
def test_a_serializable_read_begins_deferrable(market, variant):
    # when
    with round_trips() as sent:
        read(market, variant, ORDERS, ORDERS, consistency="serializable")
    # then
    assert sent == [
        [
            "BEGIN ISOLATION LEVEL SERIALIZABLE READ ONLY DEFERRABLE",
            "SELECT count(*) AS n FROM orders",
        ],
        ["SELECT count(*) AS n FROM orders"],
    ]


def test_queries_of_a_read_that_start_together_share_its_transaction(market):
    # when
    with round_trips() as sent:
        found = read_together(market, ORDERS, 5)
    # then
    assert found == [[Number(n=2)]] * 5
    assert begun(sent) == 1


@both
def test_a_failed_query_ends_the_read_and_a_misfit_does_not(market, variant):
    # given
    misfit = raw(Number, t"SELECT 1 AS m")
    failing = raw(Number, t"SELECT 1/0 AS n")
    # when
    found = read(market, variant, misfit, ORDERS, failing, ORDERS)
    # then
    assert names(found) == ["UsageError", "list", "DatabaseError", "UsageError"]
    assert "the read is over" in str(found[-1])


@both
def test_a_query_that_waits_for_one_that_fails_learns_that_the_read_is_over(market, variant):
    # given
    failing = raw(Number, t"SELECT 1 / length(pg_sleep(0.3)::text) AS n")
    # when
    found = read_during(market, variant, failing, ORDERS)
    # then
    assert names(found) == ["DatabaseError", "UsageError"]


def test_a_reader_is_over_with_its_block(market):
    # given
    reader = reader_after_its_block(market)
    # when / then
    with pytest.raises(UsageError, match="the read is over"):
        reader.query(ORDERS)


def test_an_observer_hears_nothing_of_a_query(market):
    # when
    found = rows(market.watched_by(Broken()), "sync", ORDERS)
    # then
    assert found == [Number(n=2)]


def test_a_nullable_field_takes_null(market):
    # when / then
    assert rows(market, "sync", raw(Maybe, t"SELECT NULL::bigint AS n")) == [Maybe(n=None)]
