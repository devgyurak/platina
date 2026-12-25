"""What ``[tool.platina]`` in ``pyproject.toml`` says about the project in the current folder."""

import importlib
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from platina.app.application import App
from platina.core.errors import UsageError


@dataclass(frozen=True, slots=True)
class Project:
    app: str
    """``module:name`` of the :class:`App`."""
    migrations: Path | None
    """The folder of the migrations; ``None`` when another tool migrates the database."""

    def load(self) -> App:
        """Import the app; the current folder is importable, as for ``python -m``."""
        module, _, name = self.app.partition(":")
        if (here := str(Path.cwd())) not in sys.path:
            sys.path.insert(0, here)
        try:
            found: object = getattr(importlib.import_module(module), name)
        except (ImportError, AttributeError, ValueError) as error:
            raise UsageError(
                f"the app {self.app!r} was not found: {error}",
                hint='write `app = "package.module:name"` under [tool.platina] in pyproject.toml, '
                "where `name` is the variable that holds the App",
            ) from error
        if not isinstance(found, App):
            raise UsageError(f"{self.app!r} is a {type(found).__qualname__}, not an App")
        return found


def project(folder: Path, /) -> Project:
    """The project whose ``pyproject.toml`` is in ``folder``."""
    file = folder / "pyproject.toml"
    try:
        content = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        content = {}
    table = cast("dict[str, object]", content.get("tool", {})).get("platina", {})
    settings = cast("dict[str, object]", table)
    app, migrations = settings.get("app"), settings.get("migrations")
    if not isinstance(app, str) or not isinstance(migrations, str | None):
        raise UsageError(
            f"{file} does not say where the app is",
            hint='add a table [tool.platina] with `app = "package.module:name"` and, to use '
            '`platina migrate`, `migrations = "folder"`',
        )
    return Project(app, None if migrations is None else folder / migrations)
