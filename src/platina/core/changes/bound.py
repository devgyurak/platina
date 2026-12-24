"""``Bound``: a use case with its arguments, not run yet (design 4.5).

Data that ``app.run`` executes and ``then`` stores (#36). It sits below ``plan`` and ``model``
(ADR-0012), so it names its use case by the registry name.
"""

import types
from collections.abc import Mapping


class Bound:
    """What ``pay.bind(order=Order.ref(id))`` returns. Immutable; only ``bind`` builds one."""

    __slots__ = ("__platina_arguments__", "__platina_usecase__")

    __platina_usecase__: str
    __platina_arguments__: Mapping[str, object]

    def __init__(self, usecase: str, arguments: Mapping[str, object], /) -> None:
        object.__setattr__(self, "__platina_usecase__", usecase)
        object.__setattr__(self, "__platina_arguments__", types.MappingProxyType(dict(arguments)))

    def __setattr__(self, name: str, value: object, /) -> None:
        raise AttributeError(f"Bound is immutable; {name} was not set")

    def __repr__(self) -> str:
        """The use case and the names of its arguments: values may be personal data."""
        return f"<{self.__platina_usecase__}.bind({', '.join(self.__platina_arguments__)})>"


def bound_usecase(bound: Bound, /) -> str:
    """The registry name of the use case."""
    return bound.__platina_usecase__


def bound_arguments(bound: Bound, /) -> Mapping[str, object]:
    """The arguments by parameter name, with the declared defaults; the parameters the runner
    fills are not in it."""
    return bound.__platina_arguments__
