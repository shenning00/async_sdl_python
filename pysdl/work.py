"""Work that runs in the background while processes handle signals."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any

from pysdl.exceptions import SdlError
from pysdl.logger import SdlLogger
from pysdl.signal import SdlSignal
from pysdl.system_signals import SdlWorkFailedSignal

if TYPE_CHECKING:
    from pysdl.process import SdlProcess


class SdlWork:
    """Work started with SdlProcess.start_work(). Pass it to stop_work() to stop it."""

    def __init__(self, process: SdlProcess, reply: type[SdlSignal]) -> None:
        self._process = process
        self._reply = reply
        self._future: asyncio.Future[Any] | None = None
        # The signal with the outcome, once it has been sent
        self._signal: SdlSignal | None = None
        self._stopped = False

    def _start(self, awaitable: Awaitable[Any]) -> None:
        self._future = asyncio.ensure_future(awaitable)
        self._future.add_done_callback(self._finished)

    def _finished(self, future: asyncio.Future[Any]) -> None:
        self._process._works.discard(self)
        # Reading the exception also keeps asyncio from logging it
        error = None if future.cancelled() else future.exception()
        if self._stopped:
            if error is not None:
                SdlLogger.warning(
                    f"Work of {self._process} failed after it was stopped: {error!r}"
                )
            return

        if future.cancelled():
            error = SdlError("Background work was cancelled")
        if error is None:
            try:
                self._signal = self._reply.create(future.result())
            except Exception as e:
                error = e
        if error is not None:
            self._signal = SdlWorkFailedSignal(error, self._reply)
        assert self._signal is not None
        self._process._system._post(self._process, self._signal)

    def _stop(self) -> None:
        self._stopped = True
        if self._future is not None:
            self._future.cancel()
        if self._signal is not None:
            self._signal._cancelled = True


def discard(awaitable: Awaitable[Any]) -> None:
    """Dispose of work that will not be started."""
    if inspect.iscoroutine(awaitable):
        awaitable.close()  # Otherwise Python warns that it was never awaited
    elif isinstance(awaitable, asyncio.Future):
        awaitable.cancel()
