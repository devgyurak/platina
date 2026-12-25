"""Holding a cancellation back while the database must be left in a known state (engine rule 4).

The async modules use ``shielded``; in the sync ones, which nothing cancels, the generator
(``tools/syncgen.py``) writes ``unshielded`` in its place.
"""

from collections.abc import Generator
from contextlib import contextmanager, nullcontext

import anyio


@contextmanager
def shielded() -> Generator[None]:
    """What runs inside ends before a cancellation from an anyio scope arrives.

    A native ``task.cancel()`` is not held back. psycopg then cancels the running statement, and
    the transaction still commits as a whole or not at all.
    """
    with anyio.CancelScope(shield=True):
        yield


def unshielded() -> nullcontext[None]:
    return nullcontext()
