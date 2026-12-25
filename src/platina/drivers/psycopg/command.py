"""One statement on a connection of its own, for what no pool or transaction can run
(``CREATE DATABASE``)."""

from __future__ import annotations

import psycopg

from platina.drivers.interface import SessionUnavailable
from platina.drivers.psycopg._common import fault_of


def run_command(dsn: str, statement: str, /) -> None:
    """Run it, or raise ``SessionUnavailable`` at once with what the server said."""
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(statement.encode())
    except psycopg.Error as error:
        raise SessionUnavailable(fault_of(error)) from error
