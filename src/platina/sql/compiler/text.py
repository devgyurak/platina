"""SQL text under construction: where each placeholder takes its value from (design 10.6)."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

type Bind = Callable[[object], object]
"""Turns the value at hand into the parameter."""

# A slot in unfinished text. No name holds a NUL (seal rejects it), so text cannot look like one.
_SLOT: Final = re.compile("\0([0-9]+)\0")


@dataclass(frozen=True, slots=True)
class Template:
    """Compiled text, reused for every statement of its shape: ``binds`` gives, for each
    placeholder, the index of its value and how it is bound."""

    sql: str
    binds: tuple[tuple[int, Bind], ...]

    def params(self, values: Sequence[object], /) -> tuple[object, ...]:
        return tuple(bind(values[index]) for index, bind in self.binds)


class Slots:
    """Numbers the values of one statement in the order the compiler meets them, which is the
    order of the values. The text may name them in another order, or twice."""

    def __init__(self) -> None:
        self._binds: list[Bind] = []

    def __len__(self) -> int:
        return len(self._binds)

    def take(self, bind: Bind, /) -> str:
        """The text that stands for the next value."""
        self._binds.append(bind)
        return f"\0{len(self._binds) - 1}\0"

    def template(self, sql: str, /) -> Template:
        found = [int(index) for index in _SLOT.findall(sql)]
        return Template(_SLOT.sub("%s", sql), tuple((at, self._binds[at]) for at in found))

    def written_out(
        self, sql: str, values: Sequence[object], literal: Callable[[object], str], /
    ) -> str:
        """``sql`` with its values as literals, for a statement that takes no parameters: the
        driver does not read it, so a ``%`` is not doubled."""

        def value(found: re.Match[str]) -> str:
            at = int(found[1])
            return literal(self._binds[at](values[at]))

        return _SLOT.sub(value, sql.replace("%%", "%"))


def quoted(name: str, /) -> str:
    """An identifier, always quoted: seal accepts names that are valid only so (``select``,
    ``Users`` beside ``users``). The driver reads a ``%`` even inside quotes."""
    return identifier(name).replace("%", "%%")


def identifier(name: str, /) -> str:
    """:func:`quoted` for a statement that takes no parameters."""
    return '"' + name.replace('"', '""') + '"'
