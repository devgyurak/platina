"""``app.provide`` and what a worker checks before it begins (#32, ADR-0021)."""

import anyio
import pytest

from platina import App, UsageError
from tests.bank.handlers import Bank, Mailer
from tests.support.bank import FakeBank
from tests.support.jobs import BANK, services_during, untyped


@pytest.fixture
def app():
    """The bank's app, sealed, without services."""
    app = App(dsn="", modules=["tests.bank"])
    app.seal()
    return app


def test_a_service_is_made_once_and_closed_at_the_end():
    # given
    bank, mailer = FakeBank(), Mailer()
    # when
    services, closed_during = services_during(
        {Bank: bank.opened, Mailer: lambda: mailer}, BANK.processes, lambda: bank.closed
    )
    # then
    assert services == {Bank: bank, Mailer: mailer}
    assert (closed_during, bank.closed) == (False, True)


def test_a_service_that_nobody_provides_is_named(app):
    # given
    app.provide(Mailer, Mailer)
    # when
    with pytest.raises(UsageError, match=r"approve wants a Bank \(bank\)") as error:
        anyio.run(app.work)
    # then
    assert "app.provide(Bank, ...)" in str(error.value)


@pytest.mark.parametrize(("cls", "factory"), [("Bank", FakeBank), (Bank, FakeBank())])
def test_a_service_is_a_class_and_a_function_that_makes_one(app, cls, factory):
    # when / then
    with pytest.raises(UsageError, match="takes a class and a function"):
        app.provide(untyped(cls), untyped(factory))


@pytest.mark.parametrize("jobs", [0, -1, True, 1.5])
def test_a_worker_has_a_number_of_slots(app, jobs):
    # when / then
    with pytest.raises(UsageError, match="jobs="):
        anyio.run(lambda: app.work(jobs=untyped(jobs)))


def test_handlers_need_an_event_loop(app):
    # when / then
    with pytest.raises(UsageError, match=r"has @process handlers, which need an event loop"):
        app.catch_up_sync()
