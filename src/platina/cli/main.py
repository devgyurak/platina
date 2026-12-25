"""``platina internal-schema print | apply | version`` (#63) and ``platina expire-runs`` (#22)."""

import argparse
import sys
from collections.abc import Sequence
from datetime import timedelta

from platina.core.errors import PlatinaError
from platina.migrate import apply_internal_schema, expire_runs, internal_schema_version
from platina.sql.dialects.postgresql.internal import BEGIN, VERSION, grants, internal_schema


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


def _expire(options: argparse.Namespace) -> str:
    days = min(max(options.days, 0), timedelta.max.days)
    count = expire_runs(options.dsn, older_than=timedelta(days=days))
    return f"removed {count} run(s) older than {options.days} day(s)\n"


_COMMANDS = {
    "print": _print,
    "apply": _apply,
    "version": _version,
    "expire-runs": _expire,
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
    for one in (applying, showing, expiring):
        one.add_argument(
            "--dsn",
            default="",
            help="the database; without it, libpq's environment variables (PGHOST, PGDATABASE, "
            "PGPASSWORD, ...), which keep a password out of the process list",
        )
    return parser
