"""Tests for conditions on handlers: @on(state, signal, when=...)."""

from __future__ import annotations

from time import monotonic
from typing import Any

import pytest

from pysdl import (
    SdlLogger,
    SdlProcess,
    SdlSignal,
    SdlStarSignal,
    SdlState,
    SdlStateMachine,
    SdlStoppingSignal,
    SdlSystem,
    SdlTimer,
    SdlWorkFailedSignal,
    ValidationError,
    on,
    star,
    start,
)


class Click(SdlSignal):
    pass


class Other(SdlSignal):
    pass


class Recorder(SdlProcess):
    """Base for processes that record which handlers ran."""

    def __init__(
        self, parent_pid: str | None, config_data: Any = None, *, system: SdlSystem
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.calls: list[Any] = []


class Button(Recorder):
    enabled = True

    def is_large(self, signal: SdlSignal) -> bool:
        return bool(signal.data and signal.data > 10)

    @on(start, Click, when=is_large)
    async def large(self, _: SdlSignal) -> None:
        self.calls.append("large")

    @on(start, Click, when=lambda self, _: self.enabled)
    async def click(self, _: SdlSignal) -> None:
        self.calls.append("click")


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def send(process: Any, *signals: SdlSignal) -> list[Any]:
    """Handle signals, and return the calls they led to."""
    system = process.system
    process.calls.clear()
    for signal in signals:
        await process.output(signal, process)
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())
    return list(process.calls)


class TestChoice:
    async def test_first_that_holds_is_used(self, system: SdlSystem) -> None:
        button = await Button.create(None, system=system)
        assert await send(button, Click.create(5), Click.create(50)) == [
            "click",
            "large",
        ]

    async def test_unhandled_signals_still_give_a_warning(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        button = await Button.create(None, system=system)
        await send(button, Other.create())
        assert "No handler" in caplog.text

    async def test_checked_when_the_signal_is_handled(self, system: SdlSystem) -> None:
        class Once(Recorder):
            @on(start, Click, when=lambda self, _: not self.calls)
            async def click(self, _: SdlSignal) -> None:
                self.calls.append("click")

        once = await Once.create(None, system=system)
        assert await send(once, Click.create(), Click.create()) == ["click"]

    async def test_handler_without_condition_is_last(self, system: SdlSystem) -> None:
        class Fallback(Recorder):
            @on(start, Click)
            async def otherwise(self, _: SdlSignal) -> None:
                self.calls.append("otherwise")

            @on(start, Click, when=lambda self, signal: signal.data == 1)
            async def one(self, _: SdlSignal) -> None:
                self.calls.append("one")

        process = await Fallback.create(None, system=system)
        assert await send(process, Click.create(1), Click.create(2)) == [
            "one",
            "otherwise",
        ]

    async def test_all_priority_levels(self, system: SdlSystem) -> None:
        class Levels(Recorder):
            level = 0

            @on(star, SdlStarSignal, when=lambda self, _: self.level <= 4)
            async def fourth(self, _: SdlSignal) -> None:
                self.calls.append(4)

            @on(start, SdlStarSignal, when=lambda self, _: self.level <= 3)
            async def third(self, _: SdlSignal) -> None:
                self.calls.append(3)

            @on(star, Click, when=lambda self, _: self.level <= 2)
            async def second(self, _: SdlSignal) -> None:
                self.calls.append(2)

            @on(start, Click, when=lambda self, _: self.level <= 1)
            async def first(self, _: SdlSignal) -> None:
                self.calls.append(1)

        process = await Levels.create(None, system=system)
        await send(process)
        for level, expected in ((1, [1]), (2, [2]), (3, [3]), (4, [4]), (5, [])):
            process.level = level
            assert await send(process, Click.create()) == expected


class Enable(SdlSignal):
    pass


class Move(SdlSignal):
    pass


class Tick(SdlTimer):
    pass


class Gated(Recorder):
    """Handles numbers up to a limit, which other signals can change."""

    elsewhere = SdlState()
    nowhere = SdlState()
    limit = 0

    @on(start, Click, when=lambda self, signal: signal.data <= self.limit)
    async def click(self, signal: SdlSignal) -> None:
        self.calls.append(signal.data)

    @on(star, Enable)
    async def enable(self, signal: SdlSignal) -> None:
        assert signal.data is not None
        self.limit = signal.data

    @on(star, Move)
    async def move(self, signal: SdlSignal) -> None:
        assert isinstance(signal.data, SdlState)
        await self.next_state(signal.data)

    @on(elsewhere, Click)
    async def click_elsewhere(self, signal: SdlSignal) -> None:
        self.calls.append(f"elsewhere {signal.data}")

    @on(start, Tick, when=lambda self, _: self.limit > 0)
    async def tick(self, _: SdlSignal) -> None:
        self.calls.append("tick")

    @on(start, SdlStoppingSignal, when=lambda self, _: self.limit > 0)
    async def stopping(self, _: SdlSignal) -> None:
        self.terminate()


class TestWaiting:
    async def test_until_the_condition_holds(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        gated = await Gated.create(None, system=system)
        assert await send(gated, Click.create(1), Other.create()) == []
        assert await send(gated, Enable.create(1)) == [1]
        assert await send(gated, Enable.create(2)) == []
        assert gated._save_signals == []
        assert gated._waiting_count == 0
        assert "signal" in caplog.text
        assert "(Click)" not in caplog.text

    async def test_order_of_arrival(self, system: SdlSystem) -> None:
        gated = await Gated.create(None, system=system)
        signals = [Click.create(n) for n in (3, 1, 2, 9)]
        calls = await send(gated, *signals, Enable.create(3), Click.create(0))
        assert calls == [3, 1, 2, 0]
        assert await send(gated, Enable.create(9)) == [9]

    async def test_each_handled_signal_can_release_the_next(
        self, system: SdlSystem
    ) -> None:
        class Countdown(Recorder):
            expected = 3

            @on(start, Click, when=lambda self, signal: signal.data == self.expected)
            async def click(self, signal: SdlSignal) -> None:
                self.calls.append(signal.data)
                self.expected -= 1

        process = await Countdown.create(None, system=system)
        assert await send(process, *map(Click.create, (1, 2, 3))) == [3, 2, 1]

    async def test_handled_in_the_next_state(self, system: SdlSystem) -> None:
        gated = await Gated.create(None, system=system)
        signals = [Click.create(1), Click.create(2), Move.create(gated.elsewhere)]
        calls = await send(gated, *signals, Click.create(3))
        assert calls == ["elsewhere 1", "elsewhere 2", "elsewhere 3"]
        assert gated._waiting_count == 0

    async def test_dropped_in_a_state_without_a_handler(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        gated = await Gated.create(None, system=system)
        assert await send(gated, Click.create(1), Move.create(gated.nowhere)) == []
        assert "No handler" in caplog.text
        assert "(Click)" in caplog.text
        assert await send(gated, Enable.create(1), Move.create(start)) == []

    async def test_keeps_its_place_among_saved_signals(self, system: SdlSystem) -> None:
        class Saver(Gated):
            @on(start, Other)
            async def other(self, signal: SdlSignal) -> None:
                await self.save_signal(signal)

            @on(Gated.elsewhere, Other)
            async def other_elsewhere(self, _: SdlSignal) -> None:
                self.calls.append("other")

        saver = await Saver.create(None, system=system)
        # A saved signal does not come back just because a condition holds
        assert await send(
            saver, Click.create(1), Other.create(), Click.create(2), Enable.create(1)
        ) == [1]
        assert await send(saver, Move.create(saver.elsewhere)) == [
            "other",
            "elsewhere 2",
        ]

    async def test_otherwise_handler_drops_it(self, system: SdlSystem) -> None:
        class Dropping(Gated):
            @on(start, Click, when=lambda self, signal: signal.data <= self.limit)
            async def click(self, signal: SdlSignal) -> None:
                self.calls.append(signal.data)

            @on(start, Click)
            async def ignore(self, _: SdlSignal) -> None:
                pass

        process = await Dropping.create(None, system=system)
        assert await send(process, Click.create(1), Enable.create(1)) == []

    @pytest.mark.parametrize(
        ("state", "signal"),
        [(star, Click), (start, SdlStarSignal), (star, SdlStarSignal)],
    )
    async def test_star_handler_takes_it_instead(
        self, system: SdlSystem, state: SdlState, signal: type[SdlSignal]
    ) -> None:
        class WithStar(Gated):
            @on(state, signal)
            async def anything(self, signal: SdlSignal) -> None:
                if isinstance(signal, Click):
                    self.calls.append(f"star {signal.data}")

        process = await WithStar.create(None, system=system)
        signals = [Click.create(1), Enable.create(1), Click.create(1)]
        assert await send(process, *signals) == ["star 1", 1]
        assert process._save_signals == []

    async def test_condition_on_the_star_signal(self, system: SdlSystem) -> None:
        class Asleep(Recorder):
            awake = False

            @on(start, Enable)
            async def wake(self, _: SdlSignal) -> None:
                self.awake = True

            @on(start, SdlStarSignal, when=lambda self, _: self.awake)
            async def anything(self, signal: SdlSignal) -> None:
                self.calls.append(signal.name())

        process = await Asleep.create(None, system=system)
        assert await send(process, Click.create(), Enable.create()) == [
            "SdlStartSignal",
            "Click",
        ]

    async def test_condition_that_starts_to_raise(self, system: SdlSystem) -> None:
        errors: list[Exception] = []
        system.on_error = lambda process, signal, error: errors.append(error)
        gated = await Gated.create(None, system=system)
        await send(gated, Click.create(1), Click.create(2))
        await send(gated, Enable.create("many"))

        assert [type(error) for error in errors] == [TypeError, TypeError]
        assert gated._save_signals == []

    async def test_stopping_a_timer_cancels_its_expiry(self, system: SdlSystem) -> None:
        gated = await Gated.create(None, system=system)
        timers = [gated.start_timer(Tick, delay=0), Tick.create()]
        timers[1].set_appcorr(1)
        gated.start_timer(timers[1], delay=0)
        await system._expire(round(monotonic() * 1000) + 1)
        assert await send(gated) == []
        assert gated._waiting_count == 2

        gated.stop_timer(timers[0])
        assert await send(gated, Enable.create(1)) == ["tick"]
        assert gated._save_signals == []
        assert gated._waiting_count == 0

    async def test_process_stops_when_the_condition_holds(
        self, system: SdlSystem
    ) -> None:
        gated = await Gated.create(None, system=system)
        await gated.stop()
        await send(gated, Click.create(5))
        assert gated.pid() in system.proc_map
        await send(gated, Enable.create(1))
        assert system.proc_map == {}

    async def test_failed_work(self, system: SdlSystem) -> None:
        class Patient(Gated):
            @on(start, SdlWorkFailedSignal, when=lambda self, _: self.limit > 0)
            async def failed(self, _: SdlSignal) -> None:
                self.calls.append("failed")

        process = await Patient.create(None, system=system)
        failure = SdlWorkFailedSignal(ValueError(), Click)
        assert await send(process, failure) == []
        assert await send(process, Enable.create(1)) == ["failed"]


class TestInheritance:
    async def test_subclass_condition_is_tried_first(self, system: SdlSystem) -> None:
        class Special(Button):
            @on(start, Click, when=lambda self, signal: signal.data == 50)
            async def fifty(self, _: SdlSignal) -> None:
                self.calls.append("fifty")

        special = await Special.create(None, system=system)
        assert await send(
            special, Click.create(50), Click.create(60), Click.create(1)
        ) == ["fifty", "large", "click"]

    async def test_subclass_without_condition_replaces_all(
        self, system: SdlSystem
    ) -> None:
        class Plain(Button):
            @on(start, Click)
            async def any_click(self, _: SdlSignal) -> None:
                self.calls.append("any")

        plain = await Plain.create(None, system=system)
        assert await send(plain, Click.create(50)) == ["any"]

    async def test_overriding_a_method_keeps_its_condition(
        self, system: SdlSystem
    ) -> None:
        class Loud(Button):
            async def click(self, _: SdlSignal) -> None:
                self.calls.append("CLICK")

        loud = await Loud.create(None, system=system)
        assert await send(loud, Click.create()) == ["CLICK"]
        loud.enabled = False
        assert await send(loud, Click.create()) == []

    async def test_declaring_a_method_again_replaces_its_condition(
        self, system: SdlSystem
    ) -> None:
        class Reverse(Button):
            @on(start, Click, when=lambda self, _: not self.enabled)
            async def click(self, _: SdlSignal) -> None:
                self.calls.append("reverse")

        reverse = await Reverse.create(None, system=system)
        assert await send(reverse, Click.create()) == []
        reverse.enabled = False
        assert await send(reverse, Click.create()) == ["reverse", "reverse"]


class TestEventMethod:
    async def test_condition_gets_the_signal(self, system: SdlSystem) -> None:
        class Manual(Recorder):
            def _init_state_machine(self) -> None:
                self._event(start, Click, self.click, when=self.is_even)
                self._event(start, Click, self.otherwise)
                self._done()

            def is_even(self, signal: SdlSignal) -> bool:
                return bool(signal.data % 2 == 0)

            async def click(self, _: SdlSignal) -> None:
                self.calls.append("even")

            async def otherwise(self, _: SdlSignal) -> None:
                self.calls.append("odd")

        manual = await Manual.create(None, system=system)
        assert await send(manual, Click.create(2), Click.create(3)) == ["even", "odd"]


class TestErrors:
    async def test_condition_that_raises_is_reported(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        class Broken(Recorder):
            @on(start, Click, when=lambda self, _: self.missing)
            async def click(self, _: SdlSignal) -> None:
                self.calls.append("click")

        errors: list[Any] = []
        system.on_error = lambda *args: errors.append(args)
        broken = await Broken.create(None, system=system)
        assert await send(broken, Click.create()) == []

        ((process, signal, error),) = errors
        assert process is broken
        assert isinstance(signal, Click)
        assert isinstance(error, AttributeError)
        assert "missing" in caplog.text

    @pytest.mark.parametrize("when", [True, "enabled"])
    def test_not_a_function(self, when: Any) -> None:
        with pytest.raises(ValidationError, match="function"):
            on(start, Click, when=when)

    def test_async_condition(self) -> None:
        async def check(process: Any, signal: Any) -> bool:
            return False

        with pytest.raises(ValidationError, match="async"):
            on(start, Click, when=check)
        with pytest.raises(ValidationError, match="async"):
            SdlStateMachine().state(start).event(Click).handler(
                check,
                when=check,  # type: ignore[arg-type]
            )

    def test_handles_counts_conditional_handlers(self) -> None:
        async def handler(_: SdlSignal) -> None:
            pass

        machine = SdlStateMachine()
        machine.state(SdlState("a")).event(Click).handler(handler, when=lambda _: False)
        assert machine.handles(Click)
        assert not machine.handles(Other)


async def test_waiting_signal_is_logged_for_debugging(
    system: SdlSystem, caplog: pytest.LogCaptureFixture
) -> None:
    button = await Button.create(None, system=system)
    button.enabled = False
    SdlLogger.configure(level="DEBUG", categories={"system": True})
    try:
        await send(button, Click.create())
    finally:
        SdlLogger.configure(reset=True)
    assert "Signal Click waits for a condition in state start" in caplog.text
