import pytest

from tests.support.packages import packages_in


@pytest.fixture
def packages(tmp_path):
    with packages_in(tmp_path) as made:
        yield made
