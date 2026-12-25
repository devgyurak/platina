"""Platina: an ORM whose domain code never touches the database.

Public so far: the exception hierarchy (design section 10.12, ADR-0006) and the declarations of
#9 - ``Entity``, ``@event``, ``@value``, ``Col`` / ``Column``, ``Id``, the column field
specifiers, the relations ``Rel`` / ``Owned`` with their class access and specifiers, and the
constraints ``Check``, ``Index`` and ``@invariant`` (design section 4.2, ADR-0003, ADR-0004,
ADR-0010) - and #13's changes: ``insert``, ``emit``, ``Changes``, ``@step`` and ``chain`` (design
sections 4.4 and 4.6) - and #94's use cases: ``@usecase`` with its options, ``bind``, ``Now`` and
``INJECTED`` (design section 4.5) - and #14's load declarations ``Load`` and ``Profile`` (design
section 4.7) - and #21's ``App`` - and #23's ``@projection`` with ``Observer`` (design sections
4.10 and 10.10), with #31's ``mode="async"`` and ``app.work`` - and #24's query path: ``@dto``,
``select``, ``raw``, ``@query``, ``app.query`` (design sections 4.3 and 4.9) - and #32's
``then`` and ``@process`` with ``DomainError`` and ``RetryLater`` (design section 4.10). The rest of
the surface is sketched in docs/design/design.md section 4 and lands item by item through the
feature loop.
"""

from platina.app import (
    App,
    ConsumerObserver,
    ConsumerReport,
    JobObserver,
    JobReport,
    Observer,
    Pool,
    Reader,
    RunReport,
    SealedRegistry,
    SyncReader,
    TxDefaults,
)
from platina.core.changes.bound import Bound
from platina.core.changes.chain import chain
from platina.core.changes.changes import Changes, StepResult
from platina.core.changes.types import RowSet, SetOp
from platina.core.changes.writes import emit, insert, then
from platina.core.engine.journal import Attempt
from platina.core.engine.result import ConsistencyToken, RunResult
from platina.core.errors import (
    ChainClosed,
    CheckViolation,
    CommitCycle,
    ConcurrencyError,
    ConflictingWrites,
    ConsumerStopped,
    DatabaseError,
    ForeignKeyViolation,
    IdempotencyKeyReuse,
    IntraUsecaseConflict,
    InvariantViolation,
    ModuleBoundaryError,
    MovedSnapshotAccess,
    NotFound,
    OutcomeUnknown,
    PlatinaError,
    RelationNotLoaded,
    RetryExhausted,
    RunTimeout,
    SealError,
    SourceLocation,
    UniqueViolation,
    UnloadedReference,
    UsageError,
    VersionMismatch,
)
from platina.core.expr.nodes import server_now
from platina.core.model.constraints import Check, Index, invariant
from platina.core.model.dto import dto
from platina.core.model.entity import Entity
from platina.core.model.event import event
from platina.core.model.fields import Col, Column
from platina.core.model.loads import Load, Profile
from platina.core.model.processes import Process, process
from platina.core.model.projections import Ops, Projection, projection
from platina.core.model.queries import Query, Select, count, query, raw, select
from platina.core.model.relations import Owned, OwnedRelation, Rel, Relation, RelColumn
from platina.core.model.repository import Finder, Repository
from platina.core.model.specifiers import (
    column,
    embedded,
    fk,
    many_to_one,
    one_to_many,
    owns_many,
    parent_fk,
    pk,
    version_column,
)
from platina.core.model.steps import step
from platina.core.model.usecases import Usecase, usecase
from platina.core.model.value import value
from platina.core.plan.injected import INJECTED, Now
from platina.core.plan.options import REPEATABLE_READ, SERIALIZABLE, Isolation, Retry
from platina.core.plan.processes import ProcessContext
from platina.core.plan.retrying import DomainError, RetryLater
from platina.core.schema.types import Id

__all__ = [
    "INJECTED",
    "REPEATABLE_READ",
    "SERIALIZABLE",
    "App",
    "Attempt",
    "Bound",
    "ChainClosed",
    "Changes",
    "Check",
    "CheckViolation",
    "Col",
    "Column",
    "CommitCycle",
    "ConcurrencyError",
    "ConflictingWrites",
    "ConsistencyToken",
    "ConsumerObserver",
    "ConsumerReport",
    "ConsumerStopped",
    "DatabaseError",
    "DomainError",
    "Entity",
    "Finder",
    "ForeignKeyViolation",
    "Id",
    "IdempotencyKeyReuse",
    "Index",
    "IntraUsecaseConflict",
    "InvariantViolation",
    "Isolation",
    "JobObserver",
    "JobReport",
    "Load",
    "ModuleBoundaryError",
    "MovedSnapshotAccess",
    "NotFound",
    "Now",
    "Observer",
    "Ops",
    "OutcomeUnknown",
    "Owned",
    "OwnedRelation",
    "PlatinaError",
    "Pool",
    "Process",
    "ProcessContext",
    "Profile",
    "Projection",
    "Query",
    "Reader",
    "Rel",
    "RelColumn",
    "Relation",
    "RelationNotLoaded",
    "Repository",
    "Retry",
    "RetryExhausted",
    "RetryLater",
    "RowSet",
    "RunReport",
    "RunResult",
    "RunTimeout",
    "SealError",
    "SealedRegistry",
    "Select",
    "SetOp",
    "SourceLocation",
    "StepResult",
    "SyncReader",
    "TxDefaults",
    "UniqueViolation",
    "UnloadedReference",
    "UsageError",
    "Usecase",
    "VersionMismatch",
    "chain",
    "column",
    "count",
    "dto",
    "embedded",
    "emit",
    "event",
    "fk",
    "insert",
    "invariant",
    "many_to_one",
    "one_to_many",
    "owns_many",
    "parent_fk",
    "pk",
    "process",
    "projection",
    "query",
    "raw",
    "select",
    "server_now",
    "step",
    "then",
    "usecase",
    "value",
    "version_column",
]
