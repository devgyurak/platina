"""The pytest fixtures. A project turns them on in its top ``conftest.py``::

    pytest_plugins = ["platina.testing.plugin"]

They work on the app that ``[tool.platina]`` in ``pyproject.toml`` names, and on the PostgreSQL
server of the environment variable ``PLATINA_TEST_DSN``, or else of libpq's own variables; its role
has to be allowed to create databases. The databases are made on that server and dropped again;
nothing that is there is touched. Override a fixture to change its part, for example
``platina_schema`` when another tool creates the tables.
"""

import os
from collections.abc import Iterator
from functools import partial

import pytest

from platina.app import App
from platina.app.project import Project, project
from platina.testing.app import TestApp
from platina.testing.databases import Fill, Template, fill_declared, fill_migrated, template


@pytest.fixture(scope="session")
def platina_project(pytestconfig: pytest.Config) -> Project:
    """``[tool.platina]`` of the ``pyproject.toml`` in pytest's root folder."""
    return project(pytestconfig.rootpath)


@pytest.fixture(scope="session")
def platina_app(platina_project: Project) -> App:
    """The project's app, sealed. Its own database is never connected to."""
    app = platina_project.load()
    app.seal()
    return app


@pytest.fixture(scope="session")
def platina_schema(platina_project: Project, platina_app: App) -> Fill:
    """What fills an empty database: the project's migrations, or the declared tables when it has
    none."""
    if platina_project.migrations is None:
        return partial(fill_declared, platina_app)
    return partial(fill_migrated, platina_app, platina_project.migrations)


@pytest.fixture(scope="session")
def platina_template(platina_schema: Fill) -> Iterator[Template]:
    """The filled database, made once per session: once per worker with pytest-xdist."""
    with template(os.environ.get("PLATINA_TEST_DSN", ""), platina_schema) as made:
        yield made


@pytest.fixture
def pg_database(platina_template: Template) -> Iterator[str]:
    """The dsn of a database of the test's own, with the project's tables."""
    with platina_template.copy() as dsn:
        yield dsn


@pytest.fixture
def app_with_db(platina_app: App, pg_database: str) -> TestApp:
    """The app on ``pg_database``."""
    return TestApp(platina_app, pg_database)
