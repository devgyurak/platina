"""Seal's checks of an entity's column fields (#9 part E2: F1, F1b, F3, F4, F6, F7).

Each violation is a ``SealError`` with ``entity=`` the declaring class, ``field=`` the field name
and a hint; the message is pinned by a fragment. Rules:
- F1: a declared type with no column type (``mapping.column_type`` is ``None`` and it is not a
  ``@value``) - "has no column type", hint ``mapping.no_column_type_hint`` (the enum hint for an
  enum whose member values are not all ``str``); F1b: ``column(enum_as="native")`` names
  "native" and #25.
- F3: an ``embedded()`` field of a nullable type - "nullable embedded".
- F4: ``embedded()`` on a type that is not a ``@value``; a ``@value`` type declared with
  ``column()`` or bare, whose hint names ``embedded(prefix=...)``.
- F1 never calls ``repr`` on ``Annotated`` metadata (user data): the message writes
  ``Annotated[bytes, ...]``.
- F6: ``column(length=...)`` on a type that is not ``str``, or a ``length`` that is not an
  ``int`` (a ``bool`` is not) from 1 to 10485760 - "varchar(n) takes an int from 1 to 10485760"
  (PostgreSQL 18.6's bounds); ``column(enum_as=...)`` on a type that is not an enum;
  ``column(server_default=server_now())`` on a column that is not ``datetime`` (``| None``
  allowed).
- ``version_column()`` is a non-null ``int``, read like a key (a ``NewType`` over ``int``
  seals) - "the version is ``Col[int]``, never NULL". Two of them are a ``UsageError`` at class
  creation (``test_entity_declaration.py``).
- F7: the pk is non-null; ``generated="uuid7"`` needs ``Col[Id[<the class>]]``,
  ``generated="identity"`` ``Col[int]``. ``fk`` / ``parent_fk``: the lambda returns an entity
  class of the registry; the declared type is ``Id[T]`` for a uuid7-keyed ``T``, ``int`` for an
  identity-keyed one, ``| None`` allowed for ``fk`` only. Keys are read like the type mapping
  reads a type - through ``NewType``s and ``type`` aliases. A message writes a generic by its
  parts (``Id[Counter]``, ``Literal['a']``), never with a module prefix.
- ``E`` of an ``Id[E]`` column is an entity class (a ``@value``, an ``@event`` or ``int`` is
  "not an entity class"), as is what an ``fk`` lambda returns (``Entity`` itself included).
- ``embedded(prefix=...)`` takes a ``str``.
- An entity whose base before ``Entity`` skipped ``super().__init_subclass__()`` has no layout:
  a ``SealError``, also when another entity's fk reaches it first.
"""

import pytest

from platina import SealError, SourceLocation, UsageError
from platina.core.schema.entities import ColumnInfo
from platina.core.schema.mapping import ColumnType
from tests.support.mapping import GENERIC_HINT, NON_TEXT_ENUM_HINT
from tests.support.seal import (
    LOGGED,
    OBJECTS,
    OWNS_THINGS,
    VERSION_NO,
    line_of,
    newtype_key_module,
    seal_classes,
    seal_modules,
    skipped_base_module,
    thing_module,
    thing_source,
)

# --------------------------------------------------------------------------- F1: column type


@pytest.mark.parametrize(
    "line",
    [
        "x: Col[object]",
        'x: Col[Literal["a"]]',
        "x: Col[list[str]]",
        "x: Col[time]",
        "x: Col[Level]",
        "x: Col[Hollow]",
        "x: Col[object | None] = column(default=None)",
    ],
    ids=["object", "literal", "generic-alias", "time", "int-enum", "memberless-enum", "nullable"],
)
def test_seal_column_without_a_column_type_raises_seal_error_naming_the_field(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match="has no column type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


def test_seal_column_without_a_column_type_message_writes_a_literal_without_its_module():
    # given
    module = thing_module('x: Col[Literal["a"]]')
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert str(raised.value.args[0]) == "Thing.x has no column type for Literal['a'] in Phase 1a"


@pytest.mark.parametrize(
    ("line", "hint"),
    [
        ("x: Col[object]", GENERIC_HINT),
        ("x: Col[time]", GENERIC_HINT),
        ("x: Col[Hollow]", GENERIC_HINT),
        ("x: Col[Level]", NON_TEXT_ENUM_HINT),
    ],
    ids=["object", "time", "memberless-enum", "int-enum"],
)
def test_seal_column_without_a_column_type_hint_is_the_mappings(line, hint):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.hint == hint


def test_seal_column_without_a_column_type_never_calls_repr_on_annotated_metadata():
    # given: Unprintable.__repr__ raises ValueError
    module = thing_module("x: Col[Annotated[bytes, Unprintable()]] = column()", after=OBJECTS)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert str(raised.value.args[0]) == (
        "Thing.x has no column type for Annotated[bytes, ...] in Phase 1a"
    )


def test_seal_native_enum_column_raises_seal_error_naming_issue_25():
    # given
    module = thing_module('x: Col[Status] = column(enum_as="native")')
    # when / then
    with pytest.raises(SealError, match="native") as raised:
        seal_modules(module)
    assert ("#25" in str(raised.value), raised.value.entity, raised.value.field) == (
        True,
        module.Thing,
        "x",
    )


# --------------------------------------------------------------------------- F3 / F4: embedded


def test_seal_nullable_embedded_value_raises_seal_error():
    # given
    module = thing_module('total: Col[Money | None] = embedded(prefix="total_")')
    # when / then
    with pytest.raises(SealError, match="nullable embedded") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "total")


@pytest.mark.parametrize(
    "line",
    [
        'x: Col[int] = embedded(prefix="x_")',
        'x: Col[Helper] = embedded(prefix="x_")',
        'x: Col[Status] = embedded(prefix="x_")',
    ],
    ids=["int", "plain-class", "enum"],
)
def test_seal_embedded_field_of_a_type_that_is_not_a_value_raises_seal_error(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(
        SealError, match=r"Thing\.x is embedded\(\.\.\.\), but \w+ is not a @value class"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


@pytest.mark.parametrize(
    ("prefix", "shown"),
    [("1", "1"), ("None", "None"), ("Money", "Money"), ("b'x_'", "a bytes")],
    ids=["int", "none", "class", "bytes"],
)
def test_seal_embedded_prefix_that_is_not_a_str_raises_seal_error(prefix, shown):
    # given
    module = thing_module(f"total: Col[Money] = embedded(prefix={prefix})")
    # when / then
    with pytest.raises(
        SealError, match=rf"embedded\(prefix=\.\.\.\) takes a str, not {shown}"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "total")


@pytest.mark.parametrize(
    "line",
    ["total: Col[Money] = column()", "total: Col[Money]"],
    ids=["column", "bare"],
)
def test_seal_value_field_declared_without_embedded_raises_seal_error(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match=r"Thing\.total") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "total")


@pytest.mark.parametrize(
    "line",
    ["total: Col[Money] = column()", "total: Col[Money]"],
    ids=["column", "bare"],
)
def test_seal_value_field_declared_without_embedded_hint_names_embedded(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert "embedded(prefix=" in str(raised.value.hint)


# --------------------------------------------------------------------------- F6: options


@pytest.mark.parametrize(
    ("line", "option"),
    [
        ("x: Col[int] = column(length=10)", "length"),
        ("x: Col[Status] = column(length=10)", "length"),
        ('x: Col[str] = column(enum_as="text")', "enum_as"),
        ('x: Col[int] = column(enum_as="text")', "enum_as"),
    ],
    ids=["length-on-int", "length-on-enum", "enum-as-on-str", "enum-as-on-int"],
)
def test_seal_column_option_for_another_type_raises_seal_error_naming_the_option(line, option):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match=option) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


@pytest.mark.parametrize(
    "line",
    [
        "x: Col[str] = column(length=10)",
        "x: Col[str | None] = column(length=10, default=None)",
        'x: Col[Status] = column(enum_as="text")',
        "x: Col[Status]",
    ],
    ids=["length-on-str", "length-on-nullable-str", "enum-as-text", "str-enum"],
)
def test_seal_column_option_for_its_type_seals(line):
    # given
    module = thing_module(line)
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).table == "things"


@pytest.mark.parametrize(
    ("length", "shown"),
    [
        ("0", "0"),
        ("-3", "-3"),
        ("True", "True"),
        ("10485761", "10485761"),
        ('"10"', "'10'"),
    ],
    ids=["zero", "negative", "bool", "over-the-maximum", "str"],
)
def test_seal_str_column_length_outside_varchar_bounds_raises_seal_error(length, shown):
    # given
    module = thing_module(f"x: Col[str] = column(length={length})")
    # when / then
    with pytest.raises(
        SealError, match=rf"takes length={shown}: varchar\(n\) takes an int from 1 to 10485760"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


@pytest.mark.parametrize("length", [1, 10485760], ids=["minimum", "maximum"])
def test_seal_str_column_length_at_a_varchar_bound_seals(length):
    # given
    module = thing_module(f"x: Col[str] = column(length={length})")
    # when
    column = seal_modules(module).entity(module.Thing).column("x")
    # then
    assert column.type == ColumnType("varchar", length=length)


@pytest.mark.parametrize(
    "declared",
    ["Col[int]", "Col[str]", "Col[date]"],
    ids=["int", "str", "date"],
)
def test_seal_server_now_on_a_column_that_is_not_datetime_raises_seal_error(declared):
    # given
    module = thing_module(f"x: {declared} = column(server_default=server_now())")
    # when / then
    with pytest.raises(
        SealError, match=r"Thing\.x takes server_default=server_now\(\), but \w+ is not datetime"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


@pytest.mark.parametrize(
    ("declared", "nullable"),
    [("Col[datetime]", False), ("Col[datetime | None]", True)],
    ids=["datetime", "nullable-datetime"],
)
def test_seal_server_now_on_a_datetime_column_seals(declared, nullable):
    # given
    module = thing_module(f"x: {declared} = column(server_default=server_now())")
    # when
    column = seal_modules(module).entity(module.Thing).column("x")
    # then
    assert (column.type, column.nullable) == (ColumnType("timestamptz"), nullable)


# --------------------------------------------------------------------------- the version


@pytest.mark.parametrize(
    "line",
    ["v: Col[str] = version_column()", "v: Col[int | None] = version_column()"],
    ids=["str", "nullable-int"],
)
def test_seal_version_column_that_is_not_a_non_null_int_raises_seal_error(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(
        SealError, match=r"Thing\.v is version_column\(\) declared .+: the version is `Col\[int\]`"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "v")


def test_seal_version_column_of_a_newtype_over_int_seals():
    # given: VersionNo = NewType("VersionNo", int), defined after Thing
    module = thing_module("v: Col[VersionNo] = version_column()", after=VERSION_NO)
    # when
    column = seal_modules(module).entity(module.Thing).column("v")
    # then
    assert (column.type, column.nullable, column.role) == (ColumnType("bigint"), False, "version")


# --------------------------------------------------------------------------- F7: the key


@pytest.mark.parametrize(
    "key",
    [
        "id: Col[Id[Thing] | None] = pk()",
        "id: Col[Id[User]] = pk()",
        "id: Col[UUID] = pk()",
        "id: Col[int] = pk()",
        'id: Col[Id[Thing]] = pk(generated="identity")',
        'id: Col[str] = pk(generated="identity")',
        'id: Col[int | None] = pk(generated="identity")',
    ],
    ids=[
        "nullable-uuid7",
        "uuid7-id-of-another-entity",
        "uuid7-plain-uuid",
        "uuid7-int",
        "identity-id",
        "identity-str",
        "nullable-identity",
    ],
)
def test_seal_key_of_the_wrong_type_raises_seal_error_naming_the_key(key):
    # given
    module = thing_module(key=key)
    # when / then
    with pytest.raises(SealError, match=r"Thing\.id") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "id")


@pytest.mark.parametrize(
    "key",
    [
        "id: Col[Id[Thing]] = pk()",
        'id: Col[Id[Thing]] = pk(generated="uuid7")',
        'id: Col[int] = pk(generated="identity")',
    ],
    ids=["uuid7-default", "uuid7", "identity"],
)
def test_seal_key_of_its_generated_type_seals(key):
    # given
    module = thing_module(key=key)
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).key == "id"


def test_seal_identity_key_maps_to_a_bigint_pk_column():
    # given
    module = thing_module(key='id: Col[int] = pk(generated="identity")')
    # when
    column = seal_modules(module).entity(module.Thing).column("id")
    # then
    assert column == ColumnInfo(
        name="id",
        path=("id",),
        type=ColumnType("bigint"),
        nullable=False,
        role="pk",
        references=None,
        generated="identity",
    )


def test_seal_identity_key_declared_with_a_newtype_over_int_seals():
    # given: Counter.id: Col[CounterId] = pk(generated="identity"), CounterId = NewType(..., int)
    module = newtype_key_module()
    # when
    column = seal_modules(module).entity(module.Counter).column("id")
    # then
    assert (column.type, column.role, column.generated) == (
        ColumnType("bigint"),
        "pk",
        "identity",
    )


# --------------------------------------------------------------------------- F7: foreign keys


@pytest.mark.parametrize(
    "line",
    [
        "x_id: Col[Id[User]] = fk(lambda: Money)",
        'x_id: Col[Id[User]] = fk(lambda: "User")',
        "x_id: Col[Id[User]] = fk(lambda: Entity)",
        "x_id: Col[Id[User]] = fk(lambda: Helper)",
    ],
    ids=["value", "string", "entity-base", "plain-class"],
)
def test_seal_fk_whose_lambda_returns_no_entity_raises_seal_error(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match=r"Thing\.x_id") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x_id")


@pytest.mark.parametrize(
    "target",
    ["Entity", "Helper", "Money", "Status"],
    ids=["entity-base", "plain-class", "value", "enum"],
)
def test_seal_fk_whose_lambda_returns_a_class_that_is_no_entity_says_so(target):
    # given
    module = thing_module(f"x_id: Col[Id[User]] = fk(lambda: {target})")
    # when / then
    with pytest.raises(SealError, match=rf"fk\(\.\.\.\) returns {target}, not an entity class"):
        seal_modules(module)


def test_seal_fk_to_the_entity_base_never_says_to_list_its_module():
    # given
    module = thing_module("x_id: Col[Id[User]] = fk(lambda: Entity)")
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert "App(modules=" not in str(raised.value.hint)


def test_seal_fk_whose_lambda_returns_no_entity_points_at_the_lambda():
    # given
    line = "x_id: Col[Id[User]] = fk(lambda: Helper)"
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="<string>",
        line=line_of(thing_source(line), "lambda: Helper"),
        function="Thing.<lambda>",
    )


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (
            "x_id: Col[Id[Counter]] = fk(lambda: Counter)",
            "Thing.x_id is fk(lambda: Counter) declared Id[Counter], but Counter's key is int",
        ),
        (
            "x_id: Col[Id[Root]] = fk(lambda: User)",
            "Thing.x_id is fk(lambda: User) declared Id[Root], but User's key is Id[User]",
        ),
    ],
    ids=["id-to-identity-key", "id-of-another-entity"],
)
def test_seal_fk_type_mismatch_message_writes_id_by_its_parts(line, message):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert str(raised.value.args[0]) == message


@pytest.mark.parametrize(
    "line",
    [
        "x_id: Col[Id[Root]] = fk(lambda: User)",
        "x_id: Col[int] = fk(lambda: User)",
        "x_id: Col[UUID] = fk(lambda: User)",
        "x_id: Col[Id[Counter]] = fk(lambda: Counter)",
        "x_id: Col[str] = fk(lambda: Counter)",
        "x_id: Col[Id[User] | int] = fk(lambda: User)",
    ],
    ids=[
        "id-of-another-entity",
        "int-to-uuid7-key",
        "plain-uuid-to-uuid7-key",
        "id-to-identity-key",
        "str-to-identity-key",
        "union",
    ],
)
def test_seal_fk_whose_type_does_not_match_the_target_key_raises_seal_error(line):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match=r"Thing\.x_id") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x_id")


@pytest.mark.parametrize(
    ("line", "target"),
    [
        ("x_id: Col[Id[User]] = fk(lambda: User)", "User"),
        ("x_id: Col[Id[User] | None] = fk(lambda: User, default=None)", "User"),
        ("x_id: Col[int] = fk(lambda: Counter)", "Counter"),
        ("x_id: Col[int | None] = fk(lambda: Counter, default=None)", "Counter"),
        ("x_id: Col[Id[Thing] | None] = fk(lambda: Thing, default=None)", "Thing"),
    ],
    ids=["uuid7", "nullable-uuid7", "identity", "nullable-identity", "self-reference"],
)
def test_seal_fk_matching_the_target_key_seals_referencing_the_target(line, target):
    # given
    module = thing_module(line)
    # when
    column = seal_modules(module).entity(module.Thing).columns[1]
    # then
    assert (column.role, column.references) == ("fk", module.__dict__[target])


def test_seal_fk_to_an_identity_key_maps_to_a_bigint_fk_column():
    # given
    module = thing_module("x_id: Col[int] = fk(lambda: Counter)")
    # when
    column = seal_modules(module).entity(module.Thing).column("x_id")
    # then
    assert column == ColumnInfo(
        name="x_id",
        path=("x_id",),
        type=ColumnType("bigint"),
        nullable=False,
        role="fk",
        references=module.Counter,
        generated=None,
    )


def test_seal_fk_declared_with_the_newtype_of_an_identity_key_seals():
    # given: Tick.counter_id: Col[CounterId] = fk(lambda: Counter)
    module = newtype_key_module()
    # when
    column = seal_modules(module).entity(module.Tick).column("counter_id")
    # then
    assert (column.type, column.role, column.references) == (
        ColumnType("bigint"),
        "fk",
        module.Counter,
    )


def test_seal_fk_declared_with_an_id_of_a_type_alias_seals():
    # given
    module = thing_module("user_id: Col[Id[U]] = fk(lambda: User)", after="\n\ntype U = User\n")
    # when
    column = seal_modules(module).entity(module.Thing).column("user_id")
    # then
    assert (column.type, column.references) == (ColumnType("uuid"), module.User)


# --------------------------------------------------------------------------- Id[E]


@pytest.mark.parametrize(
    ("line", "after", "shown"),
    [
        ("x: Col[Id[Money]]", "", "Money"),
        ("x: Col[Id[Logged]]", LOGGED, "Logged"),
        ("x: Col[Id[int]]", "", "int"),
        ("x: Col[Id[Helper] | None] = column(default=None)", "", "Helper"),
    ],
    ids=["registered-value", "registered-event", "int", "nullable-plain-class"],
)
def test_seal_id_of_a_class_that_is_no_entity_raises_seal_error(line, after, shown):
    # given
    module = thing_module(line, after=after)
    # when / then
    with pytest.raises(
        SealError,
        match=rf"Thing\.x is declared with Id\[{shown}\], but {shown} is not an entity class: "
        r"Id\[E\] is the key of an entity",
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


# --------------------------------------------------------------------------- layouts


def test_seal_entity_that_skipped_the_class_creation_checks_raises_seal_error():
    # given: Odd(Base, Entity), Base.__init_subclass__ does not call super()
    module = skipped_base_module()
    # when / then
    with pytest.raises(SealError) as raised:
        seal_classes(module.Odd)
    assert (raised.value.entity, isinstance(raised.value.__cause__, UsageError)) == (
        module.Odd,
        True,
    )


def test_seal_fk_to_an_entity_that_skipped_the_class_creation_checks_raises_seal_error():
    # given: Pointer, sealed first, has an fk to Odd
    module = skipped_base_module()
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Odd


@pytest.mark.parametrize(
    "line",
    [
        "root_id: Col[Id[Root] | None] = parent_fk(lambda: Root)",
        "root_id: Col[Id[User]] = parent_fk(lambda: Root)",
        "root_id: Col[int] = parent_fk(lambda: Root)",
        "root_id: Col[Id[Root]] = parent_fk(lambda: Money)",
    ],
    ids=["nullable", "id-of-another-entity", "int-to-uuid7-key", "value-target"],
)
def test_seal_parent_fk_of_the_wrong_type_or_target_raises_seal_error(line):
    # given
    module = thing_module(line, root=[OWNS_THINGS])
    # when / then
    with pytest.raises(SealError, match=r"Thing\.root_id") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "root_id")


def test_seal_parent_fk_to_its_owning_root_seals():
    # given
    module = thing_module("root_id: Col[Id[Root]] = parent_fk(lambda: Root)", root=[OWNS_THINGS])
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).root is module.Root


# --------------------------------------------------------------------------- every error


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("x: Col[object]", "id: Col[Id[Thing]] = pk()"),
        ('x: Col[int] = embedded(prefix="x_")', "id: Col[Id[Thing]] = pk()"),
        ("x: Col[int] = column(length=10)", "id: Col[Id[Thing]] = pk()"),
        ("x: Col[int]", "id: Col[int] = pk()"),
        ("x_id: Col[int] = fk(lambda: User)", "id: Col[Id[Thing]] = pk()"),
    ],
    ids=["no-column-type", "embedded-int", "length-on-int", "uuid7-int-key", "fk-type"],
)
def test_seal_error_carries_a_hint(line, key):
    # given
    module = thing_module(line, key=key)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.hint
