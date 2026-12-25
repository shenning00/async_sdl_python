"""Regression tests for signal routing, timer, and lifecycle bugs.

These drive real processes through the system, with DEBUG logging enabled,
because several of the original bugs only appeared in that configuration.
"""

from __future__ import annotations

import asyncio
import logging
from time import time
from typing import Any

import pytest

from pysdl import (
    SdlProcess,
    SdlSignal,
    SdlSingletonProcess,
    SdlStarSignal,
    SdlStartSignal,
    SdlState,
    SdlSystem,
    SdlTimer,
    start,
)
from pysdl.state import star

IDLE = SdlState("idle")
BUSY = SdlState("busy")
DONE = SdlState("done")


class Message(SdlSignal):
    """Plain application signal."""


class Tick(SdlTimer):
    """Plain application timer."""


class Recorder(SdlProcess):
    """Records every signal it receives after starting."""

    def __init__(
        self,
        parent_pid: str | None,
        config_data: Any | None = None,
        system: SdlSystem | None = None,
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.received: list[SdlSignal] = []

    async def on_start(self, _: SdlSignal) -> None:
        await self.next_state(IDLE)

    async def on_any(self, signal: SdlSignal) -> None:
        self.received.append(signal)

    def _init_state_machine(self) -> None:
        self._event(start, SdlStartSignal, self.on_start)
        self._event(star, SdlStarSignal, self.on_any)
        self._done()


class Service(SdlSingletonProcess):
    """Minimal singleton."""

    async def on_start(self, _: SdlSignal) -> None:
        await self.next_state(IDLE)

    def _init_state_machine(self) -> None:
        self._event(start, SdlStartSignal, self.on_start)
        self._done()


@pytest.fixture(autouse=True)
def debug_logging(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="pysdl")


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def drain(system: SdlSystem) -> None:
    """Process everything queued, without running timers."""
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


async def recorder(system: SdlSystem) -> Recorder:
    process = await Recorder.create(None, system=system)
    await drain(system)
    return process


def now_ms() -> int:
    return int(time() * 1000)


class TestSignalReuse:
    async def test_one_signal_sent_to_two_processes(self, system: SdlSystem) -> None:
        a, b, c = [await recorder(system) for _ in range(3)]
        signal = Message.create("payload")

        await a.output(signal, b.pid())
        await a.output(signal, c.pid())
        await drain(system)

        for target in (b, c):
            assert [(s.dst(), s.data) for s in target.received] == [
                (target.pid(), "payload")
            ]

    async def test_forwarding_keeps_received_signal_source(
        self, system: SdlSystem
    ) -> None:
        a, b, c = [await recorder(system) for _ in range(3)]
        await a.output(Message.create(), b.pid())
        await drain(system)
        received = b.received[0]

        await b.output(received, c.pid())

        assert received.src() == a.pid()
        assert received.dst() == b.pid()


class TestClassIds:
    @pytest.mark.parametrize("base", [SdlSignal, SdlTimer, Recorder])
    def test_subclass_ids_are_distinct_from_parent(self, base: Any) -> None:
        parent = type("Parent", (base,), {})
        parent_id = parent.id()
        first = type("First", (parent,), {})
        second = type("Second", (parent,), {})

        assert len({parent_id, first.id(), second.id()}) == 3
        assert parent.id() == parent_id


class TestSavedSignals:
    async def test_replayed_once_with_original_sender(self, system: SdlSystem) -> None:
        a, b = [await recorder(system) for _ in range(2)]
        await a.output(Message.create("saved"), b.pid())
        await drain(system)
        await b.save_signal(b.received.pop())

        for state in (BUSY, DONE, IDLE):
            await b.next_state(state)
            await drain(system)

        assert [(s.src(), s.data) for s in b.received] == [(a.pid(), "saved")]


class TestTimers:
    async def test_absolute_timer_waits_until_due(self, system: SdlSystem) -> None:
        process = await recorder(system)
        due = int(time()) + 3600
        with pytest.warns(DeprecationWarning, match="at=datetime"):
            process.start_timer_abs(Tick.create(), due)

        await system._expire(due * 1000 - 1)
        await drain(system)
        assert process.received == []

        await system._expire(due * 1000)
        await drain(system)
        assert len(process.received) == 1

    async def test_stop_cancels_queued_expiry(self, system: SdlSystem) -> None:
        process = await recorder(system)
        timer = Tick.create()
        process.start_timer(timer, delay=0)
        await system._expire(now_ms() + 10)

        process.stop_timer(timer)
        await drain(system)

        assert process.received == []

    async def test_restart_replaces_queued_expiry(self, system: SdlSystem) -> None:
        process = await recorder(system)
        timer = Tick.create()
        process.start_timer(timer, delay=0)
        await system._expire(now_ms() + 10)

        process.start_timer(timer, delay=5)
        await drain(system)
        assert process.received == []

        await system._expire(now_ms() + 6000)
        await drain(system)
        assert process.received == [timer]

    async def test_stop_leaves_other_queued_timers(self, system: SdlSystem) -> None:
        process = await recorder(system)
        first, second = Tick.create(), Tick.create()
        second.set_appcorr(1)
        process.start_timer(first, delay=0)
        process.start_timer(second, delay=0)
        await system._expire(now_ms() + 10)

        process.stop_timer(first)
        await drain(system)

        assert process.received == [second]

    def test_ordering_by_appcorr(self) -> None:
        low, high = Tick.create(), Tick.create()
        low.set_appcorr(1)
        high.set_appcorr(2)

        assert low < high
        assert high > low
        assert not high < low


class TestSingletons:
    async def test_each_system_has_its_own(self, system: SdlSystem) -> None:
        other = SdlSystem()
        first = await Service.create(None, system=system)
        second = await Service.create(None, system=other)

        assert first is not second
        assert other.lookup_proc_map(Service.single_pid()) is second
        assert await Service.create(None, system=system) is first

    async def test_recreated_after_stop(self, system: SdlSystem) -> None:
        first = await Service.create(None, system=system)
        first.terminate()
        second = await Service.create(None, system=system)

        assert second is not first
        assert system.lookup_proc_map(second.pid()) is second

    async def test_subclass_gets_its_own_instance(self, system: SdlSystem) -> None:
        class SpecialService(Service):
            pass

        base = await Service.create(None, system=system)
        special = await SpecialService.create(None, system=system)

        assert type(special) is SpecialService
        assert special.pid() != base.pid()


class TestLogging:
    async def test_signal_without_source_is_handled(self, system: SdlSystem) -> None:
        process = await recorder(system)
        signal = Message.create()
        signal.set_dst(process.pid())

        await system.output(signal)
        await drain(system)

        assert process.received == [signal]


class TestStates:
    def test_equal_by_name(self) -> None:
        assert SdlState("x") == SdlState("x")
        assert SdlState("x") != SdlState("y")
        assert SdlState("x") != "x"
        assert (SdlState("x") == "x") is False
        assert len({SdlState("x"), SdlState("x")}) == 1

    async def test_handler_found_for_recreated_state(self, system: SdlSystem) -> None:
        process = await recorder(system)
        process._event(SdlState("late"), Message, process.on_start)
        await process.next_state(SdlState("late"))

        assert process._lookup_transition(Message.create()) == process.on_start


class TestRun:
    async def test_stop_leaves_event_loop_running(self, system: SdlSystem) -> None:
        system.stop()
        assert await asyncio.wait_for(system.run(), 2) is True
        await asyncio.sleep(0.01)

    async def test_delivers_signals_and_timers_and_can_rerun(
        self, system: SdlSystem
    ) -> None:
        process = await Recorder.create(None, system=system)

        for expected in (1, 2):
            task = asyncio.create_task(system.run())
            await asyncio.sleep(0.03)
            assert not task.done()
            process.start_timer(Tick.create(), delay=0.01)
            await asyncio.sleep(0.1)
            system.stop()
            assert await asyncio.wait_for(task, 2) is True
            assert len(process.received) == expected

    async def test_stopping_one_system_leaves_another_running(
        self, system: SdlSystem
    ) -> None:
        other = SdlSystem()
        process = await Recorder.create(None, system=other)
        other_task = asyncio.create_task(other.run())
        system.stop()
        await asyncio.wait_for(system.run(), 2)

        await process.output(Message.create(), process.pid())
        await asyncio.sleep(0.05)
        assert len(process.received) == 1

        other.stop()
        await asyncio.wait_for(other_task, 2)
