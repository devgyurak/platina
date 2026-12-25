"""What the reader of the documents notices, on documents of a few lines (#29)."""

import pytest

from platina import RelationNotLoaded, SealError, UsageError
from tests.support.documents import Reader, codes, reasons, shop_of

SHOP = """
```python
# shop/entities.py
from platina import Entity, Col, pk

class Note(Entity, table="notes"):
    id: Col[int] = pk(generated="identity")
    text: Col[str]
```
"""

WITH_OTHERS = """
```python
# shop/entities.py
from platina import Col, Entity, Rel, fk, one_to_many, pk

class Note(Entity, table="notes"):
    id: Col[int] = pk(generated="identity")
    text: Col[str]
    others: Rel[list[Other]] = one_to_many(lambda: Other.note_id)

class Other(Entity, table="others"):
    id: Col[int] = pk(generated="identity")
    note_id: Col[int] = fk(lambda: Note)
    text: Col[str]
```
"""


@pytest.fixture
def document(tmp_path):
    return tmp_path / "a.md"


def test_an_example_sees_the_shop_and_leaves_nothing(document):
    # given
    document.write_text(f"{SHOP}\n```python\nmine = Note\n```\n\n```python\nmine\n```\n")
    # when / then
    with pytest.raises(NameError, match="mine"):
        Reader(assumes_the_rest=False).read(document)


@pytest.mark.parametrize(
    ("example", "error"),
    [
        ("def test_it():\n    assert Note is None", AssertionError),
        ("async def test_it():\n    assert Note is None", AssertionError),
        ("class Bad(Entity, table='bad'):\n    id: Col[list[int]] = pk()", SealError),
        (
            "class Note(Entity, table='n'):\n    id: Col[int] = pk(generated='projection')",
            SealError,
        ),
        ("Note.stub(id=1, text=2)", UsageError),
    ],
)
def test_what_an_example_gets_wrong_is_raised(document, example, error):
    # given
    document.write_text(f"{SHOP}\n```python\n{example}\n```\n")
    # when / then
    with pytest.raises(error):
        Reader(assumes_the_rest=False).read(document)


def test_a_marked_example_is_left_out_and_counts_as_none_that_ran(document):
    # given
    document.write_text('<!-- skip: next "it waits" -->\n```python\nraise LookupError\n```\n')
    reader = Reader(assumes_the_rest=False)
    # when
    reader.read(document)
    # then
    assert reader.ran == {}
    assert reasons(document) == ["it waits"]


@pytest.mark.parametrize(
    "mark",
    [
        "<!-- skip: next -->",
        '<!-- skip: next "" -->',
        "<!--skip: next-->",
        "<!-- skip next -->",
        '<!-- skip: next\n"on two lines" -->',
        '<!-- skip: start "more than one" -->',
        "\t<!-- skip: next -->",
        '<!-- skip: next if(True, reason="another form") -->',
        "<!--- skip: next --->",
    ],
)
def test_a_mark_gives_a_reason(document, mark):
    # given
    document.write_text(f"{mark}\n```python\n1\n```\n")
    # when / then
    with pytest.raises(AssertionError, match="give no reason"):
        reasons(document)


@pytest.mark.parametrize(
    ("example", "missed"),
    [
        ("def helper():\n    return 1", ["a.md:12: helper"]),
        ("def helper():\n    return 1\nhelper()", []),
        ("def helper(): ...", []),
        ("type Loaded = Note", ["a.md:12: Loaded"]),
        ("async def test_it():\n    pass", []),
    ],
)
def test_what_nothing_evaluated_is_known(document, example, missed):
    # given
    document.write_text(f"{SHOP}\n```python\n{example}\n```\n")
    reader = Reader(assumes_the_rest=False)
    # when
    reader.read(document)
    # then
    assert reader.missed == missed


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("return note.set(Note.text.to(note.titel))", AttributeError),
        ("return note.set(Note.text.to(1))", UsageError),
        ("raise LookupError(note.id)", LookupError),
        ("return note.set(Note.text.to(note.others[0].text))", RelationNotLoaded),
    ],
)
def test_a_use_case_of_an_example_is_called(document, body, error):
    # given
    document.write_text(
        f"{WITH_OTHERS}\n```python\n"
        "from platina import Changes, usecase\n\n"
        f"@usecase\ndef use(note: Note) -> Changes:\n    {body}\n```\n"
    )
    # when / then
    with pytest.raises(error):
        Reader(assumes_the_rest=False).read(document)


def test_a_use_case_of_a_file_is_called(document):
    # given
    document.write_text(
        f"{SHOP}\n```python\n# shop/usecases.py\nfrom platina import Changes, usecase\n\n"
        "@usecase\ndef use(note: Note) -> Changes:\n    raise LookupError(note.id)\n```\n"
    )
    # when / then
    with pytest.raises(LookupError):
        Reader(assumes_the_rest=False).read(document)


def test_a_use_case_may_refuse_with_an_exception_of_the_shop(document):
    # given
    document.write_text(
        f"{SHOP}\n```python\nfrom platina import Changes, usecase\n\n"
        "class Refused(Exception): ...\n\n"
        "@usecase\ndef use(note: Note) -> Changes:\n    raise Refused(note.id)\n```\n"
    )
    reader = Reader(assumes_the_rest=False)
    # when
    reader.read(document)
    # then
    assert reader.missed == []


@pytest.mark.parametrize(
    ("body", "error", "message"),
    [
        ("Note.ref(note.nummer)", AttributeError, "nummer"),
        ("note", UsageError, "not a ref of Note"),
    ],
)
def test_the_function_of_a_dependent_load_is_called(document, body, error, message):
    # given
    document.write_text(
        f"{SHOP}\n```python\nfrom typing import Annotated\n"
        "from platina import INJECTED, Changes, Load, usecase\n\n"
        f"def other(note: Note) -> Note:\n    return {body}\n\n"
        "@usecase\n"
        "def use(note: Note, more: Annotated[Note, Load.after(other)] = INJECTED) -> Changes:\n"
        '    return note.set(Note.text.to("x"))\n```\n'
    )
    # when / then
    with pytest.raises(error, match=message):
        Reader(assumes_the_rest=False).read(document)


@pytest.mark.parametrize(
    ("example", "error"),
    [
        (
            "@projection(on=OrderPaid, into=UserSpending, key=OrderPaid.user_id)\n"
            "def wrong(e: OrderPaid) -> Ops[UserSpending]:\n    raise LookupError(e.user_id)",
            LookupError,
        ),
        (
            "class UserSpending(Entity, table='user_spending'):\n"
            "    user_id: Col[Id[User]] = pk(generated='projection')\n"
            "    total: Col[list[int]]",
            SealError,
        ),
    ],
    ids=["an event is projected", "a read model is sealed"],
)
def test_what_an_example_says_of_a_read_model_is_checked(document, example, error):
    # given
    document.write_text(f"{shop_of('docs/design/design.md')}\n```python\n{example}\n```\n")
    # when / then
    with pytest.raises(error):
        Reader().read(document)


@pytest.mark.parametrize(
    ("other", "same"),
    [
        ("SELECT 1 -- ein Wort\n", True),
        ("SELECT 2 -- a word\n", False),
        ("-- name: two\nSELECT 1\n", False),
    ],
)
def test_the_sql_of_a_translation_is_the_same(tmp_path, other, same):
    # given
    source, translation = tmp_path / "a.md", tmp_path / "b.md"
    source.write_text("```sql\nSELECT 1 -- a word\n```\n")
    translation.write_text(f"```sql\n{other}```\n")
    # when / then
    assert (codes(source) == codes(translation)) == same


@pytest.mark.parametrize(
    ("other", "same"),
    [
        ('f("orders", why="two other words")  # other', True),
        ('f("order", why="some words")', False),
        ('f("orders", why=t"SELECT 1")', False),
        ('g("orders", why="some words")', False),
    ],
)
@pytest.mark.parametrize("indent", ["", "  "])
def test_a_translation_may_change_words_only(tmp_path, other, same, indent):
    # given
    source, translation = tmp_path / "a.md", tmp_path / "b.md"
    source.write_text(f'{indent}```python\n{indent}f("orders", why="some words")\n{indent}```\n')
    translation.write_text(f"{indent}```python\n{indent}{other}\n{indent}```\n")
    # when / then
    assert (codes(source) == codes(translation)) == same
