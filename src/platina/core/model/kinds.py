"""The kinds of declared things, as ``Literal`` aliases the model modules share.

A module below ``fields`` (the comparisons, the messages) names a field's kind without importing
``fields``, which imports it.
"""

from typing import Literal

type FieldKind = Literal["column", "pk", "fk", "parent_fk", "embedded", "version"]
"""The field specifier a ``Col`` was declared with."""
