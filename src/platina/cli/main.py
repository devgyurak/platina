"""``platina internal-schema print | apply | version`` (#63), ``platina expire-runs`` (#22),
``platina expire-events`` (#23) and ``platina migrate new | up | down | status`` (#25)."""

import argparse
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from platina.cli.project import project
from platina.core.errors import PlatinaError, UsageError
from platina.migrate import (
    apply_internal_schema,
    expire_events,
    expire_runs,
    internal_schema_version,
)
from platina.sql.dialects.postgresql.internal import BEGIN, VERSION, grants, internal_schema

if TYPE_CHECKING:
    from platina.migrate.commands import Migrations


def main(argv: Sequence[str] | None = None, /) -> int:
    """Run one command and return the exit status."""
    options = _parser().parse_args(argv)
    try:
        sys.stdout.write(_COMMANDS[options.command](options))
    except PlatinaError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


def _print(options: argparse.Namespace) -> str:
    granted = grants(options.grant_to) if options.grant_to is not None else ()
    statements = (BEGIN, *internal_schema(), *granted, "COMMIT")
    return "".join(f"{one};\n" for one in statements)


def _apply(options: argparse.Namespace) -> str:
    found = apply_internal_schema(options.dsn, grant_to=options.grant_to)
    return f"the internal schema is at version {found}\n"


def _version(options: argparse.Namespace) -> str:
    found = internal_schema_version(options.dsn)
    has = "no internal schema" if found is None else f"version {found}"
    return f"the database has {has}; this release ships version {VERSION}\n"


def _age(options: argparse.Namespace) -> timedelta:
    return timedelta(days=min(max(options.days, 0), timedelta.max.days))


def _expire(options: argparse.Namespace) -> str:
    count = expire_runs(options.dsn, older_than=_age(options))
    return f"removed {count} run(s) older than {options.days} day(s)\n"


def _expire_events(options: argparse.Namespace) -> str:
    count = expire_events(options.dsn, older_than=_age(options))
    return f"removed {count} event(s) older than {options.days} day(s)\n"


def _new(options: argparse.Namespace) -> str:
    return _migrations(options).new(options.message)


def _up(options: argparse.Namespace) -> str:
    return _migrations(options).up(options.revision, sql=options.sql)


def _down(options: argparse.Namespace) -> str:
    return _migrations(options).down(options.revision)


def _status(options: argparse.Namespace) -> str:
    return f"the database is at {_migrations(options).current()}\n"


def _migrations(options: argparse.Namespace) -> Migrations:
    try:
        from platina.migrate.commands import Migrations
    except ModuleNotFoundError as error:
        raise UsageError(
            f"platina migrate needs {error.name}", hint="install `platina[migrate]`"
        ) from error
    found = project(Path.cwd())
    if found.migrations is None:
        raise UsageError(
            "the project has no folder for migrations",
            hint='add `migrations = "migrations"` under [tool.platina] in pyproject.toml',
        )
    return Migrations(found.load().seal().entities, found.migrations, options.dsn)


_COMMANDS = {
    "new": _new,
    "up": _up,
    "down": _down,
    "status": _status,
    "print": _print,
    "apply": _apply,
    "version": _version,
    "expire-runs": _expire,
    "expire-events": _expire_events,
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="platina")
    groups = parser.add_subparsers(dest="command", required=True)
    group = groups.add_parser(
        "internal-schema", help="the tables Platina keeps for itself, such as the run IDs"
    )
    commands = group.add_subparsers(dest="command", required=True)
    printing = commands.add_parser(
        "print", help="write the SQL that creates or upgrades them, as one transaction"
    )
    applying = commands.add_parser("apply", help="create or upgrade them")
    showing = commands.add_parser("version", help="say which version the database has")
    for one in (printing, applying):
        one.add_argument("--grant-to", metavar="ROLE", help="the role the application connects as")
    expiring = groups.add_parser(
        "expire-runs", help="remove old run IDs and stored results; run it regularly"
    )
    expiring.add_argument(
        "--days",
        type=int,
        required=True,
        help="how long they are kept: longer than any client repeats a request with one key",
    )
    forgetting = groups.add_parser(
        "expire-events", help="remove old events from the event log; run it regularly"
    )
    forgetting.add_argument("--days", type=int, required=True, help="how long they are kept")
    migrating = groups.add_parser(
        "migrate", help="the tables of the entities, as Alembic migrations"
    ).add_subparsers(dest="command", required=True)
    writing = migrating.add_parser(
        "new", help="write the migration from what the database has to what the entities declare"
    )
    writing.add_argument("message", help="what it does: the name of the file")
    upgrading = migrating.add_parser("up", help="apply the migrations")
    upgrading.add_argument("revision", nargs="?", default="head", help="the last one to apply")
    upgrading.add_argument("--sql", action="store_true", help="write the SQL, apply nothing")
    downgrading = migrating.add_parser("down", help="take migrations back")
    downgrading.add_argument("revision", help="the one to go back to; -1 takes the last one back")
    status = migrating.add_parser("status", help="say which migration the database is at")
    for one in (applying, showing, expiring, forgetting, writing, upgrading, downgrading, status):
        one.add_argument(
            "--dsn",
            default="",
            help="the database; without it, libpq's environment variables (PGHOST, PGDATABASE, "
            "PGPASSWORD, ...), which keep a password out of the process list",
        )
    return parser
