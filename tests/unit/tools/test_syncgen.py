"""tools/syncgen.py: the sync modules are what it makes of their async sources (#19)."""

import pytest

from tools.syncgen import MODULES, ROOT, UnknownName, formatted, generated, unlisted_modules

SOURCE = """\
async def drive_async(source: AsyncSessionSource) -> None:
    # An await in a comment stays.
    async with source.session() as session:
        await sleep(1)
"""


def test_the_async_words_go_and_the_names_change():
    # when
    text = generated(SOURCE, "a.py")
    # then
    assert text == (
        "# Generated from a.py by tools/syncgen.py. Do not edit.\n"
        "def drive_sync(source: SessionSource) -> None:\n"
        "    # An await in a comment stays.\n"
        "    with source.session() as session:\n"
        "        sleep(1)\n"
    )


def test_a_name_that_looks_async_and_is_not_listed_is_an_error():
    # when / then
    with pytest.raises(UnknownName, match="line 1: add AsyncThing"):
        generated("x = AsyncThing()\n", "a.py")


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("await anyio.sleep(1)\n", "add anyio"),
        ("first = await anext(rows)\n", "add anext"),
        ('__all__ = ["AsyncThing"]\n', "add AsyncThing to TEXT"),
        ('x = f"{y} AsyncThing"\n', "add AsyncThing to TEXT"),
    ],
)
def test_what_means_nothing_in_a_sync_module_is_an_error(source, message):
    # when / then
    with pytest.raises(UnknownName, match=message):
        generated(source, "a.py")


def test_only_the_space_after_a_dropped_word_goes_with_it():
    # when
    text = generated("await(first())\n", "a.py")
    # then
    assert text.endswith("(first())\n")


def test_a_pair_that_nobody_generates_is_found(tmp_path):
    # given
    package = tmp_path / "src/platina/other"
    package.mkdir(parents=True)
    (package / "async_.py").touch()
    (package / "sync_.py").touch()
    # when
    found = unlisted_modules(tmp_path)
    # then
    assert found == ["src/platina/other/async_.py"]


@pytest.mark.parametrize(("source", "target"), MODULES)
def test_the_generated_modules_are_up_to_date(source, target):
    # when
    text = formatted(generated((ROOT / source).read_text(encoding="utf-8"), source))
    # then
    assert text == (ROOT / target).read_text(encoding="utf-8")
