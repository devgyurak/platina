"""How an entity instance behaves: construction, reads, equality, hash and ``repr`` (design 10.8).

Every read asks :func:`row_of` for the row behind the instance, which is where the states part:
a new or loaded row is read, a chain view gives its latest row, a ref is an ``UnloadedReference``
and a snapshot that ``chain`` moved a ``MovedSnapshotAccess``. A read never loads anything.

These members are set on ``Entity`` after its body (``entity``): a type checker must not see them
(spike 0010 E).
"""

from collections.abc import Callable
from typing import Any, Never

from platina.core.errors import (
    MovedSnapshotAccess,
    RelationNotLoaded,
    UnloadedReference,
    UsageError,
)
from platina.core.model import declare
from platina.core.model.constraints import SERVER_DEFAULT_RULE
from platina.core.model.fields import FieldSpec, immutable_field
from platina.core.model.layout import Layout, layout_of
from platina.core.model.messages import field_label
from platina.core.schema.types import ENTITY_MARKER
from platina.core.snapshot.created import note_created
from platina.core.snapshot.frames import caller_location
from platina.core.snapshot.ids import active_source
from platina.core.snapshot.moves import is_moved
from platina.core.snapshot.storage import (
    OUTDATED,
    STATE,
    UNSET,
    Hidden,
    LoadedRow,
    NewRow,
    RefRow,
    ViewRow,
    read,
    state_of,
)


def row_of(instance: object, action: str, /, *, field: str | None = None) -> NewRow | LoadedRow:
    """The row behind ``instance``; ``action`` says what was done, for the error of a ref or a
    moved snapshot ("Order.total was read")."""
    cls = type(instance)
    name = cls.__name__.lower()
    if is_moved(instance):
        raise MovedSnapshotAccess(
            f"{action} on a snapshot of {cls.__qualname__} that chain moved",
            entity=cls,
            field=field,
            hint=f"use the {name} returned by chain, or c.original({name}) if you need the value "
            "before the change",
        )
    state = state_of(instance)
    if isinstance(state, RefRow):
        raise UnloadedReference(
            f"{action} on {_ref_label(state)}. A ref is only a load request",
            entity=cls,
            field=field,
            hint=f"take the {cls.__qualname__} as a use case parameter so it is loaded",
        )
    return state.cell.row if isinstance(state, ViewRow) else state


def _ref_label(state: RefRow) -> str:
    """How a ref was made, without its value (a message is logged; a key may be personal data)."""
    cls = state.column.owner
    layout = layout_of(cls)
    if state.column.part is None and state.column.name == layout.names[layout.key]:
        return f"{cls.__qualname__}.ref(...)"
    return f"a Finder ref of {field_label(state.column)}"


# --------------------------------------------------------------------------- reads


def column_reader(cls: type[object], index: int, layout: Layout) -> Callable[[object, str], object]:
    """How ``Col`` reads the column at ``index`` from an instance of ``cls``."""
    spec = layout.specs[index]

    def read_column(instance: object, name: str) -> object:
        row = row_of(instance, f"{cls.__qualname__}.{name} was read", field=name)
        stored = read(row, index)
        if isinstance(stored, Hidden):
            raise _hidden(cls, name, stored, _hidden_hint(cls, name, spec))
        if stored is not UNSET:
            return stored
        loaded = isinstance(row, LoadedRow) and row.stub is not None
        raise UsageError(
            f"{cls.__qualname__}.{name} was not given to {cls.__qualname__}.stub(...)"
            if loaded
            else f"{cls.__qualname__}.{name} has no value yet",
            entity=cls,
            field=name,
            hint=_stub_hint(cls, name, spec) if loaded else _unset_hint(cls, spec),
        )

    return read_column


def relation_reader(cls: type[object]) -> Callable[[object, str], object]:
    """How ``Rel`` / ``Owned`` read a relation from an instance of ``cls``."""

    def read_relation(instance: object, name: str) -> object:
        label = f"{cls.__qualname__}.{name}"
        row = row_of(instance, f"{label} was read", field=name)
        if isinstance(row, NewRow):
            raise UsageError(
                f"{label} was read on a new {cls.__qualname__}, which has no loaded relations",
                entity=cls,
                field=name,
                hint="keep the objects you built: a new row's owned children are the arguments of "
                "insert(...), and its relations can be read once it is loaded",
            )
        hidden = row.relations.get(name)
        if isinstance(hidden, Hidden):
            hint = "check a rule over several rows in the use case that writes them"
            raise _hidden(cls, name, hidden, hint)
        if name in row.relations and row.relations[name] is not OUTDATED:
            return row.relations[name]
        if name in row.relations:
            raise UsageError(
                f"{label} was read after an earlier step of the chain changed which rows it has",
                entity=cls,
                field=name,
                hint="read it before that step, or pass on the objects the step wrote",
            )
        raise RelationNotLoaded(
            f"{label} is not loaded",
            entity=cls,
            field=name,
            location=caller_location(3),
            hint=f"add {label} to the parameter's load declaration (`Load({label})` or a "
            f"Profile); in a test, pass it to {cls.__qualname__}.stub({name}=...)",
        )

    return read_relation


def _hidden(cls: type[object], name: str, hidden: Hidden, hint: str) -> UsageError:
    """A read that would leave a hole: the invariant would not run when ``name`` is written."""
    return UsageError(
        f"{cls.__qualname__}.{name} was read in the @invariant {hidden.invariant}, which sees only "
        "the columns its fields= names",
        usecase=hidden.usecase,
        entity=cls,
        field=name,
        location=hidden.location,
        details=(("Step", hidden.step),),
        hint=hint,
    )


def _hidden_hint(cls: type[object], name: str, spec: FieldSpec) -> str:
    if spec.kind == "version":
        return "the engine writes the version: an invariant cannot depend on it"
    if spec.kind == "pk":
        return "the database makes the key: a new row has none when the invariant runs"
    if spec.server_default is not None:
        return SERVER_DEFAULT_RULE
    return (
        f"add {cls.__qualname__}.{name} to `@invariant(fields=lambda: (...))`: the invariant runs "
        "when a field it names is written"
    )


def _stub_hint(cls: type[object], name: str, spec: FieldSpec) -> str:
    if spec.kind == "parent_fk":
        return (
            f"put the {cls.__qualname__} into the stub of its parent, which sets the key, or pass "
            f"it: `{cls.__qualname__}.stub({name}=...)`"
        )
    return f"a stub invents no values: pass it, `{cls.__qualname__}.stub({name}=...)`"


def _unset_hint(cls: type[object], spec: FieldSpec) -> str:
    if spec.kind == "pk":
        return (
            "an identity key exists only after commit: read it from the commit result "
            f"(`result.created({cls.__qualname__})`)"
        )
    if spec.kind == "version":
        return "the version is set when the row is inserted: read it from a loaded row"
    if spec.kind == "parent_fk":
        return (
            f"the parent sets it when the child is added: use the parent's id ({_parent_of(spec)})"
        )
    return "the database fills a server default on insert: read it from a loaded row"


def _parent_of(spec: FieldSpec) -> str:
    """The parent's id for a hint, e.g. ``order.id``; never raises (an error path calls it)."""
    try:
        target = spec.target() if spec.target is not None else None
    except Exception:  # a user lambda on an error path: fall back, never raise
        return "the parent's `id`"
    return f"{target.__name__.lower()}.id" if isinstance(target, type) else "the parent's `id`"


# --------------------------------------------------------------------------- members


def _init(self: object, /, *args: object, **kwargs: object) -> None:
    cls = type(self)
    layout = layout_of(cls)
    try:
        state_of(self)
    except AttributeError:
        pass
    else:
        raise UsageError(
            f"{cls.__qualname__}.__init__ was called on an entity that is already built",
            entity=cls,
            hint=f"build a new {cls.__qualname__}(...) instead",
        )
    if layout.specs[layout.key].generated == "projection":
        raise UsageError(
            f"{cls.__qualname__}(...) was called, and only a projection adds rows to a read model",
            entity=cls,
            hint=f"emit the event that a projection into {cls.__qualname__} is on; in a test, use "
            f"`{cls.__name__}.stub(...)`",
        )
    arguments = declare.bind(cls, layout.signature, args, kwargs)
    source = active_source()
    if source is None:
        name = cls.__qualname__
        raise UsageError(  # ADR-0002 Decision 4's message, word for word
            f"`{name}(...)` needs an active ID source: call it inside a use case or step, or use "
            f"`{name}.stub()` in tests",
            entity=cls,
        )
    values = tuple(
        arguments[name]
        if name in layout.parameters
        else source()
        if spec.kind == "pk" and spec.generated == "uuid7"
        else UNSET
        for name, spec in zip(layout.names, layout.specs, strict=True)
    )
    object.__setattr__(self, STATE, NewRow(values))
    note_created(self)


def _eq(self: object, other: object, /) -> object:  # bool, or NotImplemented
    cls = type(self)
    values = row_of(self, f"{cls.__qualname__} was compared with ==").values
    if type(other) is not cls:
        return NotImplemented
    return values == row_of(other, f"{cls.__qualname__} was compared with ==").values


def _hash(self: object, /) -> int:
    cls = type(self)
    layout = layout_of(cls)
    row = row_of(self, f"{cls.__qualname__} was hashed")
    key = read(row, layout.key)
    if key is UNSET:
        loaded = isinstance(row, LoadedRow) and row.stub is not None
        name = layout.names[layout.key]
        raise UsageError(
            f"{cls.__qualname__} has no key yet, so it cannot be hashed",
            entity=cls,
            field=name,
            hint=_stub_hint(cls, name, layout.specs[layout.key])
            if loaded
            else "an identity key exists only after commit: identify a new row by the object "
            "itself, not by a set or a dict key",
        )
    return hash((cls, key))


def _repr(self: object, /) -> str:
    """Never raises: a ref shows its request, a moved snapshot its own values."""
    cls = type(self)
    layout = layout_of(cls)
    state = state_of(self)
    if isinstance(state, RefRow):
        version = state.expected_version
        expected = "" if version is None else f", expected_version={version}"
        return f"<{cls.__qualname__} ref: {_path(state)}={state.value!r}{expected}>"
    row = state.cell.row if isinstance(state, ViewRow) else state
    shown = ", ".join(
        f"{name}={value!r}" for name, value in zip(layout.names, row.values, strict=True)
    )
    return f"{cls.__qualname__}({shown})"


def _path(state: RefRow) -> str:
    column = state.column
    return column.name if column.part is None else f"{column.name}.{column.part.name}"


def _setattr(self: object, name: str, value: object, /) -> Never:
    raise immutable_field(type(self), name)


def _delattr(self: object, name: str, /) -> Never:
    raise immutable_field(type(self), name, verb="deleted")


def _not_copied(self: object, /, *args: object, **changes: object) -> Never:
    cls = type(self)
    raise UsageError(
        f"{cls.__qualname__} is an entity: entities are identified by identity and are not "
        "copied or pickled",
        entity=cls,
        hint=f"use the same object, or build a new {cls.__qualname__}(...); a changed row is "
        "a .set(...)",
    )


def install_members(base: type[Any], /) -> None:
    """Set the members a type checker must not see on ``Entity``."""
    members: dict[str, object] = {
        "__init__": _init,
        "__eq__": _eq,
        "__hash__": _hash,
        "__repr__": _repr,
        "__setattr__": _setattr,
        "__delattr__": _delattr,
        "__copy__": _not_copied,
        "__deepcopy__": _not_copied,
        "__reduce__": _not_copied,  # pickle's default __reduce_ex__ calls it
        "__replace__": _not_copied,  # copy.replace
        ENTITY_MARKER: True,
    }
    for name, member in members.items():
        setattr(base, name, member)
