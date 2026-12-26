"""Benchmarks for pysdl.

Run from the repository root:

    PYTHONPATH=. python benchmarks/bench.py [section ...] [--json FILE] [--repeats N]

With no section, all run except "profile", which takes about four minutes. Only
the standard library and pysdl are needed. Each measurement is repeated, each
repeat in a fresh asyncio event loop, and the median is reported.

Sections: messaging, baseline, lifecycle, timers, state_machine, trace, latency,
work, memory, micro, logging, profile.
"""

from __future__ import annotations

import asyncio
import cProfile
import gc
import json
import logging
import os
import pstats
import statistics
import sys
import timeit
import tracemalloc
from time import monotonic, perf_counter

from pysdl import (
    SdlBlock,
    SdlLogger,
    SdlProcess,
    SdlSignal,
    SdlStarSignal,
    SdlStartSignal,
    SdlState,
    SdlStoppedSignal,
    SdlSystem,
    SdlTimer,
    on,
    star,
    start,
)

REPEATS = 5
RESULTS: list[dict] = []
SECTION = ""


def measure(name, scenario, *args, repeats=None, unit="signal", **kwargs):
    """Run scenario(*args) several times. It returns {phase: seconds per op}."""
    samples: dict[str, list[float]] = {}
    for _ in range(repeats or REPEATS):
        gc.collect()
        for phase, value in asyncio.run(scenario(*args, **kwargs)).items():
            samples.setdefault(phase, []).append(value)
    for phase, values in samples.items():
        median, best, worst = statistics.median(values), min(values), max(values)
        label = name if phase == "" else f"{name} [{phase}]"
        RESULTS.append(
            {
                "section": SECTION,
                "name": label,
                "unit": unit,
                "us_per_op": median * 1e6,
                "best_us": best * 1e6,
                "worst_us": worst * 1e6,
                "per_sec": 1 / median,
            }
        )
        print(
            f"  {label:<58} {median * 1e6:>9.3f} us/{unit:<7}"
            f" {1 / median:>12,.0f}/s   (min {best * 1e6:.3f}, max {worst * 1e6:.3f})"
        )
        sys.stdout.flush()


def note(name, text, **data):
    RESULTS.append({"section": SECTION, "name": name, "text": text, **data})
    print(f"  {name:<58} {text}")
    sys.stdout.flush()


def percentiles(values, scale=1e6):
    values = sorted(values)

    def at(p):
        return values[min(len(values) - 1, int(p * len(values)))] * scale

    return {
        "p50": at(0.50),
        "p90": at(0.90),
        "p99": at(0.99),
        "max": values[-1] * scale,
        "mean": statistics.fmean(values) * scale,
    }


def fmt_pct(p, unit="us"):
    return (
        f"mean {p['mean']:.1f}  p50 {p['p50']:.1f}  p90 {p['p90']:.1f}"
        f"  p99 {p['p99']:.1f}  max {p['max']:.1f} {unit}"
    )


# ---------------------------------------------------------------- signals


class Ping(SdlSignal):
    pass


class Pong(SdlSignal):
    pass


class Data(SdlSignal):
    pass


class Last(SdlSignal):
    pass


class SlotPing(SdlSignal):
    __slots__ = ("extra",)


class SlotPong(SdlSignal):
    __slots__ = ("extra",)


class Stopper(SdlProcess):
    """Stops the system once Last has gone round the queue `data` more times."""

    @on(start, Last)
    async def last(self, signal):
        if signal.data:
            await self.output(Last.create(signal.data - 1), self)
        else:
            self.system.stop()


async def drain(system, stopper, rounds=0):
    """Handle everything that is queued, and what that queues, `rounds` deep."""
    await stopper.output(Last.create(rounds), stopper)
    await system.run()


# ---------------------------------------------------------------- messaging


class Ponger(SdlProcess):
    pong = Pong

    @on(start, Ping)
    @on(start, SlotPing)
    async def ping(self, signal):
        await self.output(self.pong.create(), signal.src())


class Pinger(SdlProcess):
    ping = Ping

    @on(start, SdlStartSignal)
    async def begin(self, _):
        self.peer, self.left = self._config_data
        await self.output(self.ping.create(), self.peer)

    @on(start, Pong)
    @on(start, SlotPong)
    async def pong(self, _):
        self.left -= 1
        if self.left:
            await self.output(self.ping.create(), self.peer)
        else:
            self.system.stop()


class SlotPonger(Ponger):
    pong = SlotPong


class SlotPinger(Pinger):
    ping = SlotPing


async def ping_pong(n, on_trace=None, pinger=Pinger, ponger=Ponger):
    system = SdlSystem(on_trace=on_trace)
    peer = await ponger.create(None, system=system)
    await pinger.create(None, (peer.pid(), n), system=system)
    t0 = perf_counter()
    await system.run()
    return {"": (perf_counter() - t0) / (2 * n)}


class Sink(SdlProcess):
    count = 0

    @on(start, Data)
    async def data(self, _):
        self.count += 1

    @on(start, Last)
    async def last(self, _):
        self.system.stop()


async def backlog(n):
    system = SdlSystem()
    sink = await Sink.create(None, system=system)
    signal = Data.create()
    t0 = perf_counter()
    for _ in range(n):
        await sink.output(signal, sink)
    t1 = perf_counter()
    await sink.output(Last.create(), sink)
    await system.run()
    t2 = perf_counter()
    assert sink.count == n
    return {"send": (t1 - t0) / n, "dispatch": (t2 - t1) / n}


class Node(SdlProcess):
    next = None

    @on(start, Data)
    async def token(self, signal):
        if signal.data:
            await self.output(Data.create(signal.data - 1), self.next)
        else:
            self.system.stop()


async def ring(processes, hops):
    system = SdlSystem()
    stopper = await Stopper.create(None, system=system)
    nodes = [await Node.create(None, system=system) for _ in range(processes)]
    for node, following in zip(nodes, nodes[1:] + nodes[:1]):
        node.next = following.pid()
    await drain(system, stopper)
    await nodes[0].output(Data.create(hops), nodes[0])
    t0 = perf_counter()
    await system.run()
    return {"": (perf_counter() - t0) / hops}


class Broadcaster(SdlProcess):
    @on(start, Ping)
    async def ping(self, signal):
        receivers, rounds = self._config_data
        message = Data.create()
        for _ in range(rounds):
            for receiver in receivers:
                await self.output(message, receiver)
        await self.output(Last.create(), receivers[-1])


async def fan_out(receivers, rounds):
    system = SdlSystem()
    stopper = await Stopper.create(None, system=system)
    sinks = [await Sink.create(None, system=system) for _ in range(receivers)]
    caster = await Broadcaster.create(None, (sinks, rounds), system=system)
    await drain(system, stopper)
    await caster.output(Ping.create(), caster)
    t0 = perf_counter()
    await system.run()
    elapsed = perf_counter() - t0
    assert sum(sink.count for sink in sinks) == receivers * rounds
    return {"": elapsed / (receivers * rounds)}


def section_messaging():
    measure("ping-pong, 2 processes (200k signals)", ping_pong, 100_000)
    measure(
        "ping-pong, signals with __slots__ (copy.copy path)",
        ping_pong,
        100_000,
        pinger=SlotPinger,
        ponger=SlotPonger,
    )
    measure("backlog of 200k signals to one process", backlog, 200_000)
    measure("backlog of 2M signals to one process", backlog, 2_000_000, repeats=3)
    for processes in (10, 1_000, 10_000, 100_000):
        measure(
            f"token ring, {processes:,} processes (200k hops)",
            ring,
            processes,
            200_000,
            repeats=3 if processes >= 10_000 else None,
        )
    measure("fan-out, 1 sender to 1,000 receivers x 200", fan_out, 1_000, 200)


# ---------------------------------------------------------------- baselines


async def raw_queue_ping_pong(n):
    """Two asyncio tasks that exchange messages over two asyncio.Queues."""
    to_ponger, to_pinger = asyncio.Queue(), asyncio.Queue()

    async def ponger():
        while True:
            message = await to_ponger.get()
            if message is None:
                return
            await to_pinger.put(message)

    task = asyncio.create_task(ponger())
    t0 = perf_counter()
    for i in range(n):
        await to_ponger.put(i)
        await to_pinger.get()
    elapsed = perf_counter() - t0
    await to_ponger.put(None)
    await task
    return {"": elapsed / (2 * n)}


async def minimal_actor_loop(n):
    """One task, one queue, dict dispatch to async handlers: a lower bound."""
    queue = asyncio.Queue()
    left = n

    async def ping(message):
        queue.put_nowait(("pong", message))

    async def pong(message):
        nonlocal left
        left -= 1
        if left:
            queue.put_nowait(("ping", message))

    handlers = {"ping": ping, "pong": pong}
    queue.put_nowait(("ping", object()))
    t0 = perf_counter()
    while not queue.empty():
        kind, message = await queue.get()
        await handlers[kind](message)
    return {"": (perf_counter() - t0) / (2 * n)}


def section_baseline():
    measure("pysdl ping-pong (for reference)", ping_pong, 100_000)
    measure(
        "asyncio: 2 tasks + 2 asyncio.Queue ping-pong", raw_queue_ping_pong, 100_000
    )
    measure("asyncio: 1 task, 1 queue, dict dispatch", minimal_actor_loop, 100_000)


# ---------------------------------------------------------------- lifecycle


class Idle(SdlProcess):
    @on(start, SdlStartSignal)
    async def begin(self, _):
        pass


async def lifecycle(n):
    system = SdlSystem()
    stopper = await Stopper.create(None, system=system)
    t0 = perf_counter()
    processes = [await Idle.create(None, system=system) for _ in range(n)]
    t1 = perf_counter()
    await drain(system, stopper)
    t2 = perf_counter()
    for process in processes:
        process.terminate()
    t3 = perf_counter()
    assert len(system.proc_map) == 1
    return {
        "create": (t1 - t0) / n,
        "start signal": (t2 - t1) / n,
        "terminate": (t3 - t2) / n,
    }


class Parent(SdlProcess):
    stopped = 0

    @on(start, SdlStartSignal)
    async def begin(self, _):
        self.children = [await self.spawn(Idle) for _ in range(self._config_data)]

    @on(start, SdlStoppedSignal)
    async def child_stopped(self, _):
        self.stopped += 1
        if self.stopped == self._config_data:
            self.system.stop()


async def graceful_stop(n):
    system = SdlSystem()
    stopper = await Stopper.create(None, system=system)
    parent = await Parent.create(None, n, system=system)
    await drain(system, stopper, 2)
    t0 = perf_counter()
    for child in parent.children:
        await child.stop()
    await system.run()
    t1 = perf_counter()
    assert len(system.proc_map) == 2
    return {"": (t1 - t0) / n}


class Box(SdlBlock):
    stop_timeout = None

    @on(start, SdlStartSignal)
    async def begin(self, _):
        for _ in range(self._config_data):
            await self.spawn(Idle)


class Top(SdlProcess):
    @on(start, SdlStartSignal)
    async def begin(self, _):
        self.box = await self.spawn(Box, self._config_data)

    @on(start, SdlStoppedSignal)
    async def box_stopped(self, _):
        self.system.stop()


async def block(n, *, graceful):
    system = SdlSystem()
    stopper = await Stopper.create(None, system=system)
    top = await Top.create(None, n, system=system)
    await drain(system, stopper, 3)
    assert len(system.proc_map) == n + 3
    t0 = perf_counter()
    if graceful:
        await top.box.stop()
        await system.run()
    else:
        top.box.terminate()
    t1 = perf_counter()
    assert len(system.proc_map) == 2, len(system.proc_map)
    return {"": (t1 - t0) / n}


def section_lifecycle():
    for n in (1_000, 10_000, 100_000):
        measure(f"{n:,} processes", lifecycle, n, unit="process", repeats=3)
    for n in (1_000, 10_000):
        measure(
            f"stop() {n:,} children, parent gets SdlStoppedSignal",
            graceful_stop,
            n,
            unit="process",
            repeats=3,
        )
    for n in (1_000, 10_000, 100_000):
        measure(
            f"block.terminate() with {n:,} members",
            block,
            n,
            graceful=False,
            unit="process",
            repeats=3,
        )
        if n > 10_000:
            continue
        measure(
            f"block.stop() with {n:,} members",
            block,
            n,
            graceful=True,
            unit="process",
            repeats=3,
        )


# ---------------------------------------------------------------- timers


class Tick(SdlTimer):
    pass


class TimerHost(SdlProcess):
    fired = 0
    target = 0

    @on(start, Tick)
    async def tick(self, _):
        self.fired += 1
        if self.fired == self.target:
            self.system.stop()


async def timer_start_stop(n):
    system = SdlSystem()
    host = await TimerHost.create(None, system=system)
    timers = [Tick.create() for _ in range(n)]
    for index, timer in enumerate(timers):
        timer.set_appcorr(index)
    t0 = perf_counter()
    for timer in timers:
        host.start_timer(timer, delay=3600)
    t1 = perf_counter()
    for timer in timers:
        host.stop_timer(timer)
    t2 = perf_counter()
    assert not system.timer_map
    return {"start": (t1 - t0) / n, "stop": (t2 - t1) / n}


async def timer_restart(n):
    system = SdlSystem()
    host = await TimerHost.create(None, system=system)
    timer = Tick.create()
    t0 = perf_counter()
    for _ in range(n):
        host.start_timer(timer, delay=3600)
    t1 = perf_counter()
    return {"": (t1 - t0) / n}


async def timer_expiry_burst(n):
    system = SdlSystem()
    host = await TimerHost.create(None, system=system)
    host.target = n
    for index in range(n):
        timer = Tick.create()
        timer.set_appcorr(index)
        host.start_timer(timer, delay=0)
    t0 = perf_counter()
    await system.run()
    return {"": (perf_counter() - t0) / n}


LATENESS: list[float] = []


class Periodic(SdlProcess):
    @on(start, SdlStartSignal)
    async def begin(self, _):
        self.interval = self._config_data
        self.timer = Tick.create()
        self.start_timer(self.timer, delay=self.interval)

    @on(start, Tick)
    async def tick(self, signal):
        LATENESS.append(monotonic() * 1000 - signal._duration)
        self.start_timer(self.timer, delay=self.interval)


async def periodic(processes, interval, seconds):
    LATENESS.clear()
    system = SdlSystem()
    for _ in range(processes):
        await Periodic.create(None, interval, system=system)
    asyncio.get_running_loop().call_later(seconds, system.stop)
    t0 = perf_counter()
    await system.run()
    elapsed = perf_counter() - t0
    return list(LATENESS), elapsed


def run_periodic(processes, interval, seconds=2.0):
    late, elapsed = asyncio.run(periodic(processes, interval, seconds))
    expected = processes * elapsed / interval
    p = percentiles(late, scale=1.0)
    note(
        f"{processes:,} periodic timers every {interval * 1000:g} ms",
        f"{len(late) / elapsed:>9,.0f}/s ({100 * len(late) / expected:.0f}% of ideal)"
        f"   late by: {fmt_pct(p, 'ms')}",
        fired_per_sec=len(late) / elapsed,
        pct_of_ideal=100 * len(late) / expected,
        lateness_ms=p,
    )


def section_timers():
    for n in (1_000, 10_000, 100_000):
        measure(f"{n:,} timers on one process", timer_start_stop, n, unit="timer")
    measure("restart one timer 200k times", timer_restart, 200_000, unit="restart")
    for n in (1_000, 10_000, 100_000):
        measure(
            f"{n:,} timers expire at once, and are handled",
            timer_expiry_burst,
            n,
            unit="timer",
        )
    run_periodic(1, 0.001)
    run_periodic(1, 0.010)
    run_periodic(1, 0.100, seconds=3.0)
    run_periodic(100, 0.010)
    run_periodic(1_000, 0.010)
    run_periodic(10_000, 0.100)
    run_periodic(5_000, 0.010)


# ---------------------------------------------------------------- state machine


class Loop(SdlProcess):
    """Sends itself Data until it has handled `config_data` of them."""

    @on(start, SdlStartSignal)
    async def begin(self, _):
        self.left = self._config_data
        await self.output(Data.create(), self)

    async def step(self, _):
        self.left -= 1
        if self.left:
            await self.output(Data.create(), self)
        else:
            self.system.stop()


class LoopExact(Loop):
    @on(start, Data)
    async def data(self, signal):
        await self.step(signal)


class LoopStarState(Loop):
    @on(star, Data)
    async def data(self, signal):
        await self.step(signal)


class LoopStarSignal(Loop):
    @on(start, SdlStarSignal)
    async def data(self, signal):
        await self.step(signal)


class LoopDoubleStar(Loop):
    @on(star, SdlStarSignal)
    async def data(self, signal):
        await self.step(signal)


class LoopCondition(Loop):
    @on(start, Data, when=lambda self, signal: True)
    async def data(self, signal):
        await self.step(signal)


class LoopFiveConditions(Loop):
    @on(start, Data, when=lambda self, signal: False)
    async def no1(self, signal):
        pass

    @on(start, Data, when=lambda self, signal: False)
    async def no2(self, signal):
        pass

    @on(start, Data, when=lambda self, signal: False)
    async def no3(self, signal):
        pass

    @on(start, Data, when=lambda self, signal: False)
    async def no4(self, signal):
        pass

    @on(start, Data)
    async def data(self, signal):
        await self.step(signal)


class LoopStates(Loop):
    a = SdlState()
    b = SdlState()

    @on(start, Data)
    @on(b, Data)
    async def to_a(self, signal):
        await self.next_state(self.a)
        await self.step(signal)

    @on(a, Data)
    async def to_b(self, signal):
        await self.next_state(self.b)
        await self.step(signal)


class LoopLegacy(Loop):
    """Declares transitions with _init_state_machine() instead of @on."""

    def _init_state_machine(self):
        self._event(start, SdlStartSignal, self.begin)
        self._event(start, Data, self.step)


async def loop(kind, n):
    system = SdlSystem()
    await kind.create(None, n, system=system)
    t0 = perf_counter()
    await system.run()
    return {"": (perf_counter() - t0) / n}


class Flip(SdlSignal):
    pass


class Saver(SdlProcess):
    ready = SdlState()
    count = 0

    @on(start, Data)
    async def hold(self, signal):
        await self.save_signal(signal)

    @on(start, Flip)
    async def flip(self, _):
        await self.next_state(self.ready)

    @on(ready, Data)
    async def data(self, _):
        self.count += 1

    @on(ready, Last)
    async def last(self, _):
        self.system.stop()


async def save_and_replay(n):
    system = SdlSystem()
    saver = await Saver.create(None, system=system)
    signal = Data.create()
    for _ in range(n):
        await saver.output(signal, saver)
    await saver.output(Flip.create(), saver)
    await saver.output(Last.create(), saver)
    t0 = perf_counter()
    await system.run()
    elapsed = perf_counter() - t0
    assert saver.count == n
    return {"": elapsed / n}


class Held(SdlSignal):
    pass


class Open(SdlSignal):
    pass


class Gate(SdlProcess):
    is_open = False
    released = 0
    held = 0

    @on(start, Held, when=lambda self, signal: self.is_open)
    async def release(self, _):
        self.released += 1
        if self.released == self.held:
            self.system.stop()

    @on(start, Data)
    async def data(self, _):
        pass

    @on(start, Open)
    async def open(self, _):
        self.is_open = True

    @on(start, Last)
    async def last(self, _):
        self.system.stop()


async def waiting(held, others):
    system = SdlSystem()
    gate = await Gate.create(None, system=system)
    gate.held = held
    for _ in range(held):
        await gate.output(Held.create(), gate)
    await gate.output(Last.create(), gate)
    await system.run()
    assert gate._waiting_count == held

    signal = Data.create()
    for _ in range(others):
        await gate.output(signal, gate)
    await gate.output(Last.create(), gate)
    t0 = perf_counter()
    await system.run()
    t1 = perf_counter()
    result = {"other signal handled": (t1 - t0) / others}
    if held:
        await gate.output(Open.create(), gate)
        await system.run()
        t2 = perf_counter()
        assert gate.released == held
        result["release"] = (t2 - t1) / held
    return result


def section_state_machine():
    n = 100_000
    measure("self-send loop, exact match @on(state, Signal)", loop, LoopExact, n)
    measure("self-send loop, _init_state_machine()/_event()", loop, LoopLegacy, n)
    measure("self-send loop, @on(star, Signal)", loop, LoopStarState, n)
    measure("self-send loop, @on(state, SdlStarSignal)", loop, LoopStarSignal, n)
    measure("self-send loop, @on(star, SdlStarSignal)", loop, LoopDoubleStar, n)
    measure("self-send loop, one condition that holds", loop, LoopCondition, n)
    measure(
        "self-send loop, four conditions that fail first", loop, LoopFiveConditions, n
    )
    measure("self-send loop, next_state() on every signal", loop, LoopStates, n)
    for count in (1_000, 10_000, 100_000):
        measure(
            f"save {count:,} signals, replay on next_state()", save_and_replay, count
        )
    for held in (0, 100, 1_000, 10_000):
        measure(
            f"{held:,} signals wait for a condition",
            waiting,
            held,
            2_000 if held < 10_000 else 500,
            repeats=3,
        )
    measure("100,000 signals wait for a condition", waiting, 100_000, 100, repeats=1)


# ---------------------------------------------------------------- hooks


def section_trace():
    measure("ping-pong, on_trace=None", ping_pong, 100_000)
    measure(
        "ping-pong, on_trace=no-op function", ping_pong, 100_000, lambda trace: None
    )
    events = []
    measure("ping-pong, on_trace=list.append", ping_pong, 100_000, events.append)
    events.clear()


def section_logging():
    devnull = open(os.devnull, "w")  # noqa: SIM115
    handler = logging.StreamHandler(devnull)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    SdlLogger._logger.addHandler(handler)
    SdlLogger._logger.propagate = False

    measure("ping-pong, logging not configured (default)", ping_pong, 50_000)
    for level in ("CRITICAL", "WARNING", "INFO"):
        SdlLogger.configure(level=level, reset=True)
        measure(f"ping-pong, level {level}", ping_pong, 50_000)
    SdlLogger.configure(
        level="DEBUG", categories={"signals": False, "states": False}, reset=True
    )
    measure("ping-pong, DEBUG, signals and states off", ping_pong, 50_000)
    SdlLogger.configure(level="DEBUG", categories={"signals": False}, reset=True)
    measure("ping-pong, DEBUG, signals off", ping_pong, 50_000)
    SdlLogger.configure(level="DEBUG", reset=True)
    measure("ping-pong, DEBUG, all categories (to /dev/null)", ping_pong, 50_000)
    measure("state change per signal, DEBUG, all categories", loop, LoopStates, 50_000)
    SdlLogger.configure(level="DEBUG", categories={"signals": False}, reset=True)
    measure("state change per signal, DEBUG, signals off", loop, LoopStates, 50_000)
    SdlLogger.configure(level="DEBUG", categories={"states": False}, reset=True)
    measure("state change per signal, DEBUG, states off", loop, LoopStates, 50_000)
    SdlLogger.configure(
        level="DEBUG", categories={"signals": False, "states": False}, reset=True
    )
    measure("state change per signal, DEBUG, both off", loop, LoopStates, 50_000)
    SdlLogger.configure(level="INFO", reset=True)
    measure("state change per signal, level INFO", loop, LoopStates, 50_000)
    SdlLogger.configure(level="WARNING", reset=True)


# ---------------------------------------------------------------- latency


class Echo(SdlProcess):
    seen: list

    @on(start, Data)
    async def data(self, signal):
        self.seen.append(perf_counter() - signal.data)


async def wake_latency(n, pause):
    system = SdlSystem()
    echo = await Echo.create(None, system=system)
    echo.seen = []
    task = asyncio.create_task(system.run())
    await asyncio.sleep(0.05)
    for _ in range(n):
        await echo.output(Data.create(perf_counter()), echo)
        await asyncio.sleep(pause)
    system.stop()
    await task
    return echo.seen


async def raw_wake_latency(n, pause):
    queue = asyncio.Queue()
    seen = []

    async def consumer():
        while True:
            sent = await queue.get()
            if sent is None:
                return
            seen.append(perf_counter() - sent)

    task = asyncio.create_task(consumer())
    await asyncio.sleep(0.05)
    for _ in range(n):
        queue.put_nowait(perf_counter())
        await asyncio.sleep(pause)
    queue.put_nowait(None)
    await task
    return seen


async def fairness(n):
    """How long another asyncio task waits for its turn while the system is busy."""
    system = SdlSystem()
    peer = await Ponger.create(None, system=system)
    await Pinger.create(None, (peer.pid(), n), system=system)
    gaps = []
    t0 = perf_counter()
    task = asyncio.create_task(system.run())
    last = perf_counter()
    while not task.done():
        await asyncio.sleep(0)
        now = perf_counter()
        gaps.append(now - last)
        last = now
    elapsed = perf_counter() - t0
    return gaps[1:-1], elapsed / (2 * n)


def section_latency():
    for pause in (0.001, 0.05):
        seen = asyncio.run(wake_latency(2_000 if pause < 0.01 else 100, pause))
        p = percentiles(seen)
        note(
            f"idle system, signal every {pause * 1000:g} ms: send to handler",
            fmt_pct(p),
            latency_us=p,
        )
        seen = asyncio.run(raw_wake_latency(2_000 if pause < 0.01 else 100, pause))
        p = percentiles(seen)
        note(
            "  asyncio.Queue + consumer task, same pattern",
            fmt_pct(p),
            latency_us=p,
        )
    gaps, per_signal = asyncio.run(fairness(200_000))
    p = percentiles(gaps)
    note(
        "busy system: wait of another asyncio task for its turn",
        fmt_pct(p) + f"   ({len(gaps):,} turns)",
        gap_us=p,
    )
    note(
        "busy system: throughput while that task spins",
        f"{per_signal * 1e6:.3f} us/signal  {1 / per_signal:,.0f}/s",
        us_per_op=per_signal * 1e6,
    )


# ---------------------------------------------------------------- background work


class Done(SdlSignal):
    pass


async def quick():
    return 1


class Worker(SdlProcess):
    done = 0

    @on(start, SdlStartSignal)
    async def begin(self, _):
        for _ in range(self._config_data):
            self.start_work(quick(), Done)

    @on(start, Done)
    async def result(self, _):
        self.done += 1
        if self.done == self._config_data:
            self.system.stop()


async def work(n):
    system = SdlSystem()
    await Worker.create(None, n, system=system)
    t0 = perf_counter()
    await system.run()
    return {"": (perf_counter() - t0) / n}


def section_work():
    for n in (1_000, 10_000, 100_000):
        measure(f"start_work() x {n:,}, each replies at once", work, n, unit="work")


# ---------------------------------------------------------------- memory


async def memory():
    out = {}
    system = SdlSystem()
    stopper = await Stopper.create(None, system=system)
    sink = await Sink.create(None, system=system)
    host = await TimerHost.create(None, system=system)
    await drain(system, stopper)
    gc.collect()
    tracemalloc.start()

    n = 20_000
    base = tracemalloc.get_traced_memory()[0]
    processes = [await Idle.create(None, system=system) for _ in range(n)]
    await drain(system, stopper)
    gc.collect()
    out["process (idle, 1 handler)"] = (tracemalloc.get_traced_memory()[0] - base) / n
    for process in processes:
        process.terminate()
    del processes
    gc.collect()
    out["leftover after terminating them"] = (
        tracemalloc.get_traced_memory()[0] - base
    ) / n

    n = 100_000
    base = tracemalloc.get_traced_memory()[0]
    signal = Data.create()
    for _ in range(n):
        await sink.output(signal, sink)
    gc.collect()
    out["queued signal"] = (tracemalloc.get_traced_memory()[0] - base) / n
    await sink.output(Last.create(), sink)
    await system.run()
    gc.collect()
    out["leftover after handling them"] = (
        tracemalloc.get_traced_memory()[0] - base
    ) / n

    base = tracemalloc.get_traced_memory()[0]
    timers = []
    for index in range(n):
        timer = Tick.create()
        timer.set_appcorr(index)
        host.start_timer(timer, delay=3600)
        timers.append(timer)
    gc.collect()
    out["active timer"] = (tracemalloc.get_traced_memory()[0] - base) / n
    for timer in timers:
        host.stop_timer(timer)
    del timers, timer
    gc.collect()
    out["leftover after stopping them (stale heap entries)"] = (
        tracemalloc.get_traced_memory()[0] - base
    ) / n
    tracemalloc.stop()
    return out


def section_memory():
    for name, size in asyncio.run(memory()).items():
        note(name, f"{size:>8,.0f} bytes each", bytes=size)


# ---------------------------------------------------------------- micro


def section_micro():
    def bench(name, statement, number=1_000_000, **names):
        best = min(timeit.repeat(statement, globals=names, number=number, repeat=5))
        note(name, f"{best / number * 1e9:>8.1f} ns", ns=best / number * 1e9)

    plain, slotted, timer = Data.create(), SlotPing.create(), Tick.create()
    plain._copy(), slotted._copy()
    bench("Signal.create()", "Data.create()", Data=Data)
    bench("SdlTimer.create()", "Tick.create()", Tick=Tick)
    bench("signal._copy(), plain", "s._copy()", s=plain)
    bench("signal._copy(), timer", "s._copy()", s=timer)
    bench("signal._copy(), __slots__ (copy.copy)", "s._copy()", s=slotted)
    bench("hash(SdlState)", "hash(s)", s=start)
    bench("SdlState == SdlState", "a == b", a=start, b=SdlState("start"))

    async def machine():
        system = SdlSystem()
        return await LoopExact.create(None, 1, system=system)

    process = asyncio.run(machine())
    bench(
        "state machine find(), exact match",
        "find(state, event, signal)",
        find=process._FSM.find,
        state=start,
        event=Data.id(),
        signal=plain,
    )
    bench(
        "process._lookup_transition()",
        "lookup(signal)",
        lookup=process._lookup_transition,
        signal=plain,
    )
    bench(
        "SdlLogger.signal() when disabled",
        "log('SdlSig', signal, process)",
        log=SdlLogger.signal,
        signal=plain,
        process=process,
    )


# ---------------------------------------------------------------- profile


def section_profile():
    profiler = cProfile.Profile()
    profiler.enable()
    asyncio.run(ping_pong(100_000))
    profiler.disable()
    stats = pstats.Stats(profiler)
    stats.sort_stats("tottime").print_stats(22)


SECTIONS = {
    "messaging": section_messaging,
    "baseline": section_baseline,
    "lifecycle": section_lifecycle,
    "timers": section_timers,
    "state_machine": section_state_machine,
    "trace": section_trace,
    "latency": section_latency,
    "work": section_work,
    "memory": section_memory,
    "micro": section_micro,
    "logging": section_logging,
    "profile": section_profile,
}


def main():
    global SECTION, REPEATS  # noqa: PLW0603
    args = sys.argv[1:]
    out = None
    if "--json" in args:
        index = args.index("--json")
        out = args[index + 1]
        del args[index : index + 2]
    if "--repeats" in args:
        index = args.index("--repeats")
        REPEATS = int(args[index + 1])
        del args[index : index + 2]
    names = args or [name for name in SECTIONS if name != "profile"]
    print(f"Python {sys.version.split()[0]}, repeats {REPEATS}, median reported")
    for name in names:
        SECTION = name
        print(f"\n== {name}")
        SECTIONS[name]()
    if out:
        with open(out, "w") as file:
            json.dump(
                {"python": sys.version.split()[0], "results": RESULTS}, file, indent=1
            )


if __name__ == "__main__":
    main()
