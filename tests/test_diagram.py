"""Tests for state_diagram()."""

from __future__ import annotations

from typing import Any

import pytest

from pysdl import (
    SdlProcess,
    SdlSignal,
    SdlStarSignal,
    SdlStartSignal,
    SdlState,
    SdlSystem,
    ValidationError,
    on,
    star,
    start,
    state_diagram,
)


class Coin(SdlSignal):
    pass


class Push(SdlSignal):
    pass


class Alarm(SdlSignal):
    pass


class Gate(SdlProcess):
    locked = SdlState()
    unlocked = SdlState()

    def is_real(self, signal: SdlSignal) -> bool:
        return signal.data == "real"

    @on(start, SdlStartSignal, to=locked)
    async def begin(self, _: SdlSignal) -> None:
        await self.next_state(self.locked)

    @on(locked, Coin, when=is_real, to=unlocked)
    async def coin(self, _: SdlSignal) -> None:
        await self.next_state(self.unlocked)

    @on(locked, Push)
    async def rattle(self, _: SdlSignal) -> None:
        pass

    @on(unlocked, Push, when=lambda self, _: True, to=(locked, unlocked))
    async def push(self, _: SdlSignal) -> None:
        pass

    @on(star, Alarm, to=locked)
    async def alarm(self, _: SdlSignal) -> None:
        await self.next_state(self.locked)

    @on(star, SdlStarSignal)
    async def anything(self, _: SdlSignal) -> None:
        pass


def test_whole_diagram() -> None:
    assert (
        state_diagram(Gate)
        == """\
---
title: Gate
---
stateDiagram-v2
    state "start" as s_start
    state "locked" as s_locked
    state "unlocked" as s_unlocked
    state "any state" as s_any
    [*] --> s_start
    s_start --> s_locked : SdlStartSignal
    s_locked --> s_unlocked : Coin [is_real]
    s_locked : Push
    s_unlocked --> s_locked : Push [condition]
    s_unlocked --> s_unlocked : Push [condition]
    s_any --> s_locked : Alarm
    s_any : any signal
"""
    )


def test_inherited_handlers() -> None:
    class Stuck(Gate):
        @on(Gate.locked, Coin)
        async def refuse(self, _: SdlSignal) -> None:
            pass

    text = state_diagram(Stuck)
    assert "s_locked : Coin\n" in text
    assert "is_real" not in text
    assert "s_any --> s_locked : Alarm" in text


def test_awkward_state_names() -> None:
    class Awkward(SdlProcess):
        @on(SdlState("a b"), Coin, to=SdlState("a-b"))
        @on(SdlState("end"), Coin, to=SdlState('say "hi"'))
        async def coin(self, _: SdlSignal) -> None:
            pass

    text = state_diagram(Awkward)
    assert 'state "a b" as s_a_b\n' in text
    assert 'state "a-b" as s_a_b_2\n' in text
    assert "s_a_b --> s_a_b_2 : Coin" in text
    assert "state \"say 'hi'\" as s_say__hi_\n" in text
    assert "[*] --> s_start" in text


def test_init_state_machine_is_mentioned() -> None:
    class Mixed(Gate):
        def _init_state_machine(self) -> None:
            self._event(start, Coin, self.coin)

    class Manual(SdlProcess):
        def _init_state_machine(self) -> None:
            pass

    assert "%% Handlers added in _init_state_machine() are not" in state_diagram(Mixed)
    assert "%%" not in state_diagram(Gate)
    with pytest.raises(ValidationError, match="Manual has no handlers"):
        state_diagram(Manual)


@pytest.mark.parametrize("value", [None, "Gate", int])
def test_not_a_process_class(value: Any) -> None:
    with pytest.raises(ValidationError, match="subclass of SdlProcess"):
        state_diagram(value)


def test_invalid_target() -> None:
    with pytest.raises(ValidationError, match="SdlState"):
        on(start, Coin, to=["locked"])  # type: ignore[list-item]


async def test_target_does_not_change_the_state_by_itself() -> None:
    class Lazy(SdlProcess):
        done = SdlState()

        @on(start, SdlStartSignal, to=done)
        async def begin(self, _: SdlSignal) -> None:
            pass

    system = SdlSystem()
    lazy = await Lazy.create(None, system=system)
    await system._process_signal(await system._get_next_signal())
    assert lazy.current_state() == start
