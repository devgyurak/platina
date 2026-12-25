"""Importing an app whose generated modules are missing or out of date.

``platina gen`` needs the entities, so it imports the app, and the app may import the very
modules that are to be written. In the block of :func:`placeholders` such a module has whatever
name is asked of it, and each can be called with anything, so the import succeeds; what comes of a
call is of no use. A module that is there is replaced too: a function of it may have other
parameters by now than the app gives it, and it may name an entity that is gone.
"""

import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from importlib.abc import Loader
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Final

from platina.codegen.packages import GENERATED, MODULE, sql_files
from platina.codegen.render import is_generated
from platina.core.errors import PlatinaError
from platina.core.model.dto import dto


@contextmanager
def placeholders() -> Generator[None]:
    """Until the end of the block, ``<package>.generated.sql`` is a placeholder wherever the
    package has queries. A module that somebody else wrote stays what it is. An import that
    fails with a placeholder in it says so in a note."""
    finder = _Finder()
    sys.meta_path.insert(0, finder)
    try:
        yield
    except Exception as error:
        used = sorted(one for one in finder.made if one.endswith(f".{MODULE}"))
        refused = isinstance(error, PlatinaError) and error.__cause__ is None
        if used and not refused:
            error.add_note(
                f"While `platina gen` and `platina migrate` import the app, {', '.join(used)} "
                "is a placeholder: a module may name its classes and keep what its functions "
                "return, and cannot look at either while it is imported."
            )
        raise
    finally:
        sys.meta_path.remove(finder)
        for name in finder.made:
            sys.modules.pop(name, None)


def _take_anything(self: object, *arguments: object, **named: object) -> None: ...


class _Finder:
    def __init__(self) -> None:
        self.made: Final[list[str]] = []

    def find_spec(
        self, name: str, path: Sequence[str] | None = None, target: ModuleType | None = None
    ) -> ModuleSpec | None:
        parent, _, last = name.rpartition(".")
        places = [Path(one) for one in path or ()]
        if last == GENERATED:
            wanted = any(sql_files(one) and not _is_there(one / GENERATED) for one in places)
        elif last == MODULE:
            wanted = parent in self.made or any(map(_is_ours, places))
        else:
            wanted = False
        if not wanted:
            return None
        self.made.append(name)
        return ModuleSpec(name, _Loader(), is_package=last == GENERATED)


def _is_there(package: Path) -> bool:
    return package.is_dir() or package.with_suffix(".py").exists()


def _is_ours(folder: Path) -> bool:
    """Whether ``platina gen`` writes ``sql.py`` in ``folder``."""
    file = folder / f"{MODULE}.py"
    return (
        folder.name == GENERATED
        and bool(sql_files(folder.parent))
        and (not file.exists() or is_generated(file.read_text(encoding="utf-8")))
    )


class _Loader(Loader):
    def create_module(self, spec: ModuleSpec) -> ModuleType | None:
        return _Placeholder(spec.name) if spec.name.endswith(f".{MODULE}") else None

    def exec_module(self, module: ModuleType) -> None: ...


class _Placeholder(ModuleType):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        # Not as attributes: seal looks at those, and would find classes without a field.
        self.__platina_made__: Final[dict[str, object]] = {}

    def __getattr__(self, name: str) -> object:
        if name.startswith("__"):
            raise AttributeError(name)
        return self.__platina_made__.setdefault(name, _made(name, self.__name__))


def _made(name: str, module: str) -> object:
    made: type[object] = dto(type(name, (), {"__module__": module}))
    # A query that a module keeps as a constant is built when it is imported.
    type.__setattr__(made, "__init__", _take_anything)
    return made
