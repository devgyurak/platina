"""The arguments of a use case that runs later (#32, ADR-0021)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from platina import UsageError
from platina.core.engine.arguments import packed_arguments, unpacked_arguments
from tests.bank.models import Layout, Line, Payment, State
from tests.bank.usecases import receipts, write_receipt
from tests.support.commits import key
from tests.support.jobs import (
    kept,
    untyped,
    usecase_record,
    with_classes,
    without_defaults,
    without_parameter,
)

RECORD = usecase_record("write_receipt")
texts = st.text(st.characters(exclude_categories=["Cs"], exclude_characters="\x00"))
layouts = st.builds(
    Layout,
    lines=st.lists(st.builds(Line, text=texts, times=st.integers()), max_size=3).map(tuple),
    state=st.sampled_from(State),
    footer=st.none() | texts,
)


@given(layouts, st.integers(), st.none() | st.integers(1, 9), st.integers(0, 99))
def test_the_arguments_come_back_equal(layout, copies, version, number):
    # given
    payment = Payment.ref(untyped(key(number)), expected_version=version)
    bound = write_receipt.bind(payment=payment, layout=layout, copies=copies)
    # when / then
    assert kept(bound, "write_receipt") == bound


@pytest.mark.parametrize("ids", [[], [key(1), key(2)], (key(1),), {key(1), key(2)}, frozenset()])
def test_a_collection_comes_back_as_it_was(ids):
    # given
    bound = receipts.bind(ids=untyped(ids))
    # when / then
    assert kept(bound, "receipts") == bound


@pytest.mark.parametrize(
    ("layout", "message"),
    [
        (object(), "holds a object"),
        (State, "holds a EnumType"),
        (Layout((untyped(object()),), State.REQUESTED), "holds a object"),
        (Layout((), State.REQUESTED, "\x00"), "holds a text that PostgreSQL cannot hold"),
    ],
)
def test_an_argument_that_could_not_come_back_is_refused(layout, message):
    # given
    bound = write_receipt.bind(payment=Payment.ref(untyped(key(1))), layout=untyped(layout))
    # when / then
    with pytest.raises(UsageError, match=message) as error:
        packed_arguments(bound, RECORD, "shop.confirm")
    assert error.value.usecase == "shop.confirm"
    assert "the argument layout of tests.bank.usecases.write_receipt" in str(error.value)


# --------------------------------------------------------------------------- the next release


def test_a_parameter_that_was_added_gets_its_default():
    # given
    bound = write_receipt.bind(
        payment=Payment.ref(untyped(key(1))), layout=Layout((), State.REQUESTED)
    )
    old = packed_arguments(bound, without_parameter(RECORD, "copies"), "x")
    text = old.replace(',"copies":["int","1"]', "")
    # when
    values = unpacked_arguments(text, RECORD)
    # then
    assert text != old
    assert values["copies"] == 1


@pytest.mark.parametrize(
    ("record", "message"),
    [
        (without_parameter(RECORD, "copies"), "the stored arguments have copies"),
        (with_classes(RECORD, "tests.bank.models.State"), "the stored argument layout cannot"),
    ],
)
def test_arguments_that_do_not_fit_any_more_are_refused(record, message):
    # given
    bound = write_receipt.bind(
        payment=Payment.ref(untyped(key(1))), layout=Layout((), State.REQUESTED)
    )
    text = packed_arguments(bound, RECORD, "x")
    # when / then
    with pytest.raises(UsageError, match=message):
        unpacked_arguments(text, record)


def test_a_missing_argument_is_named():
    # when / then
    with pytest.raises(UsageError, match="the stored arguments have no payment"):
        unpacked_arguments("{}", without_defaults(RECORD))


def test_only_a_class_that_the_annotations_name_is_built():
    # given
    text = '{"payment":["object","subprocess.Popen",["args","ls"]],"layout":null}'
    # when / then
    with pytest.raises(UsageError, match=r"KeyError: 'subprocess\.Popen'"):
        unpacked_arguments(text, RECORD)
