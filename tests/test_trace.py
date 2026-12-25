"""Tests for the on_trace hook."""

from __future__ import annotations

from time import monotonic
from typing import Any

import pytest

import pysdl
from pysdl import (
    SdlBlock,
    SdlProcess,
    SdlSignal,
    SdlStartSignal,
    SdlState,
    SdlSystem,
    SdlTimer,
    SdlTrace,
    on,
    star,
    start,
)


class Go(SdlSignal):
    pass


class Later(SdlSignal):
    pass


class Unknown(SdlSignal):
    pass


class Tick(SdlTimer):
    pass


class Mover(SdlProcess):
    moved = SdlState()
    ready = False

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        pass

    @on(start, Go)
    async def go(self, _: SdlSignal) -> None:
        await self.next_state(self.moved)

    @on(start, Later)
    async def later(self, signal: SdlSignal) -> None:
        await self.save_signal(signal)

    @on(moved, Later)
    async def now(self, _: SdlSignal) -> None:
        self.ready = True

    @on(star, Tick, when=lambda self, _: self.ready)
    async def tick(self, _: SdlSignal) -> None:
        pass


class Traced(SdlSystem):
    def __init__(self) -> None:
        super().__init__(on_trace=self.record)
        self.traces: list[SdlTrace] = []

    def record(self, trace: SdlTrace) -> None:
        self.traces.append(trace)

    async def take(self) -> list[tuple[Any, ...]]:
        """Handle signals, and describe the traces since the last time."""
        while not self._get_queue().empty():
            await self._process_signal(await self._get_next_signal())
        taken, self.traces = self.traces, []
        return [
            (t.event, t.signal.name() if t.signal else None, str(t.state))
            for t in taken
        ]


@pytest.fixture
def system() -> Traced:
    return Traced()


async def test_life_of_a_process(system: Traced) -> None:
    before = monotonic()
    mover = await Mover.create(None, system=system)
    await mover.output(Go.create(), mover)
    traces = system.traces
    assert await system.take() == [
        ("created", None, "start"),
        ("sent", "SdlStartSignal", "start"),
        ("sent", "Go", "start"),
        ("handled", "SdlStartSignal", "start"),
        ("handled", "Go", "start"),
        ("state", None, "moved"),
    ]
    assert all(trace.process is mover for trace in traces)
    assert [t.old_state for t in traces] == [None] * 5 + [start]
    assert traces[2].signal is traces[4].signal
    times = [before, *(t.time for t in traces), monotonic()]
    assert times == sorted(times)

    mover.terminate()
    mover.terminate()
    assert await system.take() == [("stopped", None, "moved")]


async def test_saved_and_waiting_signals(system: Traced) -> None:
    mover = await Mover.create(None, system=system)
    await system.take()
    for signal in (Tick.create(), Later.create(), Go.create()):
        await mover.output(signal, mover)
    system.traces.clear()
    assert await system.take() == [
        ("saved", "Tick", "start"),
        ("handled", "Later", "start"),
        ("saved", "Later", "start"),
        ("handled", "Go", "start"),
        ("state", None, "moved"),
        ("saved", "Tick", "moved"),
        ("handled", "Later", "moved"),
        ("handled", "Tick", "moved"),
    ]


async def test_dropped_signals(system: Traced) -> None:
    mover = await Mover.create(None, system=system)
    other = await Mover.create(None, system=system)
    await system.take()

    await mover.output(Unknown.create(), mover)
    assert (await system.take())[-1] == ("dropped", "Unknown", "start")

    await mover.output(Go.create(), other)
    other.terminate()
    traces = system.traces
    assert await system.take() == [
        ("sent", "Go", "start"),
        ("stopped", None, "start"),
        ("dropped", "Go", "start"),
    ]
    assert traces[-1].process is other

    await mover.output(Go.create(), other)
    lost, reply = system.traces
    assert (lost.event, lost.process, lost.state) == ("dropped", None, None)
    assert lost.signal is not None
    assert (lost.signal.src(), lost.signal.dst()) == (mover.pid(), other.pid())
    assert reply.event == "sent"
    assert reply.process is mover


async def test_stopped_timers(system: Traced) -> None:
    mover = await Mover.create(None, system=system)
    first = mover.start_timer(Tick, delay=0)
    second = Tick.create()
    second.set_appcorr(1)
    mover.start_timer(second, delay=0)
    await system.take()
    await system._expire(round(monotonic() * 1000) + 1)
    # The first is dropped from the queue
    mover.stop_timer(first)
    assert await system.take() == [
        ("sent", "Tick", "start"),
        ("sent", "Tick", "start"),
        ("dropped", "Tick", "start"),
        ("saved", "Tick", "start"),
    ]
    # The second is dropped while it waits for a condition
    mover.stop_timer(second)
    await mover.output(Unknown.create(), mover)
    assert (await system.take())[-1] == ("dropped", "Tick", "start")
    assert mover._save_signals == []


async def test_block_stops_before_its_contents(system: Traced) -> None:
    class Block(SdlBlock):
        @on(start, SdlStartSignal)
        async def begin(self, _: SdlSignal) -> None:
            pass

    block = await Block.create(None, system=system)
    child = await block.spawn(Mover)
    await system.take()
    block.terminate()
    assert [(t.event, t.process) for t in system.traces] == [
        ("stopped", block),
        ("stopped", child),
    ]


async def test_hook_that_fails(
    system: Traced, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(trace: SdlTrace) -> None:
        msg = "broken hook"
        raise RuntimeError(msg)

    system.on_trace = fail
    mover = await Mover.create(None, system=system)
    await mover.output(Go.create(), mover)
    await system.take()
    assert mover.current_state() == mover.moved
    assert "broken hook" in caplog.text


async def test_hook_that_removes_itself(system: Traced) -> None:
    events: list[str] = []

    def once(trace: SdlTrace) -> None:
        events.append(trace.event)
        system.on_trace = None

    system.on_trace = once
    mover = await Mover.create(None, system=system)
    await mover.output(Go.create(), mover)
    await system.take()
    assert events == ["created"]


def test_run() -> None:
    class Quit(SdlProcess):
        @on(start, SdlStartSignal)
        async def begin(self, _: SdlSignal) -> None:
            self.system.stop()

    events: list[str] = []
    pysdl.run(Quit, on_trace=lambda trace: events.append(trace.event))
    assert events == ["created", "sent", "handled"]
