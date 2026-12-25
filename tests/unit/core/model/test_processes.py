"""``@process``: its declaration, its call and seal's checks (#32, design 4.10, ADR-0021)."""

from datetime import timedelta

import anyio
import pytest

from platina import ProcessContext, RetryLater, SealError, UsageError, process
from platina.core.model.registry import Registry
from platina.core.plan.processes import ProcessParameter, returned_by
from platina.core.plan.retrying import HANDLER
from tests.bank.handlers import Bank, Mailer, approve, tell
from tests.bank.models import Payment, PaymentEnded, PaymentRequested, PaymentSeen, State
from tests.bank.usecases import confirm, refuse
from tests.support.bank import FakeBank
from tests.support.commits import key
from tests.support.jobs import PROCESSES, process_module, sealed_processes, untyped

PAYMENT = untyped(key(1))
REQUESTED = PaymentRequested(payment_id=PAYMENT, amount=5)

# --------------------------------------------------------------------------- the call


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("ok", confirm.bind(payment=Payment.ref(PAYMENT), approval="ok")),
        (None, refuse.bind(payment=Payment.ref(PAYMENT))),
    ],
)
def test_a_handler_is_called_with_fakes_and_describes_the_next_run(answer, expected):
    # given
    bank = FakeBank(answer)
    # when
    returned = anyio.run(approve, REQUESTED, ProcessContext(idempotency_key="k"), bank)
    # then
    assert returned == expected
    assert bank.calls == [(5, "k")]


def test_a_handler_keeps_the_name_of_its_function():
    # when / then
    assert repr(approve) == "<process approve>"
    assert approve.__doc__ is approve.__platina_function__.__doc__


# --------------------------------------------------------------------------- the declaration


@pytest.mark.parametrize(
    ("given_", "message"),
    [
        ({"timeout": "soon"}, "'soon' is not a duration"),
        ({"retry": 3}, r"retry=3\) is not a RetryLater"),
    ],
)
def test_an_option_of_another_kind_is_refused(given_, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        process(on=PaymentRequested, **given_)


@pytest.mark.parametrize("function", [lambda event: None, PaymentRequested, 3])
def test_a_handler_is_an_async_function(function):
    # when / then
    with pytest.raises(UsageError, match=r"is not an async function\n.*to_thread"):
        process(on=PaymentRequested)(untyped(function))


def test_a_registry_refuses_another_thing_as_a_handler():
    # when / then
    with pytest.raises(UsageError, match="is not an @process handler"):
        Registry(processes=untyped((confirm,)))


# --------------------------------------------------------------------------- the record


def test_the_record_has_what_the_worker_needs():
    # when
    record = PROCESSES["approve"]
    context, bank = record.parameters
    # then
    assert record.name == "tests.bank.handlers.approve"
    assert record.events == (PaymentRequested,)
    assert (context.name, context.wants) == ("ctx", "context")
    assert (bank.name, bank.wants) == ("bank", Bank)
    assert record.timeout == timedelta(milliseconds=500)
    assert record.retry == RetryLater(max_attempts=3, within="1h")


def test_two_events_have_one_handler_with_the_usual_options():
    # when
    record = PROCESSES["tell"]
    # then
    assert record.events == (PaymentEnded, PaymentSeen)
    assert record.parameters == (ProcessParameter("mailer", Mailer),)
    assert (record.timeout, record.retry) == (timedelta(seconds=30), HANDLER)
    assert record.invoke is tell


@pytest.mark.parametrize(
    ("module", "message"),
    [
        (lambda: process_module("e: Paid", on="Order"), "is on Order, which is not an event"),
        (lambda: process_module("e: Paid", on="(Paid, Paid)"), "names one event twice"),
        (lambda: process_module("e: Paid", on="()"), "names no event"),
        (lambda: process_module(""), "takes no event"),
        (lambda: process_module("e"), "e, is not annotated with the event"),
        (lambda: process_module("e: Sent"), "e, is not annotated with the event"),
        (lambda: process_module("e: Paid | Sent"), "e, is not annotated with the event"),
        (lambda: process_module("*, e: Paid"), "e, is not annotated with the event"),
        (
            lambda: process_module("e: Paid", on="(Paid, Sent)"),
            "e, is not annotated with the event",
        ),
        (lambda: process_module("e: Paid, bank"), "bank is not annotated with a class"),
        (lambda: process_module("e: Paid, bank: list[int]"), "bank is not annotated with a class"),
        (lambda: process_module("e: Paid, bank: Gone"), "an annotation cannot be evaluated"),
        (lambda: process_module("e: Paid, bank: Bank = None"), "bank has a default"),
        (lambda: process_module("e: Paid, *banks: Bank"), "banks cannot be filled by its name"),
        (lambda: process_module("e: Paid, **banks: Bank"), "banks cannot be filled by its name"),
    ],
)
def test_a_handler_that_a_worker_could_not_call_is_refused(module, message):
    # when
    with pytest.raises(SealError, match=message) as error:
        sealed_processes(module())
    # then
    assert error.value.usecase == "shop.handlers.act"
    assert error.value.location is not None


@pytest.mark.parametrize("parameters", ["e: Paid | Sent, ctx: ProcessContext", "e: Sent | Paid"])
def test_a_handler_of_two_events_takes_either(parameters):
    # when
    (record,) = sealed_processes(process_module(parameters, on="(Paid, Sent)"))
    # then
    assert len(record.events) == 2


@pytest.mark.parametrize("returned", [None, confirm.bind(payment=PAYMENT, approval="x")])
def test_a_handler_returns_a_bound_use_case_or_nothing(returned):
    # when / then
    assert returned_by(PROCESSES["approve"], returned) is returned


@pytest.mark.parametrize("returned", [3, confirm, (None,)])
def test_another_returned_value_is_refused(returned):
    # when / then
    with pytest.raises(UsageError, match="returned"):
        returned_by(PROCESSES["approve"], returned)


def test_a_handler_without_a_next_run_returns_nothing():
    # given
    mailer = Mailer()
    # when
    anyio.run(tell, PaymentSeen(payment_id=PAYMENT), mailer)
    # then
    assert mailer.sent == [(PAYMENT, State.REQUESTED)]
