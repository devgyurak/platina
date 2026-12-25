"""``[tool.platina]`` in ``pyproject.toml`` and what ``platina migrate`` says without it (#25)."""

import pytest

from platina import UsageError
from platina.cli.project import Project, project


def test_a_project_names_its_app_and_the_folder_of_its_migrations(tmp_path):
    # given
    (tmp_path / "pyproject.toml").write_text(
        '[tool.platina]\napp = "shop.app:app"\nmigrations = "db/migrations"\n'
    )
    # when / then
    assert project(tmp_path) == Project("shop.app:app", tmp_path / "db/migrations")


@pytest.mark.parametrize("text", ["", "[tool.other]\n", "[tool.platina]\napp = 3\n"])
def test_a_project_without_an_app_is_told_what_to_write(tmp_path, text):
    # given
    (tmp_path / "pyproject.toml").write_text(text)
    # when / then
    with pytest.raises(UsageError, match=r"add a table \[tool\.platina\]"):
        project(tmp_path)


def test_a_folder_without_a_project_is_told_the_same(tmp_path):
    # when / then
    with pytest.raises(UsageError, match="does not say where the app is"):
        project(tmp_path)


@pytest.mark.thread_unsafe(reason="loading puts the current folder on sys.path")
@pytest.mark.parametrize(
    ("app", "message"),
    [
        ("no_such_module:app", "No module named 'no_such_module'"),
        ("platina:no_such_name", "no attribute 'no_such_name'"),
        ("platina", "was not found"),
        ("platina:App", "is a type, not an App"),
    ],
)
def test_an_app_that_is_not_there_is_named(app, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        Project(app, None).load()
