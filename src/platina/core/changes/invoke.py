"""Calling a step: what surrounds the user's function, and what is checked when it returns.

The function runs inside a scope of its own: the move marks of its chains end with it, the entities
it constructs are collected, and a call with no active ID source - a direct call in a test - gets
the fallback sequence (ADR-0002 Decision 3). A source that is active is never replaced.
"""

from collections.abc import Callable
from contextlib import nullcontext
from contextvars import ContextVar
from typing import Final

from platina.core.changes.changes import Changes, StepResult, record_of
from platina.core.changes.invariants import check_invariants
from platina.core.changes.record import inserted_objects
from platina.core.errors import UsageError
from platina.core.snapshot.created import Created, tracking
from platina.core.snapshot.ids import active_source, fallback_id, installed
from platina.core.snapshot.moves import step_scope

_USECASE: Final[ContextVar[str | None]] = ContextVar("platina_usecase", default=None)
"""The use case whose function is running, for the errors of the steps it runs."""


def call_step(
    name: str, body: Callable[[], object], /, *, usecase: str | None = None
) -> StepResult:
    """Run ``body``, the call of the step ``name``, and give its changes. ``usecase`` is the
    registry name when the step is a use case; a plain step belongs to the one that runs it."""
    source = nullcontext() if active_source() is not None else installed(fallback_id)
    usecase = usecase or _USECASE.get()
    token = _USECASE.set(usecase)
    try:
        with source, step_scope(), tracking() as created:
            returned = body()
    finally:
        _USECASE.reset(token)
    if not isinstance(returned, Changes):
        raise UsageError(
            f"{name}(...) returned {type(returned).__qualname__}, not Changes",
            usecase=usecase,
            hint=_returned_hint(returned),
        )
    _reject_forgotten(name, usecase, returned, created)
    check_invariants(name, usecase, record_of(returned))
    return StepResult(returned)


def _returned_hint(returned: object) -> str:
    if returned is None:
        return "return the changes; `Changes()` changes nothing"
    if isinstance(returned, StepResult):
        return "run the step in a chain and return `c.changes`"
    return "return the changes: `return order.set(...) + emit(...)`"


def _reject_forgotten(
    name: str, usecase: str | None, changes: Changes, created: list[Created]
) -> None:
    """A constructed entity that is not written would silently be lost (ADR-0010)."""
    inserted = {id(entity) for entity in inserted_objects(record_of(changes))}
    for made in created:
        if id(made.entity) in inserted:
            continue
        cls = type(made.entity)
        raise UsageError(
            f"{name}(...) built a {cls.__qualname__} and did not insert it",
            usecase=usecase,
            entity=cls,
            location=made.location,
            hint=f"add `insert({cls.__name__.lower()})` to the returned changes, or `.add(...)` it "
            "to the root that owns it",
        )
