"""Tests for the 1.1 API additions."""

from __future__ import annotations

import functools
from typing import Any

import pytest

import pysdl
from pysdl import (
    SdlProcess,
    SdlSignal,
    SdlStartSignal,
    SdlState,
    SdlStoppingSignal,
    SdlSystem,
    SdlTimer,
    ValidationError,
    on,
    start,
)

IDLE = SdlState("idle")
BUSY = SdlState("busy")


class Ping(SdlSignal):
    """Test signal."""


class Pong(SdlSignal):
    """Second test signal."""


class Tick(SdlTimer):
    """Test timer."""


class Player(SdlProcess):
    """Defined entirely with decorators."""

    def __init__(
        self,
        parent_pid: str | None,
        config_data: Any | None = None,
        system: SdlSystem | None = None,
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.calls: list[str] = []

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        await self.next_state(IDLE)

    @on(IDLE, Ping)
    @on(IDLE, Pong)
    async def play(self, signal: SdlSignal) -> None:
        self.calls.append(f"play {signal.name()}")


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def drain(system: SdlSystem) -> None:
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


class TestOnDecorator:
    async def test_handlers_run_without_init_state_machine(
        self, system: SdlSystem
    ) -> None:
        player = await Player.create(None, system=system)
        await player.output(Ping.create(), player.pid())
        await player.output(Pong.create(), player.pid())
        await drain(system)

        assert player.current_state() == IDLE
        assert player.calls == ["play Ping", "play Pong"]

    async def test_override_keeps_transitions(self, system: SdlSystem) -> None:
        class Loud(Player):
            async def play(self, signal: SdlSignal) -> None:
                self.calls.append("LOUD")

        player = await Loud.create(None, system=system)
        await player.output(Ping.create(), player.pid())
        await drain(system)

        assert player.calls == ["LOUD"]

    async def test_subclass_transition_replaces_parent(self, system: SdlSystem) -> None:
        class Changed(Player):
            @on(IDLE, Ping)
            async def other(self, _: SdlSignal) -> None:
                self.calls.append("other")

        player = await Changed.create(None, system=system)
        await player.output(Ping.create(), player.pid())
        await player.output(Pong.create(), player.pid())
        await drain(system)

        assert player.calls == ["other", "play Pong"]

    async def test_combines_with_init_state_machine(self, system: SdlSystem) -> None:
        class Mixed(Player):
            async def explicit(self, _: SdlSignal) -> None:
                self.calls.append("explicit")

            def _init_state_machine(self) -> None:
                self._event(IDLE, Ping, self.explicit)
                self._done()

        player = await Mixed.create(None, system=system)
        await player.output(Ping.create(), player.pid())
        await player.output(Pong.create(), player.pid())
        await drain(system)

        assert player.calls == ["explicit", "play Pong"]

    @pytest.mark.parametrize(("state", "signal"), [("idle", Ping), (IDLE, "Ping")])
    def test_rejects_invalid_arguments(self, state: Any, signal: Any) -> None:
        with pytest.raises(ValidationError):
            on(state, signal)


class TestHandlerValidation:
    def test_plain_function_is_rejected(self, system: SdlSystem) -> None:
        class Bad(Player):
            def not_async(self, _: SdlSignal) -> None: ...

        process = Bad(None, system=system)
        with pytest.raises(ValidationError, match=r"not_async.*async def"):
            process._event(IDLE, Ping, process.not_async)  # type: ignore[arg-type]

    async def test_wrapped_async_and_lambda_are_accepted(
        self, system: SdlSystem
    ) -> None:
        player = await Player.create(None, system=system)
        await drain(system)

        @functools.wraps(player.play)
        def wrapped(signal: SdlSignal) -> Any:
            return player.play(signal)

        player._event(IDLE, Ping, wrapped)
        player._event(IDLE, Pong, lambda _: player.play(Pong.create()))
        await player.output(Ping.create(), player.pid())
        await player.output(Pong.create(), player.pid())
        await drain(system)

        assert player.calls == ["play Ping", "play Pong"]


class TestEventRegistration:
    async def test_calls_can_be_chained(self, system: SdlSystem) -> None:
        player = await Player.create(None, system=system)
        assert player._event(BUSY, Ping, player.play) is player


class TestDefaultStop:
    async def test_stop_without_handler_unregisters(self, system: SdlSystem) -> None:
        player = await Player.create(None, system=system)
        player.start_timer(Tick.create(), delay=1)
        await player.stop()
        await drain(system)

        assert system.proc_map == {}
        assert system.timer_map == {}

    async def test_declared_handler_keeps_control(self, system: SdlSystem) -> None:
        class Careful(Player):
            @on(BUSY, SdlStoppingSignal)
            async def cleanup(self, _: SdlSignal) -> None:
                self.terminate()

        player = await Careful.create(None, system=system)
        await player.stop()
        await drain(system)
        assert player.pid() in system.proc_map  # not BUSY, so not handled

        await player.next_state(BUSY)
        await player.stop()
        await drain(system)
        assert player.pid() not in system.proc_map


class TestConveniences:
    @pytest.mark.parametrize("cls", [Ping, Tick])
    def test_create_accepts_data_keyword(self, cls: type[SdlSignal]) -> None:
        assert cls.create(data={"n": 1}).data == {"n": 1}
        assert cls(data=2).data == 2
        assert cls.create(3).data == 3

    async def test_output_accepts_process(self, system: SdlSystem) -> None:
        a = await Player.create(None, system=system)
        b = await Player.create(None, system=system)
        assert await a.output(Ping.create(), b) is True
        await drain(system)

        assert b.calls == ["play Ping"]
        assert a.calls == []

    @pytest.mark.parametrize("name", ["star", "wait", "on", "LogCategory"])
    def test_exports(self, name: str) -> None:
        assert name in pysdl.__all__
        assert hasattr(pysdl, name)

    def test_camel_case_timer_methods_are_deprecated(self, system: SdlSystem) -> None:
        timer = Tick.create()
        timer.set_src("P(1.1)")
        with pytest.warns(DeprecationWarning, match="start_timer"):
            system.startTimer(timer)
        assert system.timer_map == {"P(1.1)": [timer]}
        with pytest.warns(DeprecationWarning, match="stop_timer"):
            assert system.stopTimer(timer) is True
        assert system.timer_map == {}
