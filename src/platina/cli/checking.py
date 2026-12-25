"""``platina check``: what can be known to be wrong before the app serves (design 3.7, 10.9)."""

from types import ModuleType

from platina.cli.needs import needs
from platina.cli.project import Project
from platina.codegen import check, placeholders
from platina.codegen.packages import GENERATED, MODULE
from platina.core.errors import DatabaseError, PlatinaError, UsageError
from platina.core.schema.entities import EntityMap

_UNREACHABLE = (
    "name the database with `--dsn` or libpq's environment variables (`PGHOST`, ...), or leave it "
    "out with `--offline`"
)


def check_project(found: Project, dsn: str | None, /) -> str:
    """Seal the app, look for generated queries that are out of date and, unless ``dsn`` is
    ``None``, compare the tables of the database. A ``SealError`` is raised at once, as nothing
    else can be said about such an app; the rest is reported together, also when the database does
    not answer."""
    try:
        with placeholders(only_missing=True):
            app = found.load()
            entities = app.seal().entities
    except PlatinaError as error:
        missing = _not_generated(error)
        if missing is None:
            raise
        raise UsageError(
            f"the app uses a query that is not generated: {missing}",
            hint="write it in the package's `queries` folder, run `platina gen` and commit what it "
            "writes",
        ) from error
    count = len(entities.entities)
    lines = [f"{found.app}: {count} {'entity' if count == 1 else 'entities'}, sealed\n"]
    notes: list[tuple[str, str]] = []
    problems: list[tuple[str, str]] = []
    hints: list[str] = []
    more = 0  # details that say where a problem is
    try:
        lines.append(check(app.modules, entities))
    except UsageError as error:
        problems += [("Queries", error.args[0]), *error.details]
        more = len(error.details)
        hints.append(error.hint or "")
    if dsn is not None:
        try:
            differences, undeclared = _drift(found, entities, dsn)
        except DatabaseError as error:
            hint = error.hint if error.sqlstate else _UNREACHABLE
            raise UsageError(
                f"{found.app} has {len(problems) - more + 1} problem(s)",
                details=(*problems, ("Database", str(error.args[0]).strip())),
                hint="; ".join(one for one in (*hints, hint) if one) or None,
            ) from error
        notes += [("Note", f"no entity declares the table {name}") for name in undeclared]
        lines += [f"{text}\n" for _, text in notes]
        problems += [("Database", one) for one in differences]
        if not differences:
            lines.append("the database is as declared\n")
        elif found.migrations is not None:
            hints.append(
                "`platina migrate up` applies the migrations, `platina migrate new` "
                "writes what is missing in them"
            )
    if problems:
        raise UsageError(
            f"{found.app} has {len(problems) - more} problem(s)",
            details=(*problems, *notes),
            hint="; ".join(hints) or None,
        )
    return "".join(lines)


def _not_generated(error: BaseException | None) -> ImportError | AttributeError | None:
    """The import or use of a name that a generated module does not have, if that is what failed."""
    while error is not None:
        if isinstance(error, ImportError) and GENERATED in f"{error.name}".split("."):
            return error
        if (
            isinstance(error, AttributeError)
            and isinstance(error.obj, ModuleType)
            and error.obj.__name__.endswith(f".{GENERATED}.{MODULE}")
        ):
            return error
        error = error.__cause__
    return None


def _drift(
    found: Project, entities: EntityMap, dsn: str
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        from platina.migrate.drift import compare_schema
    except ModuleNotFoundError as error:
        raise needs(error) from error
    drift = compare_schema(dsn, entities, migrated=found.migrations is not None)
    return drift.differences, drift.undeclared
