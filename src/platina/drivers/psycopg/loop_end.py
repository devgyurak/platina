"""Closing a pool whose event loop ends first (#21)."""

import asyncio
from collections.abc import Callable
from contextlib import suppress

from anyio.lowlevel import EventLoopToken

from platina.drivers.psycopg.async_ import AsyncPsycopgDriver


def is_over(loop: EventLoopToken, /) -> bool:
    """Whether ``loop`` was closed. One that was closed without cancelling its tasks
    (``run_until_complete``, then ``close``) never told ``close_with_loop`` so."""
    native = loop.native_token
    return isinstance(native, asyncio.AbstractEventLoop) and native.is_closed()


def close_with_loop(driver: AsyncPsycopgDriver, ended: Callable[[], None], /) -> Callable[[], None]:
    """Close ``driver`` when the running loop ends, and call ``ended`` before that. The function
    that is returned calls this off, for a driver that is closed in time.

    ``asyncio.run`` cancels the tasks that are left and waits for them. A worker of ``psycopg_pool``
    that is cancelled while it connects goes on to wait for its next task, which nobody will give it,
    so the program would never end. A task of our own is cancelled as well, and closes the pool,
    which tells every worker to stop."""
    loop = asyncio.get_running_loop()
    called_off = loop.create_future()

    async def keep() -> None:
        try:
            await called_off
        except asyncio.CancelledError:
            ended()
            with suppress(Exception):
                await driver.drain()  # `close()` fails at the cancelled workers, before these
            with suppress(Exception):
                await driver.close()
            raise

    task = loop.create_task(keep(), name="platina-close-with-loop")

    def call_off() -> None:
        if not task.done() and not called_off.done():
            called_off.set_result(None)

    return call_off
