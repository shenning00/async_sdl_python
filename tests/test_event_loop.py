"""Tests that an idle system wakes up when there is work, and only then."""

from __future__ import annotations

import asyncio
import os
import signal
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import pytest

from pysdl import SdlProcess, SdlSignal, SdlSystem, SdlTimer, on, start

# Well below the longest time that an idle system sleeps without a wake-up
PROMPT = 0.4


class Ping(SdlSignal):
    """Test signal."""


class Tick(SdlTimer):
    """Test timer."""


class Recorder(SdlProcess):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.received: list[SdlSignal] = []
        self.event = asyncio.Event()

    @on(start, Ping)
    @on(start, Tick)
    async def record(self, received: SdlSignal) -> None:
        self.received.append(received)
        self.event.set()


async def while_idle(
    action: Callable[[SdlSystem, Recorder], Awaitable[None]],
) -> Recorder:
    """Run the action while the system is idle, then wait for a delivery."""
    system = SdlSystem()
    recorder = await Recorder.create(None, system=system)
    runner = asyncio.create_task(system.run())
    try:
        await asyncio.sleep(0.05)
        await action(system, recorder)
        await asyncio.wait_for(recorder.event.wait(), PROMPT)
        system.stop()
        assert await asyncio.wait_for(runner, PROMPT) is True
    finally:
        runner.cancel()
    return recorder


class TestWakeUp:
    async def test_signal(self) -> None:
        async def action(_: SdlSystem, recorder: Recorder) -> None:
            await recorder.output(Ping.create(), recorder)

        await while_idle(action)

    async def test_new_timer(self) -> None:
        async def action(_: SdlSystem, recorder: Recorder) -> None:
            recorder.start_timer(Tick, delay=0.02)

        await while_idle(action)

    async def test_timer_due_before_the_one_waited_for(self) -> None:
        async def action(_: SdlSystem, recorder: Recorder) -> None:
            late = Tick.create()
            late.set_appcorr(1)
            recorder.start_timer(late, delay=60)
            await asyncio.sleep(0.05)
            recorder.start_timer(Tick, delay=0.02)

        recorder = await while_idle(action)
        assert [t.appcorr() for t in recorder.received] == [0]  # type: ignore[attr-defined]

    async def test_stop_from_thread(self) -> None:
        system = SdlSystem()
        runner = asyncio.create_task(system.run())
        await asyncio.sleep(0.05)
        thread = threading.Thread(target=system.stop)
        thread.start()
        assert await asyncio.wait_for(runner, PROMPT) is True
        thread.join()

    @pytest.mark.skipif(os.name != "posix", reason="needs setitimer")
    async def test_stop_from_signal_handler(self) -> None:
        system = SdlSystem()
        previous = signal.signal(signal.SIGALRM, lambda *_: system.stop())
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.05)
            began = time.monotonic()
            assert await system.run() is True
            assert time.monotonic() - began < PROMPT
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    async def test_stop_before_run(self) -> None:
        system = SdlSystem()
        system.stop()
        assert await asyncio.wait_for(system.run(), PROMPT) is True

    @patch("pysdl.system._MAX_SLEEP", 0.1)
    async def test_clock_change_is_noticed(self) -> None:
        """A long timer must not oversleep if the clock is moved forward."""
        system = SdlSystem()
        recorder = await Recorder.create(None, system=system)
        tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
        recorder.start_timer(Tick, at=tomorrow)
        runner = asyncio.create_task(system.run())
        await asyncio.sleep(0.05)
        with patch("pysdl.system.time", return_value=tomorrow.timestamp() + 1):
            await asyncio.wait_for(recorder.event.wait(), PROMPT)
        system.stop()
        await asyncio.wait_for(runner, PROMPT)

    async def test_run_can_be_cancelled_while_idle(self) -> None:
        system = SdlSystem()
        runner = asyncio.create_task(system.run())
        await asyncio.sleep(0.02)
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner
        system.stop()
        assert await asyncio.wait_for(system.run(), PROMPT) is True


class TestIdleCost:
    async def test_idle_system_does_not_poll(self) -> None:
        system = SdlSystem()
        recorder = await Recorder.create(None, system=system)
        recorder.start_timer(Tick, delay=60)
        with patch.object(system, "_expire", wraps=system._expire) as expire:
            asyncio.get_running_loop().call_later(0.3, system.stop)
            await system.run()
        assert expire.call_count <= 5

    async def test_timers_are_not_checked_until_due(self) -> None:
        system = SdlSystem()
        recorder = await Recorder.create(None, system=system)
        timer = recorder.start_timer(Tick, delay=60)
        with patch.object(timer, "_expire", wraps=timer._expire) as check:
            for _ in range(50):
                await recorder.output(Ping.create(), recorder)
            await recorder.output(Ping.create(), recorder)
            asyncio.get_running_loop().call_later(0.05, system.stop)
            await system.run()
        assert len(recorder.received) == 51
        assert check.call_count == 0

    async def test_unusable_timer_does_not_spin(self) -> None:
        system = SdlSystem()
        recorder = await Recorder.create(None, system=system)
        timer = recorder.start_timer(Tick, delay=0)
        with patch.object(timer, "_expire", side_effect=RuntimeError) as check:
            asyncio.get_running_loop().call_later(0.1, system.stop)
            await system.run()
        assert 1 <= check.call_count <= 110


class TestTimerLookup:
    async def make(self) -> tuple[SdlSystem, Recorder]:
        system = SdlSystem()
        return system, await Recorder.create(None, system=system)

    async def fire(self, system: SdlSystem) -> None:
        await system._expire(round(time.time() * 1000) + 3_600_000)
        while not system._get_queue().empty():
            await system._process_signal(await system._get_next_signal())

    async def test_restart_with_new_appcorr_replaces(self) -> None:
        system, recorder = await self.make()
        timer = recorder.start_timer(Tick, delay=1)
        timer.set_appcorr(7)
        recorder.start_timer(timer, delay=1)
        await self.fire(system)
        assert [t.appcorr() for t in recorder.received] == [7]  # type: ignore[attr-defined]

    async def test_stop_after_changing_appcorr(self) -> None:
        system, recorder = await self.make()
        timer = recorder.start_timer(Tick, delay=1)
        timer.set_appcorr(7)
        recorder.stop_timer(timer)
        await self.fire(system)
        assert recorder.received == []

    async def test_appcorr_changed_to_that_of_another_timer(self) -> None:
        system, recorder = await self.make()
        first = recorder.start_timer(Tick, delay=1)
        second = Tick.create()
        second.set_appcorr(1)
        recorder.start_timer(second, delay=60)
        first.set_appcorr(1)

        recorder.stop_timer(first)
        assert system.timer_map[recorder.pid()][0] is second

    async def test_timer_map_is_a_copy(self) -> None:
        system, recorder = await self.make()
        recorder.start_timer(Tick, delay=1)
        system.timer_map.clear()
        system.timer_map[recorder.pid()].clear()
        await self.fire(system)
        assert len(recorder.received) == 1

    async def test_handler_can_restart_received_timer(self) -> None:
        system, recorder = await self.make()
        recorder.start_timer(Tick, delay=1)
        await self.fire(system)
        recorder.start_timer(recorder.received[0], delay=1)  # type: ignore[type-var]
        await self.fire(system)
        assert len(recorder.received) == 2
        assert system.timer_map == {}

    async def test_many_timers_all_fire_once(self) -> None:
        system, recorder = await self.make()
        for number in range(500):
            timer = Tick.create()
            timer.set_appcorr(number)
            recorder.start_timer(timer, delay=number % 10)
        await self.fire(system)
        assert sorted(t.appcorr() for t in recorder.received) == list(range(500))  # type: ignore[attr-defined]
        assert system._queued_timers == {}

    async def test_later_timers_still_fire_after_first(self) -> None:
        system, recorder = await self.make()
        now = round(time.time() * 1000)
        for number in (1, 2, 3):
            timer = Tick.create()
            timer.set_appcorr(number)
            recorder.start_timer(
                timer,
                at=datetime.fromtimestamp((now + number * 1000) / 1000, timezone.utc),
            )
        counts = []
        for number in (0, 1, 2, 3):
            await system._expire(now + number * 1000)
            counts.append(system._get_queue().qsize() - 1)  # Without start signal
        assert counts == [0, 1, 2, 3]
