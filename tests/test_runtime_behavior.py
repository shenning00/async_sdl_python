"""Tests for timers, main loop recovery, and logging as users see them."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import pysdl
from pysdl import (
    LogCategory,
    QueueError,
    SdlLogger,
    SdlProcess,
    SdlProcessNotExistSignal,
    SdlSignal,
    SdlSingletonProcess,
    SdlStarSignal,
    SdlStartSignal,
    SdlState,
    SdlSystem,
    SdlTimer,
    SignalDeliveryError,
    on,
    star,
    start,
)

IDLE = SdlState("idle")


class Message(SdlSignal):
    """Recorded by Worker."""


class Boom(SdlSignal):
    """Makes Worker's handler raise."""


class Tick(SdlTimer):
    """Test timer."""


class Worker(SdlProcess):
    """Records every signal except Boom, which raises."""

    def __init__(
        self,
        parent_pid: str | None,
        config_data: Any | None = None,
        system: SdlSystem | None = None,
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.received: list[SdlSignal] = []

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        await self.next_state(IDLE)

    @on(IDLE, Boom)
    async def explode(self, _: SdlSignal) -> None:
        msg = "handler exploded"
        raise RuntimeError(msg)

    @on(star, SdlStarSignal)
    async def record(self, signal: SdlSignal) -> None:
        self.received.append(signal)


class Service(Worker, SdlSingletonProcess):
    """Singleton, so its PID is reused when it is recreated."""


@pytest.fixture(autouse=True)
def debug_logging(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="pysdl")


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


@pytest.fixture
async def worker(system: SdlSystem) -> Worker:
    process = await Worker.create(None, system=system)
    await drain(system)
    return process


async def drain(system: SdlSystem) -> None:
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


class TestTimers:
    async def test_relative_delay_is_respected(
        self, system: SdlSystem, worker: Worker
    ) -> None:
        with patch("pysdl.process.monotonic", return_value=1000.0):
            worker.start_timer(Tick.create(), delay=0.25)

        await system._expire(1_000_249)
        await drain(system)
        assert worker.received == []

        await system._expire(1_000_250)
        await drain(system)
        assert [type(s) for s in worker.received] == [Tick]
        assert worker.received[0].src() == worker.pid()

    async def test_stop_with_equal_timer(
        self, system: SdlSystem, worker: Worker
    ) -> None:
        worker.start_timer(Tick.create(), delay=1)
        worker.stop_timer(Tick.create())

        assert system.timer_map == {}

    async def test_handled_timer_is_no_longer_active(
        self, system: SdlSystem, worker: Worker
    ) -> None:
        worker.start_timer(Tick.create(), delay=0)
        await system._expire(sys.maxsize)
        await drain(system)

        assert len(worker.received) == 1
        assert system.stop_timer(worker.received[0]) is False  # type: ignore[arg-type]

    async def test_stopped_process_does_not_leak_timer_to_successor(
        self, system: SdlSystem
    ) -> None:
        first = await Service.create(None, system=system)
        await drain(system)
        first.start_timer(Tick.create(), delay=0)
        await system._expire(sys.maxsize)

        first.terminate()
        second = await Service.create(None, system=system)
        await drain(system)

        assert second.pid() == first.pid()
        assert second.received == []

    def test_equal_timers_are_not_ordered(self) -> None:
        a, b = Tick.create(), Tick.create()
        assert not a < b
        assert not a > b


class TestMissingDestination:
    async def test_sender_is_told_what_failed(
        self, system: SdlSystem, worker: Worker, caplog: pytest.LogCaptureFixture
    ) -> None:
        assert await worker.output(Message.create(), "Gone(9.9)") is False
        await drain(system)

        (error,) = worker.received
        assert isinstance(error, SdlProcessNotExistSignal)
        assert error.src() == "SdlSystem"
        assert error.get_data("destination") == "Gone(9.9)"
        assert error.get_data("original_signal") == "Message"
        assert "Signal Message to nonexistent process Gone(9.9)" in caplog.text

    async def test_unknown_sender_is_ignored(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        signal = Message.create()
        signal.set_src("AlsoGone(8.8)")
        signal.set_dst("Gone(9.9)")

        assert await system.output(signal) is False
        assert system._get_queue().empty()
        assert "Failed to send error signal" not in caplog.text


class TestMainLoop:
    """Each fault must be logged, and the loop must keep delivering signals."""

    async def test_survives_handler_error(
        self,
        system: SdlSystem,
        worker: Worker,
        run_until: Any,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        await worker.output(Boom.create(), worker)
        await worker.output(Message.create(), worker)
        await run_until(system, lambda: worker.received)

        assert "Error in signal handler" in caplog.text
        assert "handler exploded" in caplog.text

    async def test_survives_signal_without_destination(
        self,
        system: SdlSystem,
        worker: Worker,
        run_until: Any,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        await system._enqueue(Message.create())
        await worker.output(Message.create(), worker)
        await run_until(system, lambda: worker.received)

        assert "Validation error processing signal" in caplog.text

    @pytest.mark.parametrize(
        ("method", "error", "logged"),
        [
            ("_get_next_signal", QueueError("lost"), "Queue error in main loop"),
            ("_process_signal", RuntimeError("lost"), "Unexpected error in main loop"),
            ("_expire", RuntimeError("lost"), "Error processing timer expiration"),
        ],
    )
    async def test_survives_internal_error(
        self,
        *,
        system: SdlSystem,
        worker: Worker,
        run_until: Any,
        caplog: pytest.LogCaptureFixture,
        method: str,
        error: Exception,
        logged: str,
    ) -> None:
        def messages(process: Worker) -> list[SdlSignal]:
            return [s for s in process.received if isinstance(s, Message)]

        original = getattr(system, method)
        failures = [error]

        async def fail_once(*args: Any) -> Any:
            if failures:
                raise failures.pop()
            return await original(*args)

        worker.start_timer(Tick, delay=0)  # _expire() is only called if one is due
        await worker.output(Message.create(1), worker)
        await worker.output(Message.create(2), worker)
        with patch.object(system, method, fail_once):
            await run_until(system, lambda: messages(worker))

        assert messages(worker)[-1].data in (1, 2)
        assert logged in caplog.text

    async def test_keyboard_interrupt_stops(
        self, system: SdlSystem, worker: Worker, caplog: pytest.LogCaptureFixture
    ) -> None:
        worker.start_timer(Tick, delay=0)  # _expire() is only called if one is due
        await system._enqueue(Message.create())
        with patch.object(system, "_expire", side_effect=KeyboardInterrupt):
            assert await system.run() is True
        assert "Keyboard interrupt received" in caplog.text

    async def test_busy_system_lets_other_tasks_run(
        self, system: SdlSystem, worker: Worker, run_until: Any
    ) -> None:
        count = 5000  # Takes much longer than the system runs without yielding
        for _ in range(count):
            await worker.output(Message.create(), worker)
        seen: list[int] = []

        def condition() -> bool:
            seen.append(len(worker.received))
            return len(worker.received) == count

        await run_until(system, condition)

        assert any(0 < handled < count for handled in seen)


class TestLogOutput:
    async def test_lifecycle_is_traced(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        process = await Worker.create("Parent(1.1)", system=system)
        await drain(system)
        process.start_timer(Tick.create(), delay=1)
        await process.output(Message.create(), "Gone(9.9)")
        process.terminate()

        def rows(event: str) -> list[str]:
            return [m for m in caplog.messages if m.startswith(f"|{event} ")]

        for event in ("Registered", "Created", "Stopped", "Unregistered"):
            assert len(rows(event)) == 1, event
            assert process.pid() in rows(event)[0]
        assert "Parent(1.1)" in rows("Created")[0]
        assert "1 timers" in rows("TimersCleared")[0]
        assert "SdlStartSignal" in rows("SdlSig")[0]
        assert "SdlProcessNotExistSignal" in rows("SdlProcessNotExist")[0]
        initial, first = [" ".join(row.split()) for row in rows("SdlState")]
        assert "|start |none |" in initial
        assert "|idle |start |" in first

    async def test_unhandled_signal_is_reported(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        class Picky(SdlProcess):
            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None: ...

        process = await Picky.create(None, system=system)
        await process.output(Message.create(), process)
        await drain(system)

        warnings = [m for m in caplog.messages if m.startswith("No handler for signal")]
        assert len(warnings) == 1
        assert "Message" in warnings[0]

    async def test_duplicate_registration_is_reported(
        self, system: SdlSystem, worker: Worker, caplog: pytest.LogCaptureFixture
    ) -> None:
        assert system.register(worker) is False
        assert f"Process {worker.pid()} already registered" in caplog.text

    async def test_queue_failures_are_reported(
        self, system: SdlSystem, worker: Worker, caplog: pytest.LogCaptureFixture
    ) -> None:
        queue = system._get_queue()
        with (
            patch.object(queue, "put", side_effect=RuntimeError("full")),
            pytest.raises(SignalDeliveryError),
        ):
            await worker.output(Message.create(), worker)
        with (
            patch.object(queue, "get", side_effect=RuntimeError("broken")),
            pytest.raises(QueueError),
        ):
            await system._get_next_signal()

        assert any(m.startswith("Failed to enqueue signal") for m in caplog.messages)
        assert "Failed to deliver signal" in caplog.text
        assert "Failed to get next signal from queue" in caplog.text

    def test_unaddressed_signal_can_be_logged(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        SdlLogger.signal("SdlSig", Message.create(), Worker(None, system=system))
        assert caplog.messages[-1].count("|None") == 3  # dst, src, data


class TestLoggerDefaults:
    """Checked in a new interpreter, because other tests reconfigure the logger."""

    @staticmethod
    def run_python(code: str, **env: str) -> str:
        clean = {k: v for k, v in os.environ.items() if not k.startswith("SDL_LOG_")}
        clean["PYTHONPATH"] = str(Path(pysdl.__file__).parents[1])
        return subprocess.run(
            [sys.executable, "-c", code],
            env={**clean, **env},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_import_leaves_logging_alone(self) -> None:
        output = self.run_python(
            "import logging, pysdl; root = logging.getLogger();"
            "log = logging.getLogger('pysdl');"
            "print(root.handlers, root.level == logging.WARNING, log.handlers);"
            "pysdl.SdlLogger.info('hidden')"
        )
        assert output == "[] True []"

    def test_configure_shows_everything_on_stdout(self) -> None:
        output = self.run_python(
            "from pysdl import SdlLogger as L; L.configure(); L.configure();"
            "L.debug('visible'); c = L.get_configuration();"
            "print(c['level'], len(c['categories']), all(c['categories'].values()))"
        )
        message, config = output.splitlines()
        assert message.endswith("visible")
        assert config == f"DEBUG {len(LogCategory)} True"

    def test_configure_respects_application_logging(self) -> None:
        output = self.run_python(
            "import logging, sys; from pysdl import SdlLogger as L;"
            "logging.basicConfig(stream=sys.stdout, format='APP %(message)s');"
            "L.configure(level='INFO'); L.info('once')"
        )
        assert output == "APP once"

    def test_environment_applies_to_plain_messages(self) -> None:
        code = "from pysdl import SdlLogger as L; L.info('hello')"
        assert self.run_python(code) == ""
        assert self.run_python(code, SDL_LOG_LEVEL="INFO").endswith("hello")
        assert self.run_python(code, SDL_LOG_LEVEL="ERROR") == ""

    def test_environment_is_applied_on_first_use(self) -> None:
        output = self.run_python(
            "from pysdl import SdlLogger as L, LogCategory as C;"
            "L.is_enabled(C.SIGNALS); print(L.get_configuration()['level'])",
            SDL_LOG_LEVEL="ERROR",
        )
        assert output == "ERROR"

    def test_configure_keeps_other_settings(self) -> None:
        output = self.run_python(
            "from pysdl import SdlLogger as L;"
            "L.configure(categories={'signals': False}); L.configure(level='INFO');"
            "print(L.get_configuration()['categories']['signals'])"
        )
        assert output == "False"
