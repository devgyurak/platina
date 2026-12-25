"""The examples of the documentation run (#29, design 11.1).

One that cannot is marked where it stands, with the reason:
``<!-- skip: next "`then` comes with #32" -->``. One that waits for no issue is listed here. A translation has the code of its source.
"""

import pytest

from tests.support.documents import codes, each_without, read, reasons


def test_the_examples_run():
    # when: the README shows a use case of the design document's shop
    reader = read("docs/design/design.md", "README.md")
    # then: a failing example has raised, and these many are not marked
    assert reader.ran == {"design.md": 15, "README.md": 1}
    assert reader.missed == []


def test_an_example_that_does_not_run_waits_for_an_issue_or_is_known():
    # when
    why = [*reasons("docs/design/design.md"), *reasons("README.md")]
    # then
    assert each_without(why, r"comes? with #\d+") == [
        "the entities of spike 0002, use case 1; tests/unit/core/model covers nested paths",
        "a sketch of the internals; the code is platina.app",
        "a sketch of the internals; the code is platina.core.engine",
        "a sketch of the internals; the code is platina.runners",
        "a sketch of the internals; the code is platina.core.expr",
        "a sketch of our own tests, which are in tests/unit/core",
        "a sketch of our own tests, which are in tests/unit/core/engine",
        "a sketch of our own tests, which are in tests/unit/core/engine",
        "a sketch; tests/integration/testing/test_app.py has such a test",
        "type checkers read it, nothing runs it; tests/typing has the tests",
    ]


@pytest.mark.parametrize(
    ("source", "translation"),
    [("docs/design/design.md", "docs/design/design-KO.md"), ("README.md", "README-KO.md")],
)
def test_a_translation_has_the_same_code(source, translation):
    # when / then
    assert codes(translation) == codes(source)
