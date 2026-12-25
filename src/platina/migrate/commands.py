"""``platina migrate``: Alembic with an environment of Platina's own, so a project needs a folder
for its migrations and nothing else. The files are ordinary Alembic revisions."""

import io
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.operations import ops
from alembic.runtime.migration import MigrationContext
from alembic.util.exc import CommandError
from sqlalchemy import Dialect

from platina.core.errors import UsageError
from platina.core.schema.entities import EntityMap
from platina.migrate.autogenerate import autogenerate_options


class Migrations:
    """The migrations of an app, in ``folder``, and the database at ``dsn``."""

    def __init__(self, entities: EntityMap, folder: Path, dsn: str) -> None:
        self._entities = entities
        self._folder = folder
        self._dsn = dsn

    def new(self, message: str, /) -> str:
        """Write the migration that brings the database, which has every earlier one, to what the
        entities declare; without a difference, no file."""
        undeclared: list[str] = []
        converted: list[str] = []
        options = autogenerate_options(self._entities, undeclared=undeclared.append)
        lines: list[str] = []
        reorder = options["process_revision_directives"]

        def keep(
            context: MigrationContext, revision: object, directives: list[ops.MigrationScript]
        ) -> None:
            reorder(context, revision, directives)
            if all(one.upgrade_ops is None or one.upgrade_ops.is_empty() for one in directives):
                directives.clear()
            converted.extend(
                one for script in directives for one in _converted(script, context.dialect)
            )

        options["process_revision_directives"] = keep
        self._folder.mkdir(parents=True, exist_ok=True)

        def write(config: Config) -> None:
            made = command.revision(config, message, autogenerate=True)
            for script in made if isinstance(made, list) else [made]:
                if script is not None:
                    lines.append(f"wrote {script.path}: read it before you apply it\n")

        self._run(options, write)
        if not lines:
            lines.append("Alembic finds no difference: no migration written\n")
        lines += [
            f"{one}: PostgreSQL may convert the values that are stored\n" for one in converted
        ]
        lines += [
            f"no entity declares the table {one}: it is left as it is\n" for one in undeclared
        ]
        return "".join(lines)

    def up(self, revision: str = "head", /, *, sql: bool = False) -> str:
        """Apply the migrations up to ``revision``; with ``sql``, only give their SQL."""
        found = self._output(lambda config: command.upgrade(config, revision, sql=sql))
        return found if sql else f"the database is at {self.current()}\n"

    def down(self, revision: str, /) -> str:
        """Take back the migrations after ``revision`` (``-1``: the last one)."""
        self._output(lambda config: command.downgrade(config, revision))
        return f"the database is at {self.current()}\n"

    def current(self) -> str:
        return self._output(command.current).strip() or "no migration"

    def _output(self, run: Callable[[Config], object]) -> str:
        return self._run(autogenerate_options(self._entities), run)

    def _run(self, options: dict[str, Any], run: Callable[[Config], object]) -> str:
        """What Alembic writes while it runs."""
        output = io.StringIO()
        config = Config(stdout=output, output_buffer=output)
        config.set_main_option("script_location", "platina.migrate:environment")
        config.set_main_option("path_separator", "newline")
        config.set_main_option("version_locations", str(self._folder.resolve()).replace("%", "%%"))
        config.attributes.update(options=options, dsn=self._dsn)
        try:
            with redirect_stdout(output):  # some messages do not go through the config
                run(config)
        except CommandError as error:
            raise UsageError(f"platina migrate: {error}") from error
        return output.getvalue()


def _converted(script: ops.MigrationScript, dialect: Dialect) -> list[str]:
    """The columns whose type changes: the conversion may round values without an error."""
    tables = () if script.upgrade_ops is None else script.upgrade_ops.ops
    return [
        f"{one.table_name}.{one.column_name} changes from "
        f"{one.existing_type.compile(dialect).lower()} to {one.modify_type.compile(dialect).lower()}"
        for table in tables
        if isinstance(table, ops.ModifyTableOps)
        for one in table.ops
        if isinstance(one, ops.AlterColumnOp)
        and one.modify_type is not None
        and one.existing_type is not None
    ]
