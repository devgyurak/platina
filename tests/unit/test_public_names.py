"""The names ``platina`` exports (ADR-0001): one object each, defined in the core or in ``app``.

``__all__`` is pinned exactly here; the exception names are the list
``tests/unit/core/test_errors.py`` also reads (``tests/support/errors.py``).
"""

import importlib

import pytest

import platina
from tests.support.errors import EXCEPTION_NAMES

# #9 part B1: the field descriptors, specifiers and @value, with the module that defines each.
FIELD_NAMES = [
    ("Col", "platina.core.model.fields"),
    ("Column", "platina.core.model.fields"),
    ("Id", "platina.core.schema.types"),
    ("value", "platina.core.model.value"),
    ("column", "platina.core.model.specifiers"),
    ("pk", "platina.core.model.specifiers"),
    ("fk", "platina.core.model.specifiers"),
    ("parent_fk", "platina.core.model.specifiers"),
    ("embedded", "platina.core.model.specifiers"),
    ("version_column", "platina.core.model.specifiers"),
    ("server_now", "platina.core.expr.nodes"),
]

# #9 part B2: the entity base and the event decorator.
DECLARATION_NAMES = [
    ("Entity", "platina.core.model.entity"),
    ("event", "platina.core.model.event"),
]

# #9 part C2: relations, their class-access types and specifiers.
RELATION_NAMES = [
    ("Rel", "platina.core.model.relations"),
    ("Owned", "platina.core.model.relations"),
    ("Relation", "platina.core.model.relations"),
    ("OwnedRelation", "platina.core.model.relations"),
    ("RelColumn", "platina.core.model.relations"),
    ("many_to_one", "platina.core.model.specifiers"),
    ("one_to_many", "platina.core.model.specifiers"),
    ("owns_many", "platina.core.model.specifiers"),
]

# #9 part E3: table constraints and invariants. ``Ordering`` stays internal.
CONSTRAINT_NAMES = [
    ("Check", "platina.core.model.constraints"),
    ("Index", "platina.core.model.constraints"),
    ("invariant", "platina.core.model.constraints"),
]

# #11: how to find a row.
REPOSITORY_NAMES = [
    ("Finder", "platina.core.model.repository"),
    ("Repository", "platina.core.model.repository"),
]

# #13: the write verbs, steps and what they give.
CHANGE_NAMES = [
    ("Changes", "platina.core.changes.changes"),
    ("StepResult", "platina.core.changes.changes"),
    ("RowSet", "platina.core.changes.types"),
    ("SetOp", "platina.core.changes.types"),
    ("chain", "platina.core.changes.chain"),
    ("emit", "platina.core.changes.writes"),
    ("insert", "platina.core.changes.writes"),
    ("step", "platina.core.model.steps"),
]

# #14: load declarations.
LOAD_NAMES = [
    ("Load", "platina.core.model.loads"),
    ("Profile", "platina.core.model.loads"),
]

# #94: use cases, their options and what the runner fills.
USECASE_NAMES = [
    ("INJECTED", "platina.core.plan.injected"),
    ("REPEATABLE_READ", "platina.core.plan.options"),
    ("SERIALIZABLE", "platina.core.plan.options"),
    ("Bound", "platina.core.changes.bound"),
    ("Isolation", "platina.core.plan.options"),
    ("Now", "platina.core.plan.injected"),
    ("Retry", "platina.core.plan.options"),
    ("Usecase", "platina.core.model.usecases"),
    ("usecase", "platina.core.model.usecases"),
]

# #23: projections.
PROJECTION_NAMES = [
    ("Ops", "platina.core.model.projections"),
    ("Projection", "platina.core.model.projections"),
    ("projection", "platina.core.model.projections"),
]

# #21: the app and what its runs return.
APP_NAMES = [
    ("App", "platina.app.application"),
    ("Attempt", "platina.core.engine.journal"),
    ("ConsumerObserver", "platina.app.observe"),
    ("ConsumerReport", "platina.app.observe"),
    ("Observer", "platina.app.observe"),
    ("Reader", "platina.app.reading"),
    ("SyncReader", "platina.app.reading"),
    ("dto", "platina.core.model.dto"),
    ("Query", "platina.core.model.queries"),
    ("Select", "platina.core.model.queries"),
    ("count", "platina.core.model.queries"),
    ("query", "platina.core.model.queries"),
    ("raw", "platina.core.model.queries"),
    ("select", "platina.core.model.queries"),
    ("RunReport", "platina.app.observe"),
    ("ConsistencyToken", "platina.core.engine.result"),
    ("Pool", "platina.app.config"),
    ("RunResult", "platina.core.engine.result"),
    ("SealedRegistry", "platina.app.registry"),
    ("TxDefaults", "platina.app.config"),
]

PROCESS_NAMES = [
    ("DomainError", "platina.core.plan.retrying"),
    ("JobObserver", "platina.app.observe"),
    ("JobReport", "platina.app.observe"),
    ("Process", "platina.core.model.processes"),
    ("ProcessContext", "platina.core.plan.processes"),
    ("RetryLater", "platina.core.plan.retrying"),
    ("process", "platina.core.model.processes"),
    ("then", "platina.core.changes.writes"),
]


@pytest.mark.parametrize(
    ("name", "module"),
    FIELD_NAMES
    + DECLARATION_NAMES
    + RELATION_NAMES
    + CONSTRAINT_NAMES
    + REPOSITORY_NAMES
    + CHANGE_NAMES
    + USECASE_NAMES
    + LOAD_NAMES
    + APP_NAMES
    + PROJECTION_NAMES
    + PROCESS_NAMES,
)
def test_platina_public_name_is_the_core_object(name, module):
    # given
    defining = importlib.import_module(module)
    # when
    exported = getattr(platina, name)
    # then
    assert exported is getattr(defining, name)


def test_platina_all_lists_exactly_the_exceptions_and_the_declaration_names():
    # given
    declared = (
        set(dict(FIELD_NAMES))
        | set(dict(DECLARATION_NAMES))
        | set(dict(RELATION_NAMES))
        | set(dict(CONSTRAINT_NAMES))
        | set(dict(REPOSITORY_NAMES))
        | set(dict(CHANGE_NAMES))
        | set(dict(USECASE_NAMES))
        | set(dict(LOAD_NAMES))
        | set(dict(APP_NAMES))
        | set(dict(PROJECTION_NAMES))
        | set(dict(PROCESS_NAMES))
    )
    # when
    public = set(platina.__all__)
    # then
    assert public == set(EXCEPTION_NAMES) | declared


def test_platina_does_not_export_ordering():
    # when
    exported = vars(platina)
    # then
    assert "Ordering" not in exported
