"""What a command says without the extra it needs."""

from platina.core.errors import UsageError


def needs(error: ModuleNotFoundError, /) -> UsageError:
    return UsageError(
        f"this command needs {error.name}, which is not installed",
        hint="install `platina[migrate]`",
    )
