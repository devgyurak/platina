"""The kinds of declared things, as ``Literal`` aliases the model modules share.

A module below ``fields`` (the comparisons, the messages) names a kind without importing the
module that declares the thing; ``messages`` keys its kind-dependent wording by these.
"""

from typing import Literal

type FieldKind = Literal["column", "pk", "fk", "parent_fk", "embedded", "version"]
"""The field specifier a ``Col`` was declared with."""

type RelationKind = Literal["many_to_one", "one_to_many", "owns_many"]
"""The specifier a relation was declared with."""

type DeclaringKind = Literal["entity", "value", "event"]
"""What declares fields: an ``Entity``, a ``@value`` or an ``@event`` class."""

type RecordKind = Literal["value", "event"]
"""A declaring class that is not an entity: its fields are stored in the instance."""

type DescriptorKind = Literal["column", "relation"]
"""What a class attribute declares: a ``Col`` field or a relation (``Rel`` / ``Owned``)."""
