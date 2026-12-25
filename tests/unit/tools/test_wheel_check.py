"""The commands ``make test-wheel`` takes from the README (#30)."""

import pytest

from tools.wheel_check import README, commands


def test_the_commands_after_the_database_is_named_are_run():
    # when
    found = commands(README.read_text(encoding="utf-8"))
    # then
    assert found == [
        'platina internal-schema apply --dsn "$DATABASE_URL"',
        "python quickstart.py",
    ]


@pytest.mark.parametrize(
    "block",
    ["python quickstart.py", "export DATABASE_URL=x", ""],
    ids=["no-database", "nothing-to-run", "empty"],
)
def test_a_quickstart_that_cannot_be_followed_is_an_error(block):
    # given
    readme = f"# Platina\n\n## Quickstart\n\n```bash\n{block}\n```\n\n## Development\n"
    # when / then
    with pytest.raises(SystemExit, match="names no database, or runs nothing"):
        commands(readme)
