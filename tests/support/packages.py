"""Packages on disk for the tests of seal, which imports what an app lists (#21)."""

import importlib
import itertools
import sys
import types
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from platina import SealedRegistry

_NUMBERS = itertools.count(1)

ENTITY = """
from platina import Changes, Col, Entity, Id, pk, usecase


class {name}(Entity, table="{name}"):
    id: Col[Id[{name}]] = pk()


@usecase
def keep_{name}(row: {name}) -> Changes:
    return Changes()
"""


def entity(name: str) -> str:
    """A module with the entity ``name`` and a use case of it."""
    return ENTITY.format(name=name)


def tables(sealed: SealedRegistry) -> list[str]:
    """The tables of the entities, in the order of the registry."""
    return [info.table for info in sealed.entities.entities]


@contextmanager
def packages_in(root: Path) -> Iterator[Packages]:
    """Makes packages under ``root``, importable until the end of the block."""
    sys.path.insert(0, str(root))
    made = Packages(root)
    try:
        yield made
    finally:
        sys.path.remove(str(root))
        for name in made.names:
            for module in [one for one in sys.modules if one.partition(".")[0] == name]:
                del sys.modules[module]


class Packages:
    def __init__(self, root: Path) -> None:
        self._root = root
        self.names: list[str] = []

    def make(self, files: Mapping[str, str]) -> str:
        """A package with a name of its own; ``files`` are paths under it."""
        name = f"made_{next(_NUMBERS)}"
        self.names.append(name)
        for path, source in {"__init__.py": "", **files}.items():
            file = self._root / name / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(source, encoding="utf-8")
        return name

    def rewrite(self, name: str, path: str, source: str) -> None:
        """Correct a module that could not be imported."""
        (self._root / name / path).write_text(source, encoding="utf-8")
        importlib.invalidate_caches()

    def offer(self, name: str, **values: object) -> None:
        """A module ``name`` with ``values`` in it, for a made one to import."""
        module = types.ModuleType(name)
        vars(module).update(values)
        sys.modules[name] = module
        self.names.append(name)
