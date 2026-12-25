"""``platina internal-schema print | apply | version`` (#63), ``platina expire-runs`` (#22),
``platina expire-events`` (#23), ``platina migrate new | up | down | status`` (#25), ``platina gen``
(#24), ``platina check`` (#26), ``platina work`` and ``platina consumers`` (#31), ``platina jobs`` and
``platina expire-jobs`` (#32)."""

import argparse
import signal
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import anyio

from platina.app.project import Project, project
from platina.cli.checking import check_project
from platina.cli.needs import needs
from platina.codegen import check, generate, placeholders
from platina.core.errors import PlatinaError, UsageError
from platina.migrate import (
    apply_internal_schema,
    consumers,
    count_jobs,
    dead_jobs,
    expire_events,
    expire_jobs,
    expire_runs,
    forget_consumer,
    internal_schema_version,
    retry_job,
    skip_events,
    skip_job,
)
from platina.sql.dialects.postgresql.internal import BEGIN, VERSION, grants, internal_schema

if TYPE_CHECKING:
    from platina.app import App
    from platina.core.schema.entities import EntityMap
    from platina.migrate.commands import Migrations


def main(argv: Sequence[str] | None = None, /) -> int:
    """Run one command and return the exit status."""
    options = _parser().parse_args(argv)
    try:
        sys.stdout.write(_COMMANDS[options.command](options))
    except PlatinaError as error:
        sys.stderr.write("\n".join([str(error), *getattr(error, "__notes__", ())]) + "\n")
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


def _expire_jobs(options: argparse.Namespace) -> str:
    count = expire_jobs(options.dsn, older_than=_age(options))
    return f"removed {count} job(s) done more than {options.days} day(s) ago\n"


def _work(options: argparse.Namespace) -> str:
    app = project(Path.cwd()).load()
    app.seal()
    anyio.run(_until_told_to_end, app, options.poll, options.jobs)
    return "the worker has ended\n"


async def _until_told_to_end(app: App, poll: str, jobs: int) -> None:
    """Cancelling is safe at any moment: a consumer's place says what has been applied, and a job
    that was cut off is given back."""
    stopped: PlatinaError | None = None
    async with app, anyio.create_task_group() as group:

        async def listen() -> None:
            with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                async for _ in signals:
                    group.cancel_scope.cancel()

        group.start_soon(listen)
        try:
            await app.work(poll=poll, jobs=jobs)
        except PlatinaError as error:
            stopped = error
        group.cancel_scope.cancel()
    if stopped is not None:
        raise stopped


def _list_consumers(options: argparse.Namespace) -> str:
    lines = [
        f"{one.name}: {one.waiting} event(s) to go"
        + ("" if one.lag is None else f", the oldest {one.lag.total_seconds():.0f}s old")
        for one in consumers(options.dsn)
    ]
    return "".join(f"{line}\n" for line in lines) or "no consumer has begun\n"


def _forget(options: argparse.Namespace) -> str:
    forget_consumer(options.dsn, options.name)
    return f"removed the consumer {options.name}\n"


def _skip(options: argparse.Namespace) -> str:
    """The name is checked: a consumer that nobody runs would keep every event from now on."""
    registry = project(Path.cwd()).load().seal()
    declared = [one.name for one in registry.projections.consumed]
    declared += [one.name for one in registry.processes]
    if options.name not in declared:
        raise UsageError(
            f"the app has no async projection and no handler {options.name!r}",
            hint=f"it has {', '.join(declared) or 'none'}",
        )
    skip_events(options.dsn, options.name)
    return f"{options.name} begins after the events of now\n"


def _count_jobs(options: argparse.Namespace) -> str:
    lines = [
        f"{one.handler}: {one.waiting} waiting"
        + ("" if one.oldest is None else f", the oldest {one.oldest.total_seconds():.0f}s old")
        + (f"; {one.dead} dead" if one.dead else "")
        + (f", {one.blocked} blocked by them" if one.blocked else "")
        for one in count_jobs(options.dsn)
    ]
    return "".join(f"{line}\n" for line in lines) or "every job is done\n"


def _dead_jobs(options: argparse.Namespace) -> str:
    lines = [
        f"{one.job}  {one.handler}  {one.key or '-'}  after {one.failures} failure(s), "
        f"{one.age.total_seconds():.0f}s ago: {one.error}"
        for one in dead_jobs(options.dsn)
    ]
    return "".join(f"{line}\n" for line in lines) or "no job is dead\n"


def _retry_job(options: argparse.Namespace) -> str:
    retry_job(options.dsn, options.job, reason=options.reason)
    return f"job {options.job} is tried again\n"


def _skip_job(options: argparse.Namespace) -> str:
    skip_job(options.dsn, options.job, reason=options.reason)
    return f"job {options.job} is skipped\n"


def _new(options: argparse.Namespace) -> str:
    return _migrations(options).new(options.message)


def _up(options: argparse.Namespace) -> str:
    return _migrations(options).up(options.revision, sql=options.sql)


def _down(options: argparse.Namespace) -> str:
    return _migrations(options).down(options.revision)


def _status(options: argparse.Namespace) -> str:
    return f"the database is at {_migrations(options).current()}\n"


def _check(options: argparse.Namespace) -> str:
    found = project(Path.cwd())
    compares = options.dsn is not None or found.migrations is not None
    return check_project(found, (options.dsn or "") if compares and not options.offline else None)


def _gen(options: argparse.Namespace) -> str:
    found = project(Path.cwd())
    app, entities = _declared(found)
    if options.check:
        return check(app.modules, entities)
    if options.existing or found.migrations is None:
        return generate(app.modules, entities, options.dsn)
    try:
        from platina.migrate.scratch import migrated_database
    except ModuleNotFoundError as error:
        raise needs(error) from error
    with migrated_database(options.dsn, entities, found.migrations) as scratch:
        return generate(app.modules, entities, scratch)


def _declared(found: Project) -> tuple[App, EntityMap]:
    """The app and what it declares. A module of ``platina gen`` may be missing or older than the
    code that imports it: its tables come from the migrations, and those from the declarations."""
    with placeholders():
        app = found.load()
        return app, app.seal().entities


def _migrations(options: argparse.Namespace) -> Migrations:
    try:
        from platina.migrate.commands import Migrations
    except ModuleNotFoundError as error:
        raise needs(error) from error
    found = project(Path.cwd())
    if found.migrations is None:
        raise UsageError(
            "the project has no folder for migrations",
            hint='add `migrations = "migrations"` under [tool.platina] in pyproject.toml',
        )
    _, entities = _declared(found)
    return Migrations(entities, found.migrations, options.dsn)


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
    "expire-jobs": _expire_jobs,
    "count-jobs": _count_jobs,
    "dead": _dead_jobs,
    "retry-job": _retry_job,
    "skip-job": _skip_job,
    "work": _work,
    "list": _list_consumers,
    "forget": _forget,
    "skip": _skip,
    "gen": _gen,
    "check": _check,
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
    working = groups.add_parser(
        "work",
        help="write the async projections, call the @process handlers and run the use cases of "
        "then(...), until a signal",
    )
    working.add_argument(
        "--poll", default="1s", help="how often it looks for new events (default: %(default)s)"
    )
    working.add_argument(
        "--jobs",
        type=int,
        default=10,
        help="how many jobs of one handler run at a time (default: %(default)s)",
    )
    consuming = groups.add_parser(
        "consumers", help="where the async projections and the handlers are in the event log"
    ).add_subparsers(dest="command", required=True)
    listing = consuming.add_parser("list", help="name them and what they have not applied")
    skipping = consuming.add_parser(
        "skip", help="put one behind every event of now, which its read model has already"
    )
    removing = consuming.add_parser(
        "forget", help="remove one that no app declares any more, or to begin again from the start"
    )
    for one in (skipping, removing):
        one.add_argument("name", help="module and function, as `list` prints it")
    ending = groups.add_parser(
        "expire-jobs", help="remove jobs that were done long ago; run it regularly"
    )
    ending.add_argument("--days", type=int, required=True, help="how long they are kept")
    deciding = groups.add_parser(
        "jobs", help="what then(...) and the @process handlers have still to do"
    ).add_subparsers(required=True)
    counting = deciding.add_parser("list", help="count it by handler")
    counting.set_defaults(command="count-jobs")
    burying = deciding.add_parser("dead", help="list the jobs that failed for good")
    retrying = deciding.add_parser("retry", help="try a dead job again")
    retrying.set_defaults(command="retry-job")
    leaving = deciding.add_parser("skip", help="let a dead job be; the later ones of its key go on")
    leaving.set_defaults(command="skip-job")
    burying.set_defaults(command="dead")
    for one in (retrying, leaving):
        one.add_argument("job", type=int, help="its number, as `dead` prints it")
        one.add_argument("--reason", required=True, help="why; it stays with the job")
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
    generating = groups.add_parser(
        "gen", help="write typed functions from the .sql files in the app's `queries` folders"
    )
    generating.add_argument(
        "--check", action="store_true", help="write nothing and fail if one is out of date"
    )
    generating.add_argument(
        "--existing",
        action="store_true",
        help="take the tables from the database as it is; without it, a project with migrations "
        "gets them from a new database on the same server, which is dropped again",
    )
    checking = groups.add_parser(
        "check",
        help="seal the app, and compare its generated queries and the tables of the database "
        "with what it declares",
    )
    where = checking.add_mutually_exclusive_group()
    where.add_argument(
        "--dsn",
        help="the database; without it, a project with migrations takes libpq's environment "
        "variables, and any other compares no database",
    )
    where.add_argument("--offline", action="store_true", help="compare no database")
    migrating_too = (writing, upgrading, downgrading, status)
    consumers_too = (listing, skipping, removing, ending, counting, burying, retrying, leaving)
    for one in (
        applying,
        showing,
        expiring,
        forgetting,
        generating,
        *consumers_too,
        *migrating_too,
    ):
        one.add_argument(
            "--dsn",
            default="",
            help="the database; without it, libpq's environment variables (PGHOST, PGDATABASE, "
            "PGPASSWORD, ...), which keep a password out of the process list",
        )
    return parser
