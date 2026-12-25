"""The query path: ``select(...)``, ``raw(...)`` and ``@query`` describe a query; ``app.query`` runs
it (design 4.3, 4.9).

A description is a value. Its rows are instances of a ``@dto`` class, which has no ``.set``, so
nothing read here is written back. What the types cannot see is checked when the description is
complete: at the return of a ``@query`` method, or when it is run.
"""

import functools
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from string.templatelib import Interpolation, Template
from typing import Any, Final, Never, TypeIs, TypeVar, cast

from platina.core.errors import UsageError
from platina.core.expr.nodes import (
    Aggregate,
    And,
    Compare,
    InValues,
    IsNull,
    Node,
    Not,
    Or,
    Param,
    conjunction,
)
from platina.core.expr.operand import Expr
from platina.core.expr.ordering import Ordering
from platina.core.expr.pred import Pred
from platina.core.expr.refs import ColumnRef, RelationRef
from platina.core.expr.selects import Join, SelectColumns
from platina.core.model.annotations import id_target
from platina.core.model.checks import declared_type
from platina.core.model.dto import field_type, row_shape
from platina.core.model.fields import Column, column_ref, is_column, is_embedded
from platina.core.model.layout import layout_of
from platina.core.model.messages import field_label, relation_label, type_name
from platina.core.model.relations import Relation, RelationAccess, RelColumn, joined_class
from platina.core.plan.queries import RawSelect, RawValue, RowShape
from platina.core.schema import mapping
from platina.core.schema.types import is_entity_class

_O_co = TypeVar("_O_co", covariant=True)

_CONDITION: Final = "a predicate, such as `Order.user_id == user_id`"


@dataclass(frozen=True, slots=True)
class Query[R]:
    """A query whose rows are ``R``: what ``raw`` and a generated function return, and the base of
    :class:`Select`. ``app.query(...)`` gives them as a ``list[R]``."""

    dto: type[R]
    name: str
    """What an error calls it: the ``@query`` method, or the class of its rows."""

    def __platina_query__(self) -> tuple[RowShape, Node]:
        """The class of the rows and the statement, checked."""
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class _Raw[R](Query[R]):
    node: RawSelect

    def __platina_query__(self) -> tuple[RowShape, Node]:
        return row_shape(self.dto), self.node


@dataclass(frozen=True, slots=True, init=False)
class Count(Expr[_O_co]):
    """``count(Item.id)``, for a column of ``select(...)``."""

    node: Aggregate

    def __init__(self, never: Never, /) -> None:
        """Typed with ``Never`` so that ``Count(...)`` is a type error, like ``Op(...)``."""
        raise TypeError("Count has no public constructor; count(...) builds one")


def count[O](column: Column[O, Any], /) -> Count[O]:
    """How many rows of a group have a value in ``column``: 0 for a row that an outer join found
    nothing for."""
    made: Count[O] = object.__new__(cast("type[Count[O]]", Count))
    object.__setattr__(made, "node", Aggregate("count", _column(column, "count(...)")))
    return made


@dataclass(frozen=True, slots=True)
class _Parts:
    """What a ``select(...)`` was given so far."""

    columns: tuple[tuple[str, ColumnRef | Aggregate], ...]
    joins: tuple[tuple[RelationRef, bool], ...] = ()
    where: tuple[Node, ...] = ()
    group_by: tuple[ColumnRef, ...] = ()
    order_by: tuple[tuple[ColumnRef, bool], ...] = ()
    limit: int | None = None


@dataclass(frozen=True, slots=True)
class Select[R](Query[R]):
    """``select(...)`` and what was added to it; every method gives a new one."""

    _parts: _Parts

    def join(
        self, relation: Relation[Any, Any] | RelColumn[Any, Any], /, *, outer: bool = False
    ) -> Select[R]:
        """The rows ``relation`` gives, beside the row that has them. ``outer=True`` keeps a row
        that has none."""
        if not _is_relation(relation):
            raise _usage(
                self, f"join(...) takes a relation, not {_named(relation)}", "`.join(Order.items)`"
            )
        return self._with(joins=(*self._parts.joins, (relation.__platina_ref__, outer)))

    def where(self, pred: Pred[object], /, *preds: Pred[object]) -> Select[R]:
        """Only the rows for which every predicate is true."""
        for one in (pred, *preds):
            if not _is_pred(one):
                raise _usage(
                    self, f"where(...) takes predicates, not {_named(one)}", f"pass {_CONDITION}"
                )
        return self._with(where=(*self._parts.where, *(one.node for one in (pred, *preds))))

    def group_by(self, column: Column[object, Any], /, *columns: Column[object, Any]) -> Select[R]:
        """One row per combination of the columns; the primary key of an entity stands for all of
        its columns."""
        added = tuple(_column(one, "group_by(...)") for one in (column, *columns))
        return self._with(group_by=(*self._parts.group_by, *added))

    def order_by(
        self,
        column: Column[object, Any] | Ordering[object],
        /,
        *columns: Column[object, Any] | Ordering[object],
    ) -> Select[R]:
        """The order of the rows; a later call adds columns."""
        added = tuple(
            (one.ref, one.descending)
            if isinstance(one, Ordering)
            else (_column(one, "order_by(...)"), False)
            for one in (column, *columns)
        )
        return self._with(order_by=(*self._parts.order_by, *added))

    def limit(self, rows: int, /) -> Select[R]:
        """At most ``rows`` rows."""
        given: object = rows
        if type(given) is not int or given < 0:
            raise _usage(
                self, f"limit({given!r}) is not a number of rows", "pass an int of at least 0"
            )
        return self._with(limit=rows)

    def __platina_query__(self) -> tuple[RowShape, Node]:
        return _Build(self.name, self._parts, row_shape(self.dto)).checked()

    def _with(self, **changed: Any) -> Select[R]:
        return replace(self, _parts=replace(self._parts, **changed))


def select[R](dto: type[R], /, **columns: Expr[object]) -> Select[R]:
    """The query that fills each field of the ``@dto`` class ``dto`` from the column given for it
    (``select(OrderSummary, id=Order.id, item_count=count(Item.id))``). It reads the entity its
    columns belong to; ``.join(...)`` adds others."""
    taken = tuple(
        (name, given.node if isinstance(given, Count) else _column(given, f"select({name}=...)"))
        for name, given in columns.items()
    )
    return Select(dto, _name_of(dto), _Parts(taken))


def raw[R](dto: type[R], statement: Template, /) -> Query[R]:
    """A query in SQL: ``raw(OrderSummary, t"SELECT ... WHERE user_id = {uid}")``. Each ``{value}``
    is bound as a parameter, never put into the text. The columns of the result are checked
    against the fields of ``dto`` when it runs."""
    if not _is_template(statement):
        raise UsageError(
            f"raw(...) takes a t-string, not {_named(statement)}",
            hint='write `raw(OrderSummary, t"SELECT ... WHERE user_id = {uid}")`: a t-string '
            "keeps the values apart from the text",
        )
    values = tuple(_raw_value(one) for one in statement.interpolations)
    return _Raw(dto, _name_of(dto), RawSelect(statement.strings, values))


def query[**P, Q: Query[Any]](method: Callable[P, Q], /) -> Callable[P, Q]:
    """A method of a Repository that describes a query (design 4.3). Its description is checked
    when it returns, and errors name the method."""
    name = f"{method.__module__}.{method.__qualname__}"

    @functools.wraps(method)
    def described(*args: P.args, **kwargs: P.kwargs) -> Q:
        made = method(*args, **kwargs)
        if not _is_query(made):
            raise UsageError(
                f"{name} returned {type(made).__qualname__}, not a query",
                usecase=name,
                hint="return `select(...)` or `raw(...)`",
            )
        named = replace(made, name=name)
        named.__platina_query__()
        return named

    setattr(described, _MARKER, True)
    return described


_MARKER: Final = "__platina_query_method__"


def is_query_method(member: object, /) -> TypeIs[Callable[..., object]]:
    return getattr(member, _MARKER, False) is True


# --------------------------------------------------------------------------- a select, checked


class _Build:
    """The rules a ``select(...)`` has to follow as a whole."""

    def __init__(self, name: str, given: _Parts, shape: RowShape) -> None:
        self._given = given
        self._shape = shape
        self._name = name

    def checked(self) -> tuple[RowShape, Node]:
        given = self._given
        self._check_names()
        root, joins = self._sources()
        outer = {join.target for join in joins if join.outer}
        for name, one in given.columns:
            self._check_field(name, one, outer)
        self._check_groups()
        where = conjunction(given.where)
        for ref in _refs(where):
            self._require(ref, {root, *(join.target for join in joins)})
        node = SelectColumns(
            columns=given.columns,
            root=root,
            joins=joins,
            where=where,
            group_by=given.group_by,
            order_by=given.order_by,
            limit=None if given.limit is None else Param(given.limit),
        )
        return self._shape, node

    def _check_names(self) -> None:
        given = [name for name, _ in self._given.columns]
        wanted = [one.name for one in self._shape.fields]
        cls = self._shape.cls.__qualname__
        missing = [name for name in wanted if name not in given]
        if missing:
            raise self._error(
                f"select({cls}, ...) has no column for {', '.join(missing)}",
                f"pass `{missing[0]}=` a column",
            )
        unknown = [name for name in given if name not in wanted]
        if unknown:
            raise self._error(
                f"{cls} has no field {', '.join(unknown)}", "add the field, or leave the column out"
            )

    def _sources(self) -> tuple[type[object], tuple[Join, ...]]:
        """The entity the query starts from, and its joins: each from an entity that is there."""
        given = self._given
        refs = [
            *(one.ref if isinstance(one, Aggregate) else one for _, one in given.columns),
            *given.group_by,
            *(ref for ref, _ in given.order_by),
        ]
        root = given.joins[0][0].owner if given.joins else refs[0].owner
        there = {root}
        joins: list[Join] = []
        for ref, outer in given.joins:
            label = relation_label(ref)
            if ref.owner not in there:
                raise self._error(
                    f"join({label}) starts from {ref.owner.__qualname__}, which the query does not "
                    "read yet",
                    f"join {ref.owner.__qualname__} first",
                )
            target = joined_class(ref)
            if target in there:
                raise self._error(
                    f"join({label}) reads {target.__qualname__} a second time",
                    "a query reads an entity once; write one that needs it twice in SQL, with "
                    "`platina gen` or raw(...)",
                )
            there.add(target)
            joins.append(Join(ref, target, outer))
        for one in refs:
            self._require(one, there)
        return root, tuple(joins)

    def _require(self, ref: ColumnRef, there: set[type[object]]) -> None:
        if ref.owner not in there:
            names = ", ".join(sorted(cls.__qualname__ for cls in there))
            raise self._error(
                f"{field_label(ref)} is not a column of what the query reads ({names})",
                f"join {ref.owner.__qualname__} (`.join(...)` takes a relation)",
            )

    def _check_field(
        self, name: str, given: ColumnRef | Aggregate, outer: set[type[object]]
    ) -> None:
        wanted = next(one for one in self._shape.fields if one.name == name)
        label = f"{self._shape.cls.__qualname__}.{name}"
        if isinstance(given, Aggregate):
            if wanted.type.kind != "bigint":
                raise self._error(
                    f"{label} is no int, and count(...) gives one", "declare it `int`"
                )
            return
        declared = declared_type(given, operation=f"select({name}=...)")
        column = mapping.value_class(declared)
        of_field = field_type(self._shape.cls, name)
        if mapping.value_class(of_field) is not column or (
            (target := id_target(of_field)) is not None and id_target(declared) is not target
        ):
            raise self._error(
                f"{label} is {type_name(of_field)}, and {field_label(given)} is "
                f"{type_name(declared)}",
                "give the field the type of its column",
            )
        nullable = mapping.without_none(declared)[1]
        if (nullable or given.owner in outer) and not wanted.nullable:
            why = "is nullable" if nullable else "is NULL where the outer join finds no row"
            raise self._error(
                f"{label} takes no None, and {field_label(given)} {why}", "declare it `T | None`"
            )

    def _check_groups(self) -> None:
        """What PostgreSQL asks of a grouped query, said before it runs."""
        given = self._given
        plain = [one for _, one in given.columns if isinstance(one, ColumnRef)]
        if not given.group_by and len(plain) == len(given.columns):
            return
        whole = {ref.owner for ref in given.group_by if _is_key(ref)}
        for ref in (*plain, *(ref for ref, _ in given.order_by)):
            if ref not in given.group_by and ref.owner not in whole:
                raise self._error(
                    f"{field_label(ref)} has several values in a group",
                    f"add it to group_by(...), or the primary key of {ref.owner.__qualname__}",
                )

    def _error(self, message: str, hint: str) -> UsageError:
        return UsageError(message, usecase=self._name, hint=hint)


def _is_key(ref: ColumnRef) -> bool:
    layout = layout_of(ref.owner)
    return ref.part is None and layout.names[layout.key] == ref.name


def _refs(node: Node) -> list[ColumnRef]:
    """The columns a condition reads."""
    match node:
        case And(parts) | Or(parts):
            return [ref for part in parts for ref in _refs(part)]
        case Not(part):
            return _refs(part)
        case Compare(_, left, right):
            return [left, right] if isinstance(right, ColumnRef) else [left]
        case IsNull(ref) | InValues(ref):
            return [ref]
        case _:
            raise TypeError(f"{type(node).__qualname__} is not a condition of a query")


# --------------------------------------------------------------------------- what was given


def _raw_value(given: Interpolation[Any]) -> RawValue:
    if given.conversion is not None or given.format_spec:
        raise UsageError(
            f"raw(...) takes values as they are, and {{{given.expression}}} is formatted",
            hint="a value becomes a parameter, not text: format the result, or do it in SQL",
        )
    value: object = given.value
    if value is None:
        return RawValue(None, False, Param(None))
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return RawValue(_kind_of(value, given.expression), False, Param(value))
    items = list(cast("Sequence[object]", value))
    kinds: set[mapping.ColumnKind] = {_kind_of(one, given.expression) for one in items}
    if len(kinds) > 1:
        raise UsageError(
            f"raw(...): the values of {{{given.expression}}} have several types",
            hint="a list becomes an array of one type (`WHERE id = ANY({ids})`)",
        )
    return RawValue(kinds.pop() if kinds else None, True, Param(items))


def _kind_of(value: object, expression: str) -> mapping.ColumnKind:
    cls = mapping.value_class(type(value))
    kind = mapping.column_type(type(value))
    if cls is None or kind is None:
        raise UsageError(
            f"raw(...) cannot bind {{{expression}}}: {type(value).__qualname__} is not a type of a "
            "column",
            hint="a table or column name cannot be a value: write it in the text"
            if isinstance(value, Template)
            else "pass a scalar, an ID, a member of a str enum, or a list of them",
        )
    if not mapping.accepts(cls, value):
        raise UsageError(
            f"raw(...): {{{expression}}} {mapping.mismatch_message(cls, value)}",
            hint=mapping.mismatch_hint(cls, value),
        )
    return kind.kind


def _column(given: object, place: str) -> ColumnRef:
    """The column of an entity that ``place`` was given."""
    if not is_column(given):
        raise UsageError(
            f"{place} takes a column, not {_named(given)}",
            hint="pass a class access (`Order.number`), or `count(Item.id)` for a field of select(...)",
        )
    ref = column_ref(given)
    if not is_entity_class(ref.owner):
        raise UsageError(
            f"{place} takes a column of an entity, and {field_label(ref)} is a field of "
            f"{ref.owner.__qualname__}",
            hint="reach it from the entity: `Order.total.path(Money.amount)`",
        )
    if is_embedded(ref):
        raise UsageError(
            f"{place} takes one column, and {field_label(ref)} is a whole embedded value",
            entity=ref.owner,
            field=ref.name,
            hint=f"take a part: `{field_label(ref)}.path(...)`",
        )
    return ref


# These take ``object`` on purpose: they guard callers the types did not stop.
def _is_relation(value: object) -> TypeIs[Relation[Any, Any] | RelColumn[Any, Any]]:
    return isinstance(value, RelationAccess)


def _is_pred(value: object) -> TypeIs[Pred[Any]]:
    return isinstance(value, Pred)


def _is_template(value: object) -> TypeIs[Template]:
    return isinstance(value, Template)


def _is_query(value: object) -> TypeIs[Query[Any]]:
    return isinstance(value, Query)


def _is_dto_class(value: object) -> TypeIs[type[object]]:
    return isinstance(value, type)


def _name_of(dto: object) -> str:
    if not _is_dto_class(dto):
        raise UsageError(
            f"a query takes the class of its rows first, not {type(dto).__qualname__}",
            hint="`select(OrderSummary, id=Order.id)`, where OrderSummary is a @dto class",
        )
    return f"{dto.__module__}.{dto.__qualname__}"


def _named(value: object) -> str:
    return type(value).__qualname__


def _usage(given: Select[Any], message: str, hint: str) -> UsageError:
    return UsageError(message, usecase=given.name, hint=hint)
