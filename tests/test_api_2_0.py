"""Tests for the 2.0 API."""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import pytest

import pysdl
from pysdl import (
    SdlProcess,
    SdlSignal,
    SdlSingletonProcess,
    SdlStartSignal,
    SdlState,
    SdlSystem,
    SdlTimer,
    TimerError,
    ValidationError,
    on,
    start,
)

NOW = 1_000_000.0  # seconds since the epoch


class Boom(SdlSignal):
    """Makes the handler raise."""


class Tick(SdlTimer):
    """Test timer."""


class Worker(SdlProcess):
    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None: ...

    @on(start, Boom)
    async def explode(self, _: SdlSignal) -> None:
        msg = "handler exploded"
        raise RuntimeError(msg)


class Service(SdlSingletonProcess):
    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None: ...


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def drain(system: SdlSystem) -> None:
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


class TestRequiredSystem:
    @pytest.mark.parametrize("cls", [Worker, Service])
    async def test_system_must_be_given_by_keyword(
        self, cls: Any, system: SdlSystem
    ) -> None:
        with pytest.raises(TypeError, match="system"):
            await cls.create(None)
        with pytest.raises(TypeError, match="positional"):
            await cls.create(None, None, system)
        with pytest.raises(ValidationError):
            await cls.create(None, system=None)


class TestStartTimer:
    @pytest.mark.parametrize(
        ("arguments", "expected_msec"),
        [
            ({"delay": 1.5}, 1500),
            ({"delay": 0}, 0),
            ({"delay": timedelta(minutes=1)}, 60_000),
            ({"at": datetime.fromtimestamp(NOW + 2.5, timezone.utc)}, 2500),
            ({"at": datetime.fromtimestamp(NOW + 2.5)}, 2500),  # noqa: DTZ006
        ],
    )
    async def test_expires_on_time(
        self, system: SdlSystem, arguments: Any, expected_msec: int
    ) -> None:
        worker = await Worker.create(None, system=system)
        with patch("pysdl.process.time", return_value=NOW):
            worker.start_timer(Tick.create(), **arguments)
        due = int(NOW * 1000) + expected_msec

        await system._expire(due - 1)
        assert worker.pid() in system.timer_map
        await system._expire(due)
        assert system.timer_map == {}

    async def test_milliseconds_still_work(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        with (
            patch("pysdl.process.time", return_value=NOW),
            pytest.warns(DeprecationWarning, match="delay=seconds"),
        ):
            worker.start_timer(Tick.create(), 1500)
        due = int(NOW * 1000) + 1500

        await system._expire(due - 1)
        assert worker.pid() in system.timer_map
        await system._expire(due)
        assert system.timer_map == {}

    @pytest.mark.parametrize(
        "arguments",
        [
            {},
            {"delay": 1, "at": datetime.now(timezone.utc)},
            {"msec": 1, "delay": 1},
            {"delay": -0.1},
            {"delay": timedelta(seconds=-1)},
        ],
    )
    async def test_invalid_times(self, system: SdlSystem, arguments: Any) -> None:
        worker = await Worker.create(None, system=system)
        with pytest.raises(TimerError):
            worker.start_timer(Tick.create(), **arguments)
        assert system.timer_map == {}


class TestTerminate:
    async def test_stop_process_is_deprecated(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        with pytest.warns(DeprecationWarning, match="terminate"):
            worker.stop_process()
        assert system.proc_map == {}


class TestHandlerErrors:
    async def fail(self, system: SdlSystem) -> Worker:
        worker = await Worker.create(None, system=system)
        await worker.output(Boom.create(), worker)
        await drain(system)
        return worker

    async def test_traceback_is_logged(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        await self.fail(system)

        (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert "Error in signal handler" in record.message
        assert "Traceback" in caplog.text
        assert "in explode" in caplog.text

    async def test_plain_hook(self) -> None:
        calls: list[Any] = []
        worker = await self.fail(SdlSystem(on_error=lambda *args: calls.append(args)))

        ((process, signal, error),) = calls
        assert process is worker
        assert isinstance(signal, Boom)
        assert str(error) == "handler exploded"

    async def test_async_hook_can_stop_system(self) -> None:
        async def hook(process: SdlProcess, _: SdlSignal, __: Exception) -> None:
            process._system.stop()

        system = SdlSystem(on_error=hook)
        worker = await Worker.create(None, system=system)
        await worker.output(Boom.create(), worker)
        assert await system.run() is True

    async def test_failing_hook_is_contained(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def hook(*_: Any) -> None:
            msg = "hook exploded"
            raise RuntimeError(msg)

        await self.fail(SdlSystem(on_error=hook))
        assert "Error in on_error hook: hook exploded" in caplog.text


def test_removed_exceptions() -> None:
    for name in ("InvalidStateError", "ProcessNotFoundError", "StateTransitionError"):
        assert name not in pysdl.__all__
        assert not hasattr(sys.modules["pysdl.exceptions"], name)


def test_all_is_importable() -> None:
    assert [name for name in pysdl.__all__ if not hasattr(pysdl, name)] == []


class Door(SdlProcess):
    closed = SdlState()
    opened = SdlState("wide open")
    alias = closed

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        await self.next_state(self.closed)

    @on(closed, Boom)
    async def kick(self, _: SdlSignal) -> None:
        await self.next_state(self.opened)


class TestStateNames:
    def test_named_after_first_attribute(self) -> None:
        assert Door.closed.name() == Door.closed.id() == str(Door.closed) == "closed"
        assert Door.opened.name() == "wide open"
        assert Door.closed == SdlState("closed")
        assert hash(Door.closed) == hash(SdlState("closed"))

    async def test_usable_with_on(self, system: SdlSystem) -> None:
        door = await Door.create(None, system=system)
        await door.output(Boom.create(), door)
        await drain(system)
        assert door.current_state() is Door.opened

    async def test_unnamed_state_is_rejected(self, system: SdlSystem) -> None:
        unnamed = SdlState()
        assert unnamed == unnamed  # noqa: PLR0124
        assert unnamed != SdlState()
        assert f"{unnamed:>10}" == " <unnamed>"

        door = await Door.create(None, system=system)
        with pytest.raises(ValidationError, match="no name"):
            hash(unnamed)
        with pytest.raises(ValidationError, match="no name"):
            await door.next_state(unnamed)
        with pytest.raises(ValidationError, match="no name"):
            door._event(unnamed, Boom, door.kick)
        assert door.current_state() == start


class TestSpawn:
    async def test_child_has_parent_system_and_config(self, system: SdlSystem) -> None:
        parent = await Worker.create(None, system=system)
        child = await parent.spawn(Door, {"key": 1})

        assert isinstance(child, Door)
        assert child.get_parent() == parent.pid()
        assert child._config_data == {"key": 1}
        assert system.proc_map[child.pid()] is child

    async def test_singleton_is_shared(self, system: SdlSystem) -> None:
        parent = await Worker.create(None, system=system)
        assert await parent.spawn(Service) is await parent.spawn(Service)

    @pytest.mark.parametrize("value", [None, "Worker", Boom])
    async def test_rejects_other_types(self, system: SdlSystem, value: Any) -> None:
        parent = await Worker.create(None, system=system)
        with pytest.raises(ValidationError, match="subclass of SdlProcess"):
            await parent.spawn(value)


class TestTimerClass:
    @pytest.mark.parametrize(
        "when", [{"delay": 60}, {"at": datetime.now(timezone.utc) + timedelta(days=1)}]
    )
    async def test_returns_timer_that_can_be_stopped(
        self, system: SdlSystem, when: Any
    ) -> None:
        worker = await Worker.create(None, system=system)
        timer = worker.start_timer(Tick, **when)

        assert isinstance(timer, Tick)
        assert system.timer_map[worker.pid()][0] is timer
        worker.stop_timer(timer)
        assert system.timer_map == {}

    async def test_instance_is_returned_unchanged(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        timer = Tick.create("data")
        assert worker.start_timer(timer, delay=60) is timer

    async def test_starting_class_again_restarts(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        worker.start_timer(Tick, delay=60)
        second = worker.start_timer(Tick, delay=90)
        (active,) = system.timer_map[worker.pid()]
        assert active is second

    async def test_rejects_other_classes(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        not_a_timer: Any = Boom
        with pytest.raises(ValidationError, match="SdlTimer"):
            worker.start_timer(not_a_timer, delay=1)


class TestRun:
    def test_runs_root_process_until_stopped(self) -> None:
        seen: list[Any] = []

        class Root(SdlProcess):
            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None:
                self.start_timer(Tick, delay=0.01)

            @on(start, Tick)
            async def finish(self, _: SdlSignal) -> None:
                seen.append((self._config_data, self.get_parent()))
                self._system.stop()

        pysdl.run(Root, "config")
        assert seen == [("config", None)]

    def test_passes_error_hook(self) -> None:
        errors: list[str] = []

        class Root(SdlProcess):
            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None:
                msg = "failed"
                raise RuntimeError(msg)

        def hook(process: SdlProcess, _: SdlSignal, error: Exception) -> None:
            errors.append(str(error))
            process._system.stop()

        pysdl.run(Root, on_error=hook)
        assert errors == ["failed"]


async def test_start_handler_is_optional(
    system: SdlSystem, caplog: pytest.LogCaptureFixture
) -> None:
    class Passive(SdlProcess):
        @on(start, Boom)
        async def boom(self, _: SdlSignal) -> None: ...

    passive = await Passive.create(None, system=system)
    await drain(system)
    assert "No handler" not in caplog.text

    await passive.output(Tick.create(), passive)
    await drain(system)
    assert "No handler for signal" in caplog.text
