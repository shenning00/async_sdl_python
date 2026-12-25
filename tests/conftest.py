"""Shared test fixtures."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from pysdl.system import SdlSystem

RunUntil = Callable[[SdlSystem, Callable[[], Any]], Awaitable[None]]


@pytest.fixture
def run_until() -> RunUntil:
    """Run a system's real event loop until a condition holds, then stop it.

    Handler exceptions are logged by the system, not raised, so tests must
    check recorded results after this returns rather than assert in handlers.
    """

    async def _run_until(system: SdlSystem, condition: Callable[[], Any]) -> None:
        async def poll() -> None:
            while not condition():  # noqa: ASYNC110 - condition is arbitrary
                await asyncio.sleep(0.001)

        runner = asyncio.create_task(system.run())
        try:
            await asyncio.wait_for(poll(), 2)
        except asyncio.TimeoutError:
            pytest.fail("condition not reached within 2 seconds")
        finally:
            system.stop()
            await asyncio.wait_for(runner, 2)

    return _run_until
