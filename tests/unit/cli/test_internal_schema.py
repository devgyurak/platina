"""``platina internal-schema`` without a database (#63)."""

import pytest

from platina.cli import main
from platina.core.errors import UsageError
from platina.sql.dialects.postgresql.internal import VERSION, internal_schema


@pytest.mark.thread_unsafe(reason="capsys captures the whole process")
def test_print_writes_one_transaction_with_the_grants(capsys):
    # when
    status = main(["internal-schema", "print", "--grant-to", 'app"s 5%'])
    # then
    script = capsys.readouterr().out
    assert status == 0
    assert script.startswith("BEGIN ISOLATION LEVEL READ COMMITTED;\nSELECT pg_advisory_xact_lock(")
    assert "CREATE TABLE platina_internal.run_claim" in script
    assert 'GRANT USAGE ON SCHEMA platina_internal TO "app""s 5%";' in script
    assert script.endswith("COMMIT;\n")


@pytest.mark.thread_unsafe(reason="capsys captures the whole process")
@pytest.mark.parametrize("argv", [[], ["internal-schema"], ["internal-schema", "drop"]])
def test_an_unknown_command_is_refused(argv, capsys):
    # when
    with pytest.raises(SystemExit) as raised:
        main(argv)
    # then
    assert raised.value.code == 2
    assert "usage: platina" in capsys.readouterr().err


@pytest.mark.thread_unsafe(reason="capsys captures the whole process")
def test_a_failure_goes_to_stderr_and_never_repeats_the_database(capsys):
    # when
    status = main(["internal-schema", "version", "--dsn", "password=secret oops"])
    # then
    written = capsys.readouterr()
    assert (status, written.out) == (1, "")
    assert "not a connection string that libpq can read" in written.err
    assert "secret" not in written.err


@pytest.mark.parametrize("version", [0, VERSION + 1])
def test_a_version_that_was_never_shipped_is_refused(version):
    # when / then
    with pytest.raises(UsageError, match=f"versions 1 to {VERSION}"):
        internal_schema(version)
