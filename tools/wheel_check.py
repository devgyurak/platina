"""Install the built wheel into an empty environment and run the quickstart with it (#30).

What a user gets is not what the tests import: a module left out of the wheel, a dependency only
the development groups have, or a missing entry point shows here only.

Usage, with a PostgreSQL to connect to (``make db-up``)::

    python -m tools.wheel_check [--dsn DSN]

Builds the wheel, creates a database of its own and runs the commands of the README's quickstart
outside the checkout, with the wheel in the place of the checkout it installs. Exits 1 with the
output of the step that failed.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parent.parent
QUICKSTART = ROOT / "examples" / "quickstart.py"
README = ROOT / "README.md"
DEFAULT_DSN = "postgresql://platina:platina@localhost:26432/platina"
EXPECTED = "already done: False, then True\na new request to pay it is refused\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.wheel_check")
    parser.add_argument("--dsn", default=os.environ.get("PLATINA_TEST_DSN", DEFAULT_DSN))
    server: str = parser.parse_args(argv).dsn
    name = f"platina_test_{uuid.uuid4().hex}"
    with tempfile.TemporaryDirectory() as folder, psycopg.connect(server, autocommit=True) as conn:
        identifier = sql.Identifier(name)
        conn.execute(sql.SQL("CREATE DATABASE {}").format(identifier))
        try:
            printed = _run_quickstart(Path(folder), make_conninfo(server, dbname=name))
        except subprocess.CalledProcessError as error:
            sys.stderr.write(f"{error}\n{error.stdout}{error.stderr}")
            return 1
        finally:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(identifier))
    if not printed.endswith(EXPECTED):
        sys.stderr.write(
            f"the quickstart printed {printed!r}, which does not end in {EXPECTED!r}\n"
        )
        return 1
    print("wheel_check: the installed wheel runs the quickstart")
    return 0


def _run_quickstart(folder: Path, dsn: str) -> str:
    _run(folder, "uv", "build", "--wheel", "--out-dir", str(folder), str(ROOT))
    (wheel,) = folder.glob("*.whl")
    _run(folder, "uv", "venv", "--python", sys.executable, "env")
    installed = folder / "env" / "bin"
    python = str(installed / "python")
    _run(folder, "uv", "pip", "install", "--python", python, str(wheel), "psycopg[binary]")
    shutil.copy(QUICKSTART, folder)
    path = f"{installed}{os.pathsep}{os.environ['PATH']}"
    script = "\n".join(["set -e", *commands(README.read_text(encoding="utf-8"))])
    return _run(folder, "sh", "-c", script, DATABASE_URL=dsn, PATH=path)


def commands(readme: str) -> list[str]:
    """What the quickstart of the README says after the package is installed and the database is
    named."""
    section = readme.partition("\n## Quickstart\n")[2].partition("\n## ")[0]
    block = section.partition("```bash\n")[2].partition("```")[0].splitlines()
    named = [at for at, line in enumerate(block) if line.startswith("export DATABASE_URL=")]
    if len(named) != 1 or not block[named[0] + 1 :]:
        raise SystemExit("wheel_check: the README's quickstart names no database, or runs nothing")
    return block[named[0] + 1 :]


def _run(folder: Path, *command: str, **environment: str) -> str:
    """Run ``command`` in ``folder`` without this project's own environment."""
    kept = {key: value for key, value in os.environ.items() if key not in _OURS}
    done = subprocess.run(
        command, cwd=folder, env=kept | environment, capture_output=True, text=True, check=True
    )
    return done.stdout


_OURS = {"VIRTUAL_ENV", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT"}

if __name__ == "__main__":
    raise SystemExit(main())
