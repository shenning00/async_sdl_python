"""Tests that the faster paths behave like the general ones they replace."""

from __future__ import annotations

from typing import Any

import pytest

from pysdl import SdlProcess, SdlSignal, SdlStartSignal, SdlSystem, SdlTimer, on, start


class Plain(SdlSignal):
    """Keeps everything in __dict__."""


class Slotted(SdlSignal):
    """Keeps an attribute outside __dict__."""

    __slots__ = ("extra",)


class SlottedChild(Slotted):
    """Inherits a slot."""


class CustomCopy(SdlSignal):
    """Controls how it is copied."""

    extra: Any = None

    def __copy__(self) -> CustomCopy:
        new = CustomCopy.create(self.data)
        new.extra = "from __copy__"
        return new


class CustomState(SdlSignal):
    """Controls what is copied."""

    def __getstate__(self) -> dict[str, Any]:
        return {**self.__dict__, "extra": "from __getstate__"}


class DictSignal(SdlSignal, dict):  # type: ignore[type-arg]
    """Has contents that are not attributes."""


class Tick(SdlTimer):
    """Test timer."""


class Base(SdlProcess):
    """Counts Plain signals."""

    count = 0

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        pass

    @on(start, Plain)
    async def plain(self, _: SdlSignal) -> None:
        self.count += 1


class Derived(Base):
    """Adds a transition."""

    @on(start, Slotted)
    async def slotted(self, _: SdlSignal) -> None:
        pass


class TestSignalCopy:
    @pytest.mark.parametrize("signal_type", [Plain, Slotted, SlottedChild, Tick])
    def test_copies_every_attribute(self, signal_type: type[SdlSignal]) -> None:
        data = ["shared"]
        signal: Any = signal_type.create(data)
        signal.extra = "kept"
        signal.set_src("A(1.1)")

        new = signal._copy()

        assert type(new) is signal_type
        assert new is not signal
        assert new.extra == "kept"
        assert new.data is data
        new.set_src("B(1.1)")
        assert signal.src() == "A(1.1)"

    def test_only_plain_signals_take_the_fast_path(self) -> None:
        Plain.create()._copy()  # A parent's answer must not apply to subclasses
        assert Plain._check_plain()
        assert Tick._check_plain()
        for special in (Slotted, SlottedChild, CustomCopy, CustomState, DictSignal):
            assert not special._check_plain()

    def test_respects_copy_hooks_and_builtin_contents(self) -> None:
        copied: Any = CustomCopy.create()._copy()
        assert copied.extra == "from __copy__"
        copied = CustomState.create()._copy()
        assert copied.extra == "from __getstate__"
        contents = DictSignal.create()
        contents["key"] = "value"
        assert contents._copy() == {"key": "value"}


class TestTransitions:
    async def test_collected_once_per_class(self) -> None:
        system = SdlSystem()
        await Base.create(None, system=system)
        derived = await Derived.create(None, system=system)

        assert Base._decorated_transitions() is Base._decorated_transitions()
        assert {name for *_, name in Base._decorated_transitions()} == {
            "begin",
            "plain",
        }
        assert derived._lookup_transition(Slotted.create()) == derived.slotted
        assert derived._lookup_transition(Plain.create()) == derived.plain
