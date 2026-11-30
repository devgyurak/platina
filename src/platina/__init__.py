"""Platina: an ORM whose domain code never touches the database.

Public so far: the exception hierarchy (design section 10.12, ADR-0006) and the declarations of
#9 - ``Entity``, ``@event``, ``@value``, ``Col`` / ``Column``, ``Id``, the column field
specifiers, and the relations ``Rel`` / ``Owned`` with their class access and specifiers (design
section 4.2, ADR-0003, ADR-0004, ADR-0010). The rest of the surface (``App``, ``usecase``,
``Load``, ...) is sketched in docs/design/design.md section 4 and lands item by item
through the feature loop.
"""

from platina.core.errors import (
    ChainClosed,
    CheckViolation,
    CommitCycle,
    ConcurrencyError,
    ConflictingWrites,
    DatabaseError,
    ForeignKeyViolation,
    IntraUsecaseConflict,
    ModuleBoundaryError,
    MovedSnapshotAccess,
    NotFound,
    PlatinaError,
    RelationNotLoaded,
    RetryExhausted,
    SealError,
    SourceLocation,
    UniqueViolation,
    UnloadedReference,
    UsageError,
    VersionMismatch,
)
from platina.core.expr.nodes import server_now
from platina.core.model.entity import Entity
from platina.core.model.event import event
from platina.core.model.fields import Col, Column
from platina.core.model.relations import Owned, OwnedRelation, Rel, Relation, RelColumn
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
from platina.core.model.value import value
from platina.core.schema.types import Id

__all__ = [
    "ChainClosed",
    "CheckViolation",
    "Col",
    "Column",
    "CommitCycle",
    "ConcurrencyError",
    "ConflictingWrites",
    "DatabaseError",
    "Entity",
    "ForeignKeyViolation",
    "Id",
    "IntraUsecaseConflict",
    "ModuleBoundaryError",
    "MovedSnapshotAccess",
    "NotFound",
    "Owned",
    "OwnedRelation",
    "PlatinaError",
    "Rel",
    "RelColumn",
    "Relation",
    "RelationNotLoaded",
    "RetryExhausted",
    "SealError",
    "SourceLocation",
    "UniqueViolation",
    "UnloadedReference",
    "UsageError",
    "VersionMismatch",
    "column",
    "embedded",
    "event",
    "fk",
    "many_to_one",
    "one_to_many",
    "owns_many",
    "parent_fk",
    "pk",
    "server_now",
    "value",
    "version_column",
]
