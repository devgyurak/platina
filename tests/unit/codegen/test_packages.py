"""Where the queries of an app are looked for (#24, design 4.9)."""

import pytest

from platina import UsageError
from platina.codegen import check
from platina.codegen.packages import query_packages
from platina.core.schema.entities import EntityMap
from tests.support.codegen import names_of, package_with

pytestmark = pytest.mark.thread_unsafe(reason="writes sys.path")


@pytest.mark.parametrize(
    ("listed", "found"),
    [
        ("{0}", ["{0}", "{0}.billing"]),
        ("{0}.models", ["{0}"]),
        ("{0}.billing", ["{0}.billing"]),
        ("{0}.missing", []),
    ],
)
def test_a_module_stands_for_its_package_and_a_package_for_those_under_it(
    tmp_path, monkeypatch, listed, found
):
    # given
    name = package_with(
        tmp_path, monkeypatch, "models.py", "queries/a.sql", "billing/generated/sql.py"
    )
    # when
    packages = query_packages([listed.format(name)])
    # then
    assert names_of(packages, name) == found


def test_a_query_in_a_folder_under_the_queries_is_refused(tmp_path, monkeypatch):
    # given
    name = package_with(tmp_path, monkeypatch, "queries/old/a.sql")
    # when / then
    with pytest.raises(UsageError, match="in a folder under `queries`"):
        query_packages([name])


def test_an_app_without_queries_learns_where_they_were_looked_for(tmp_path, monkeypatch):
    # given
    name = package_with(tmp_path, monkeypatch, "models.py")
    # when / then
    assert f"no queries in {name}: write" in check([f"{name}.models"], EntityMap(()))
