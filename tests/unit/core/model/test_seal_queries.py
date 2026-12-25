"""Seal stage ⑤: the rows a ``@query`` gives, and the types of a ``@dto`` (#24, design 10.9)."""

import pytest

from platina import SealError
from platina.core.model.registry import collect
from platina.core.model.seal_queries import seal_queries
from tests.support.seal import build_module

SHOP = """
from platina import Col, Entity, Id, Query, Repository, Select, dto, pk, query, raw, select


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()


@dto
class Row:
    id: {field}


class Orders(Repository[Order]):
    @query
    def every(self){returned}:
        return select(Row, id=Order.id)
"""


def registry(*, field="Id[Order]", returned=" -> Select[Row]"):
    return collect([build_module(SHOP.format(field=field, returned=returned))])


@pytest.mark.parametrize("returned", [" -> Select[Row]", " -> Query[Row]"])
def test_a_query_that_says_its_rows_is_sealed(returned):
    # given
    found = registry(returned=returned)
    # when
    seal_queries(found)
    # then
    (row,) = found.dtos
    assert row.__name__ == "Row"


@pytest.mark.parametrize(
    "returned", ["", " -> None", " -> Row", " -> list[Row]", " -> Select[Order]", " -> Select"]
)
def test_a_query_that_does_not_say_its_rows_is_refused(returned):
    # when / then
    with pytest.raises(SealError, match=r"Orders\.every is a @query, and its return") as caught:
        seal_queries(registry(returned=returned))
    assert caught.value.location is not None


@pytest.mark.parametrize("field", ["list[int]", "Later", "object", "int | str"])
def test_a_field_with_no_type_of_a_column_is_refused(field):
    # when / then
    with pytest.raises(SealError, match=r"Row\.id"):
        seal_queries(registry(field=field))
