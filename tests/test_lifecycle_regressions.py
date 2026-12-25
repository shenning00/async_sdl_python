"""Regression tests for stopping, restarting, saved signals, and clock changes."""

from __future__ import annotations

import asyncio
import random
import sys
from datetime import datetime, timedelta, timezone
from time import time
from typing import Any
from unittest.mock import patch

import pytest

from pysdl import (
    SdlProcess,
    SdlSignal,
    SdlSingletonProcess,
    SdlStarSignal,
    SdlState,
    SdlStoppingSignal,
    SdlSystem,
    SdlTimer,
    on,
    star,
    start,
)


class Message(SdlSignal):
    """Application signal."""


class Go(SdlSignal):
    """Makes a Saver ready."""


class Tick(SdlTimer):
    """Application timer."""


class CatchAll(SdlProcess):
    """Handles everything, but not SdlStoppingSignal by name."""

    def __init__(
        self, parent_pid: str | None, config_data: Any = None, *, system: SdlSystem
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.received: list[SdlSignal] = []

    @on(star, SdlStarSignal)
    async def on_any(self, signal: SdlSignal) -> None:
        self.received.append(signal)


class CleanStop(CatchAll):
    """Also handles SdlStoppingSignal by name."""

    @on(star, SdlStoppingSignal)
    async def on_stopping(self, signal: SdlSignal) -> None:
        self.received.append(signal)


class Service(SdlSingletonProcess):
    """Records messages."""

    def __init__(
        self, parent_pid: str | None, config_data: Any = None, *, system: SdlSystem
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.received: list[Any] = []

    @on(start, Message)
    async def on_message(self, signal: SdlSignal) -> None:
        self.received.append(signal.data)


class Saver(SdlProcess):
    """Saves messages until it is told to go."""

    ready = SdlState()

    def __init__(
        self, parent_pid: str | None, config_data: Any = None, *, system: SdlSystem
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.received: list[tuple[Any, str | None]] = []

    @on(start, Message)
    async def keep(self, signal: SdlSignal) -> None:
        await self.save_signal(signal)

    @on(start, Go)
    async def go(self, _: SdlSignal) -> None:
        await self.next_state(self.ready)

    @on(ready, Message)
    async def on_message(self, signal: SdlSignal) -> None:
        self.received.append((signal.data, signal.src()))


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def drain(system: SdlSystem) -> None:
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


class TestStopWithCatchAll:
    async def test_process_is_stopped(self, system: SdlSystem) -> None:
        process = await CatchAll.create(None, system=system)
        await process.stop()
        await drain(system)

        assert process.pid() not in system.proc_map
        assert not any(isinstance(s, SdlStoppingSignal) for s in process.received)

    async def test_named_handler_still_decides(self, system: SdlSystem) -> None:
        process = await CleanStop.create(None, system=system)
        await process.stop()
        await drain(system)

        assert process.pid() in system.proc_map
        assert isinstance(process.received[-1], SdlStoppingSignal)


class TestSingletonRestart:
    async def restart(self, system: SdlSystem, old: Service) -> Service:
        old.terminate()
        new = await Service.create(None, system=system)
        assert new is not old
        assert new.pid() == old.pid()
        return new

    async def test_queued_signals_are_dropped(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        old = await Service.create(None, system=system)
        await old.output(Message.create("for old"), old)
        await old.stop()
        new = await self.restart(system, old)
        await new.output(Message.create("for new"), new)
        await drain(system)

        assert new.received == ["for new"]
        assert system.proc_map[new.pid()] is new
        assert "was for a stopped process" in caplog.text

    async def test_old_instance_cannot_stop_new_one(self, system: SdlSystem) -> None:
        old = await Service.create(None, system=system)
        new = await self.restart(system, old)
        new.start_timer(Tick, delay=60)

        old.terminate()
        await old.stop()
        await drain(system)

        assert system.proc_map[new.pid()] is new
        assert list(system.timer_map) == [new.pid()]


class TestSavedSignalOrder:
    async def test_saved_signals_come_before_waiting_ones(
        self, system: SdlSystem
    ) -> None:
        saver = await Saver.create(None, system=system)
        sender = await CatchAll.create(None, system=system)
        for signal in (
            Message.create(1),
            Message.create(2),
            Go.create(),
            Message.create(3),
        ):
            await sender.output(signal, saver)
        await drain(system)

        assert saver.received == [(n, sender.pid()) for n in (1, 2, 3)]

    async def test_state_change_outside_a_handler_wakes_the_system(
        self, system: SdlSystem, run_until: Any
    ) -> None:
        saver = await Saver.create(None, system=system)
        await saver.output(Message.create(1), saver)

        async def make_ready() -> None:
            await asyncio.sleep(0.05)
            await saver.next_state(saver.ready)

        task = asyncio.create_task(make_ready())
        await run_until(system, lambda: saver.received)
        await task
        assert [data for data, _ in saver.received] == [1]


class TestClockChange:
    async def test_delay_ignores_the_system_clock(
        self, system: SdlSystem, run_until: Any
    ) -> None:
        process = await CatchAll.create(None, system=system)
        process.start_timer(Tick, delay=0.05)
        with patch("pysdl.system.time", return_value=time() - 3600):
            await run_until(
                system, lambda: any(isinstance(s, Tick) for s in process.received)
            )

    async def test_each_timer_uses_its_own_clock(self, system: SdlSystem) -> None:
        process = await CatchAll.create(None, system=system)
        await drain(system)
        due = datetime.now(timezone.utc) + timedelta(hours=1)
        with patch("pysdl.process.monotonic", return_value=100.0):
            by_delay = process.start_timer(Tick, delay=5)
        by_date = Tick.create()
        by_date.set_appcorr(1)
        process.start_timer(by_date, at=due)
        due_msec = round(due.timestamp() * 1000)

        await system._expire(104_999, due_msec - 1)
        assert system.timer_map == {process.pid(): [by_delay, by_date]}
        await system._expire(105_000, due_msec - 1)
        assert system.timer_map == {process.pid(): [by_date]}
        await system._expire(105_000, due_msec)
        assert system.timer_map == {}


class TestTimerOrder:
    @staticmethod
    def numbers(process: CatchAll) -> list[int]:
        return [s.appcorr() for s in process.received if isinstance(s, SdlTimer)]

    @staticmethod
    def tick(number: int) -> Tick:
        timer = Tick.create()
        timer.set_appcorr(number)
        return timer

    async def test_overdue_timers_expire_in_due_order(self, system: SdlSystem) -> None:
        first = await CatchAll.create(None, system=system)
        second = await CatchAll.create(None, system=system)
        order: list[int] = []
        with patch("pysdl.process.monotonic", return_value=100.0):
            for number in (5, 1, 4, 2, 3):
                process = first if number % 2 else second
                process.start_timer(self.tick(number), delay=number)
        await drain(system)

        await system._expire(200_000)
        while not system._get_queue().empty():
            signal = await system._get_next_signal()
            assert isinstance(signal, Tick)
            order.append(signal.appcorr())
        assert order == [1, 2, 3, 4, 5]

    async def test_timers_due_together_expire_in_start_order(
        self, system: SdlSystem
    ) -> None:
        process = await CatchAll.create(None, system=system)
        with patch("pysdl.process.monotonic", return_value=100.0):
            for number in (3, 1, 2):
                process.start_timer(self.tick(number), delay=1)
        await system._expire(101_000)
        await drain(system)
        assert self.numbers(process) == [3, 1, 2]

    async def test_both_clocks_share_one_order(self, system: SdlSystem) -> None:
        process = await CatchAll.create(None, system=system)
        now = datetime.now(timezone.utc)
        with patch("pysdl.process.monotonic", return_value=100.0):
            process.start_timer(self.tick(3), delay=3)
            process.start_timer(self.tick(2), at=now + timedelta(seconds=2))
            process.start_timer(self.tick(1), delay=1)
            process.start_timer(self.tick(4), at=now + timedelta(seconds=4))
        await system._expire(110_000, round(now.timestamp() * 1000) + 10_000)
        await drain(system)
        assert self.numbers(process) == [1, 2, 3, 4]

    async def test_restarted_timer_uses_only_its_new_time(
        self, system: SdlSystem
    ) -> None:
        process = await CatchAll.create(None, system=system)
        timer = self.tick(1)
        with patch("pysdl.process.monotonic", return_value=100.0):
            process.start_timer(timer, delay=1)
            process.start_timer(timer, delay=9)
            process.start_timer(self.tick(2), delay=1)
            process.stop_timer(self.tick(2))

        await system._expire(108_999)
        await drain(system)
        assert self.numbers(process) == []
        await system._expire(109_000)
        await system._expire(200_000)
        await drain(system)
        assert self.numbers(process) == [1]

    async def test_restarting_does_not_use_up_memory(self, system: SdlSystem) -> None:
        """A watchdog is restarted by every message, long before it is due."""
        process = await CatchAll.create(None, system=system)
        others = [process.start_timer(self.tick(n), delay=60) for n in range(1, 101)]
        for _ in range(5000):
            process.start_timer(Tick, delay=60)

        assert len(system._heaps[False]) <= 2 * (len(others) + 1)
        await system._expire(sys.maxsize)
        await drain(system)
        assert sorted(self.numbers(process)) == list(range(101))

    async def test_random_operations_match_a_simple_model(
        self, system: SdlSystem
    ) -> None:
        rng = random.Random(1)
        process = await CatchAll.create(None, system=system)
        await drain(system)
        process.received.clear()
        model: dict[int, tuple[int, int]] = {}
        expected: list[int] = []
        now = 100_000
        for step in range(5000):
            number, action = rng.randrange(150), rng.random()
            if action < 0.6:
                delay = rng.randrange(1000)
                with patch("pysdl.process.monotonic", return_value=now / 1000):
                    process.start_timer(self.tick(number), delay=delay / 1000)
                model[number] = (now + delay, step)
            elif action < 0.8:
                process.stop_timer(self.tick(number))
                model.pop(number, None)
            else:
                now += rng.randrange(100)
                await system._expire(now)
                await drain(system)
                due = sorted((v, k) for k, v in model.items() if v[0] <= now)
                expected += [k for _, k in due]
                for _, k in due:
                    del model[k]
        assert len(expected) > 100
        assert self.numbers(process) == expected

    async def test_stopped_timer_does_not_delay_the_next_one(
        self, system: SdlSystem, run_until: Any
    ) -> None:
        process = await CatchAll.create(None, system=system)
        process.start_timer(self.tick(1), delay=0.01)
        process.start_timer(self.tick(2), delay=0.05)
        process.stop_timer(self.tick(1))
        await run_until(system, lambda: self.numbers(process))
        assert self.numbers(process) == [2]
