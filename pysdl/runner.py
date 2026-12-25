"""Entry point for programs with a single root process."""

from __future__ import annotations

import asyncio
from typing import Any

from pysdl.process import SdlProcess
from pysdl.system import ErrorHook, SdlSystem


def run(
    process_type: type[SdlProcess],
    config_data: Any | None = None,
    *,
    on_error: ErrorHook | None = None,
) -> None:
    """Create a system with one root process, and run it until it is stopped.

    The root process can create others with spawn(). Any process ends the program
    with self._system.stop().

    This starts an asyncio event loop. In a program that already has one, create
    an SdlSystem and await its run() method instead.

    Args:
        process_type: Class of the root process
        config_data: Optional configuration data for the root process
        on_error: Called when a signal handler raises, as in SdlSystem

    Raises:
        RuntimeError: If called while an asyncio event loop is running
    """

    async def main() -> None:
        system = SdlSystem(on_error=on_error)
        await process_type.create(None, config_data, system=system)
        await system.run()

    asyncio.run(main())
