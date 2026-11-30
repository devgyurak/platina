"""``ClassAccess[R]``: what every class-access object shares (``Order.status``, ``Order.items``).

A class access holds one reference (``ColumnRef`` or ``RelationRef``) and is immutable: ``copy``
and ``deepcopy`` give the same object, ``pickle`` fails at ``dumps`` (maintainer, 2026-12-01; what
is serialised is the operation a column builds, which holds a reference), and setting or deleting
an attribute is a ``UsageError``. ``Column`` and the relation class accesses derive from it; each
kind words its own messages through the three hooks, because a path column, a column and a
relation each name themselves differently.

The reference is private by convention and read at run time (``__platina_ref__``): a dunder name,
like ``@value``'s class marker, so the core reads it outside these classes without a
protected-name access. A write or delete on an object whose reference is not set yet (built with
``cls.__new__(cls)``) is the same ``UsageError``, worded without the reference.
"""

from typing import Never, Self

from platina.core.errors import UsageError

_REF = "__platina_ref__"


class ClassAccess[R]:
    """An immutable class access holding the reference ``R`` of what it names."""

    __slots__ = (_REF,)
    __platina_ref__: R  # set once in __init__; __setattr__ rejects every other write

    def __init__(self, ref: R, /) -> None:
        object.__setattr__(self, _REF, ref)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self._label(self.__platina_ref__)}>"

    def __copy__(self) -> Self:
        """The same object: a class access is immutable, so a copy is itself."""
        return self

    def __deepcopy__(self, memo: dict[int, object], /) -> Self:
        return self

    def __reduce__(self) -> Never:
        """Not pickled (maintainer, 2026-12-01); ``copy`` / ``deepcopy`` do not get here, so they
        still give the same object."""
        raise self._not_pickled(self.__platina_ref__)

    def __setattr__(self, name: str, value: object, /) -> Never:
        raise self._unchangeable()

    def __delattr__(self, name: str, /) -> Never:
        raise self._unchangeable()

    def _unchangeable(self) -> UsageError:
        try:
            ref: R = object.__getattribute__(self, _REF)
        except AttributeError:  # built without __init__: there is no reference to name
            return UsageError(
                f"this {type(self).__name__} cannot be changed",
                hint="a class access is read-only; read it from its class",
            )
        return self._not_changed(ref)

    # --- the hooks each kind of class access words its own messages with. Nothing at type-check
    # time makes a subclass define them; the contract test
    # (``tests/unit/core/model/test_class_access_contract.py``) runs every subclass through them.

    def _label(self, ref: R, /) -> str:
        raise NotImplementedError

    def _not_pickled(self, ref: R, /) -> UsageError:
        raise NotImplementedError

    def _not_changed(self, ref: R, /) -> UsageError:
        raise NotImplementedError
