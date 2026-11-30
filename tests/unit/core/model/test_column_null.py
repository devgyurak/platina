"""``Column.is_null()`` / ``is_not_null()``: the explicit null tests (#9 part D, design 8.2).

On a nullable column they build ``IsNull(ref, negated)``; a path to a nullable field of an
embedded value is fine. Rejected with a ``UsageError`` naming the root owner (``entity``) and the
dotted field path (``field``): a non-null column, reached by an untyped caller (the self type
rejects it for typed ones), says the column is never NULL; a whole embedded value; a field of a
``@value`` / ``@event``, reported before the "never NULL" rule. A path whose final field is
non-null is never NULL too, and names the dotted field (``total.amount``).
"""

import pytest

from platina import UsageError
from platina.core.expr.nodes import IsNull
from platina.core.expr.pred import build_pred
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import column_ref
from tests.support.comparisons import Sheet, Stamp, Stamped
from tests.support.fields import Money
from tests.support.operations import Fee, Meter, untyped

NULL_TESTS = [("is_null", False), ("is_not_null", True)]


@pytest.mark.parametrize(
    "column",
    [Sheet.maybe_count, Sheet.maybe_ledger_id, Sheet.maybe_aliased, Sheet.maybe_color],
    ids=["int", "id-fk", "type-alias", "enum"],
)
@pytest.mark.parametrize(("method", "negated"), NULL_TESTS, ids=["is-null", "is-not-null"])
def test_null_test_on_a_nullable_column_builds_an_is_null_node(method, negated, column):
    # when
    pred = getattr(column, method)()
    # then
    assert pred == build_pred(IsNull(column_ref(column), negated))


@pytest.mark.parametrize(("method", "negated"), NULL_TESTS, ids=["is-null", "is-not-null"])
def test_null_test_on_a_path_to_a_nullable_field_builds_an_is_null_node_on_the_nested_ref(
    method, negated
):
    # given
    path = Meter.fee.path(Fee.amount)
    # when
    pred = getattr(path, method)()
    # then
    assert pred == build_pred(IsNull(ColumnRef(Meter, "fee", ColumnRef(Fee, "amount")), negated))


@pytest.mark.parametrize(
    ("column", "name"),
    [(Sheet.count, "count"), (Sheet.id, "id"), (Sheet.ledger_id, "ledger_id")],
    ids=["column", "key", "fk"],
)
@pytest.mark.parametrize("method", ["is_null", "is_not_null"])
def test_null_test_on_a_non_null_column_raises_usage_error_naming_the_field(method, column, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        getattr(untyped(column), method)()
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


@pytest.mark.parametrize("method", ["is_null", "is_not_null"])
def test_null_test_on_a_non_null_column_says_it_is_never_null(method):
    # when / then
    with pytest.raises(UsageError, match="never NULL"):
        getattr(untyped(Sheet.count), method)()


@pytest.mark.parametrize("method", ["is_null", "is_not_null"])
def test_null_test_on_an_embedded_value_raises_usage_error_naming_the_path(method):
    # when / then
    with pytest.raises(UsageError) as raised:
        getattr(untyped(Sheet.total), method)()
    assert (raised.value.entity, raised.value.field, "path(" in str(raised.value.hint)) == (
        Sheet,
        "total",
        True,
    )


@pytest.mark.parametrize(
    ("column", "owner"), [(Stamp.amount, Stamp), (Stamped.amount, Stamped)], ids=["value", "event"]
)
@pytest.mark.parametrize("method", ["is_null", "is_not_null"])
def test_null_test_on_a_field_of_a_value_or_event_reports_not_an_entity(method, column, owner):
    # when / then
    with pytest.raises(UsageError, match="not an entity") as raised:
        getattr(untyped(column), method)()
    assert (raised.value.entity, raised.value.field) == (owner, "amount")


@pytest.mark.parametrize("method", ["is_null", "is_not_null"])
def test_null_test_on_a_path_to_a_non_null_field_says_never_null_naming_the_dotted_field(method):
    # given
    path = Sheet.total.path(Money.amount)
    # when / then
    with pytest.raises(UsageError, match="never NULL") as raised:
        getattr(untyped(path), method)()
    assert (raised.value.entity, raised.value.field) == (Sheet, "total.amount")
