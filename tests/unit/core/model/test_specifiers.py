"""Field specifiers record their call as a ``FieldSpec``, kept as declared (#9 part B1).

The owner decides what the record means (``@value`` accepts only ``column``); these tests read
the record itself through ``Col.spec()``. An ``fk`` / ``parent_fk`` target is a callable that seal
evaluates later: the specifier keeps it as it is and never calls it.
"""

from platina import column, embedded, fk, parent_fk, pk, server_now, version_column
from platina.core.model.fields import FieldSpec
from tests.support.fields import unevaluated_target


def test_pk_records_a_uuid7_key_by_default():
    # when
    spec = pk().spec()
    # then
    assert spec == FieldSpec("pk", generated="uuid7")


def test_pk_records_an_identity_key():
    # when
    spec = pk(generated="identity").spec()
    # then
    assert spec == FieldSpec("pk", generated="identity")


def test_embedded_records_its_prefix():
    # when
    spec = embedded(prefix="p_").spec()
    # then
    assert spec.prefix == "p_"


def test_column_records_unique_length_and_enum_storage():
    # when
    spec = column(unique=True, length=3, enum_as="native").spec()
    # then
    assert spec == FieldSpec("column", unique=True, length=3, enum_as="native")


def test_column_records_its_server_default():
    # when
    spec = column(server_default=server_now()).spec()
    # then
    assert spec.server_default == server_now()


def test_column_records_a_none_default_as_a_default():
    # when
    spec = column(default=None).spec()
    # then
    assert spec.default is None


def test_fk_keeps_its_target_unevaluated():
    # when
    spec = fk(unevaluated_target).spec()
    # then
    assert spec.target is unevaluated_target


def test_parent_fk_keeps_its_target_unevaluated():
    # when
    spec = parent_fk(unevaluated_target).spec()
    # then
    assert spec.target is unevaluated_target


def test_version_column_records_the_version_kind():
    # when
    spec = version_column().spec()
    # then
    assert spec.kind == "version"
