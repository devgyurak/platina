"""Exception fields and constructors infer as ADR-0006 says, under pyright and mypy."""

from datetime import timedelta
from typing import Final, Literal, assert_type

from platina import (
    CheckViolation,
    DatabaseError,
    ForeignKeyViolation,
    InvariantViolation,
    ModuleBoundaryError,
    OutcomeUnknown,
    PlatinaError,
    RelationNotLoaded,
    RetryExhausted,
    RunTimeout,
    SealError,
    SourceLocation,
    UniqueViolation,
    UsageError,
)


class Order:
    pass


location = SourceLocation("shop/billing/usecases.py", 12, "pay")
assert_type(location.file, str)
assert_type(location.line, int)
assert_type(location.function, str | None)
assert_type(SourceLocation("shop/billing/entities.py", 29).function, str | None)

exc = RelationNotLoaded(
    "Order.items is not loaded.",
    usecase="pay",
    entity=Order,
    field="items",
    location=location,
    hint="add Load(Order.items)",
    details=(("Actual load declaration", "Load()"),),
)
assert_type(exc.usecase, str | None)
assert_type(exc.entity, type[object] | None)
assert_type(exc.field, str | None)
assert_type(exc.location, SourceLocation | None)
assert_type(exc.hint, str | None)
assert_type(exc.details, tuple[tuple[str, str], ...])

bare = PlatinaError("m")
assert_type(bare.location, SourceLocation | None)

usage: UsageError = RelationNotLoaded("m")
seal: SealError = ModuleBoundaryError("m", usecase="restock", entity=Order)

db = DatabaseError("connection lost", sqlstate=None)
assert_type(db.sqlstate, str | None)
# UniqueViolation and CheckViolation fix their SQLSTATE: the constructor takes none.
unique = UniqueViolation("duplicate key value")
assert_type(unique, UniqueViolation)
assert_type(unique.sqlstate, str | None)
broken: PlatinaError = InvariantViolation("m", invariant="paid", entity=Order)
assert_type(InvariantViolation("m", invariant="paid").invariant, str)
late = RunTimeout("m", budget=timedelta(seconds=2), stage="commit", sqlstate="57014")
assert_type(late.budget, timedelta)
assert_type(late.stage, Literal["load", "backoff", "commit"])
assert_type(late.sqlstate, str | None)
assert_type(OutcomeUnknown("m", run_id="run-1").run_id, str)
check: DatabaseError = CheckViolation("check constraint", entity=Order)
# On the constructed instance, not on `check`: pyright narrows `check` to CheckViolation and mypy
# keeps the declared DatabaseError, so an assert on `check` would test a different class each.
assert_type(CheckViolation("check constraint").sqlstate, str | None)
# ForeignKeyViolation has two SQLSTATEs: it takes one of them (ADR-0013).
foreign = ForeignKeyViolation("violates foreign key constraint", sqlstate="23503")
assert_type(foreign, ForeignKeyViolation)
assert_type(foreign.sqlstate, str | None)
# Every base field stays reachable through the fixed-SQLSTATE constructors.
full_db = DatabaseError("m", sqlstate="40001", usecase="pay", entity=Order, field="total", location=location, hint="h", details=(("L", "v"),))  # fmt: skip
full_unique = UniqueViolation("m", usecase="pay", entity=Order, field="number", location=location, hint="h", details=(("L", "v"),))  # fmt: skip
full_fk = ForeignKeyViolation("m", sqlstate="23001", usecase="pay", entity=Order, field="customer_id", location=location, hint="h", details=(("L", "v"),))  # fmt: skip
full_check = CheckViolation("m", usecase="pay", entity=Order, field="total", location=location, hint="h", details=(("L", "v"),))  # fmt: skip

# The entity class is an object type, not Any: what it builds is an object.
assert exc.entity is not None
assert_type(exc.entity(), object)


class AttemptsExhausted(RetryExhausted):
    """A later issue's subclass: its own typed field and constructor (ADR-0006, decision 2)."""

    def __init__(self, *, attempts: int) -> None:
        super().__init__(f"gave up after {attempts} attempts")
        self.attempts: Final = attempts


assert_type(AttemptsExhausted(attempts=4).attempts, int)
assert_type(AttemptsExhausted(attempts=4).usecase, str | None)
