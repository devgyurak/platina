"""``App.seal()``: what a listed module stands for, and what a mistake says (#21, ADR-0014)."""

from functools import partial
from importlib import import_module
from threading import Event

import pytest

from platina import App, SealError, UsageError
from tests.support.market import both_ended, ended_within, messages_of
from tests.support.packages import entity, tables

DSN = "postgresql://nobody@nowhere/none"

imports_modules = pytest.mark.thread_unsafe(reason="writes sys.path and sys.modules")


def app_of(*modules):
    return App(dsn=DSN, modules=list(modules))


@imports_modules
def test_a_package_stands_for_every_module_under_it_in_name_order(packages):
    # given
    name = packages.make(
        {
            "sales/__init__.py": entity("Sale"),
            "sales/later.py": entity("Later"),
            "sales/early.py": entity("Early"),
            "billing.py": entity("Bill"),
        }
    )
    # when
    registry = app_of(name).seal()
    # then
    assert tables(registry) == ["Bill", "Sale", "Early", "Later"]
    assert set(registry.usecases) == {
        f"{name}.billing.keep_Bill",
        f"{name}.sales.keep_Sale",
        f"{name}.sales.early.keep_Early",
        f"{name}.sales.later.keep_Later",
    }


@imports_modules
def test_a_listed_module_stands_for_itself(packages):
    # given
    name = packages.make({"one.py": entity("One"), "two.py": entity("Two")})
    # when
    registry = app_of(f"{name}.two").seal()
    # then
    assert tables(registry) == ["Two"]


@imports_modules
def test_a_module_listed_twice_counts_once(packages):
    # given
    name = packages.make({"one.py": entity("One"), "two.py": entity("Two")})
    # when
    registry = app_of(f"{name}.two", name).seal()
    # then
    assert tables(registry) == ["Two", "One"]


@imports_modules
def test_the_program_of_a_package_does_not_run(packages):
    # given
    name = packages.make({"__main__.py": "raise SystemExit(3)", "one.py": entity("One")})
    # when / then
    assert tables(app_of(name).seal()) == ["One"]


@imports_modules
def test_a_module_that_cannot_be_imported_is_named_with_the_way_out(packages):
    # given
    name = packages.make({"one.py": entity("One"), "tests.py": "import no_such_library"})
    # when
    with pytest.raises(SealError) as raised:
        app_of(name).seal()
    # then
    assert f"the module {name}.tests cannot be imported: ModuleNotFoundError" in str(raised.value)
    assert f"list the modules of {name} one by one" in str(raised.value)
    assert isinstance(raised.value.__cause__, ModuleNotFoundError)


def test_a_name_that_is_no_module_is_a_seal_error():
    # when / then
    with pytest.raises(SealError, match="the module no_such_shop cannot be imported"):
        app_of("no_such_shop").seal()


@imports_modules
def test_a_refused_declaration_keeps_its_own_error(packages):
    # given
    name = packages.make({"one.py": entity("One").replace("= pk()", "= 3")})
    # when / then
    with pytest.raises(UsageError) as raised:
        app_of(name).seal()
    assert "One.id" in str(raised.value)


def test_seal_gives_the_same_registry_again():
    # given
    app = app_of("tests.market")
    # when / then
    assert app.seal() is app.seal()


@pytest.mark.parametrize("modules", ["shop.billing", [], [3], None])
def test_modules_is_a_list_of_names(modules):
    # when / then
    with pytest.raises(UsageError, match="not a list of module names"):
        App(dsn=DSN, modules=modules)


@imports_modules
def test_a_module_that_seals_the_app_while_it_is_imported_is_named(packages):
    # given: an ASGI entry point inside the package, say
    name = packages.make({"entry.py": "import offered_app\noffered_app.app.seal()"})
    app = app_of(name)
    packages.offer("offered_app", app=app)
    # when
    ended = ended_within(10, app.seal)
    # then
    assert isinstance(ended, SealError)
    assert "`app.seal()` was called by a module that it was importing" in str(ended)
    assert f"Module: {name}.entry" in str(ended)


@imports_modules
def test_a_module_that_seals_through_another_one_is_the_one_that_is_named(packages):
    # given
    boot = "import offered_app\ndef boot():\n    offered_app.app.seal()"
    name = packages.make({"core.py": boot, "entry.py": "from .core import boot\nboot()"})
    app = app_of(name)
    packages.offer("offered_app", app=app)
    # when
    ended = ended_within(10, app.seal)
    # then
    assert f"Module: {name}.entry" in str(ended)


@imports_modules
def test_two_threads_that_wait_for_each_other_in_seal_are_told(packages, monkeypatch):
    # given: one seals, and the other imports the module that it comes to next
    monkeypatch.setattr("platina.app.application.SEAL_WAIT", 0.2)
    name = packages.make(
        {
            "a_slow.py": "import offered_app\noffered_app.wait(10)",
            "entry.py": "import offered_app\noffered_app.here()\noffered_app.app.seal()",
        }
    )
    app = app_of(name)
    imported = Event()
    packages.offer("offered_app", app=app, here=imported.set, wait=imported.wait)
    # when
    ended = both_ended(app.seal, partial(import_module, f"{name}.entry"))
    # then
    assert "another thread has been in `app.seal()`" in "".join(messages_of(ended, SealError))


@imports_modules
@pytest.mark.parametrize("name", ["main", "domain", "__init__main"])
def test_only_the_program_of_a_package_is_left_out(packages, name):
    # given
    package = packages.make({f"{name}.py": entity("One")})
    # when / then
    assert tables(app_of(package).seal()) == ["One"]


@imports_modules
def test_a_module_that_ends_the_program_is_named(packages):
    # given
    name = packages.make({"script.py": "import sys\nsys.exit(3)"})
    # when / then
    with pytest.raises(
        SealError, match=rf"the module {name}\.script cannot be imported: SystemExit"
    ):
        app_of(name).seal()


@imports_modules
def test_a_listed_module_that_fails_itself_is_not_called_a_wrong_name(packages):
    # given
    name = packages.make({"one.py": "import no_such_library"})
    # when / then
    with pytest.raises(SealError, match="the module itself fails"):
        app_of(f"{name}.one").seal()


@imports_modules
def test_seal_works_again_once_the_module_is_corrected(packages):
    # given
    name = packages.make({"one.py": "import no_such_library"})
    app = app_of(name)
    with pytest.raises(SealError):
        app.seal()
    # when
    packages.rewrite(name, "one.py", entity("One"))
    # then
    assert tables(app.seal()) == ["One"]
