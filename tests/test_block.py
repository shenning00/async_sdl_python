"""Tests for SdlBlock, a process that owns everything created inside it."""

from __future__ import annotations

from typing import Any

import pytest

from pysdl import (
    SdlBlock,
    SdlProcess,
    SdlSignal,
    SdlSingletonProcess,
    SdlStartSignal,
    SdlState,
    SdlStoppingSignal,
    SdlSystem,
    SdlTimer,
    ValidationError,
    on,
    star,
    start,
)


class Clicked(SdlSignal):
    pass


class Answer(SdlSignal):
    pass


class Goodbye(SdlSignal):
    pass


class Tick(SdlTimer):
    pass


class Plain(SdlProcess):
    """Has no stopping handler. Can create others."""

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        pass


class Service(SdlSingletonProcess):
    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        pass


class Polite(SdlProcess):
    """Says goodbye to its parent before it stops."""

    @on(star, SdlStoppingSignal)
    async def stopping(self, _: SdlSignal) -> None:
        parent = self.get_parent()
        assert parent is not None
        await self.output(Goodbye.create(self.pid()), parent)
        self.terminate()


class Stubborn(SdlProcess):
    """Ignores requests to stop, but counts them."""

    asked = 0

    @on(star, SdlStoppingSignal)
    async def stopping(self, _: SdlSignal) -> None:
        self.asked += 1


class Block(SdlBlock):
    """Records what happens to it."""

    def __init__(
        self, parent_pid: str | None, config_data: Any = None, *, system: SdlSystem
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.events: list[str] = []

    @on(star, Goodbye)
    async def goodbye(self, signal: SdlSignal) -> None:
        self.events.append(f"goodbye {signal.data}")

    @on(star, SdlStoppingSignal)
    async def stopping(self, _: SdlSignal) -> None:
        self.events.append("stopping")
        self.terminate()


class SimpleBlock(SdlBlock):
    """Has no stopping handler."""

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        pass


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def drain(system: SdlSystem) -> None:
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


class TestDialog:
    """The example in the documentation, run by a real event loop."""

    async def test_answering_stops_the_buttons(
        self, system: SdlSystem, run_until: Any
    ) -> None:
        class Button(SdlProcess):
            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None:
                if self._config_data == "Keep":
                    parent = self.get_parent()
                    assert parent is not None
                    await self.output(Clicked.create("Keep"), parent)

        class Dialog(SdlBlock):
            asking = SdlState()

            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None:
                await self.spawn(Button, "Keep")
                await self.spawn(Button, "Discard")
                await self.next_state(self.asking)

            @on(asking, Clicked)
            async def clicked(self, signal: SdlSignal) -> None:
                parent = self.get_parent()
                assert parent is not None
                await self.output(Answer.create(signal.data), parent)
                self.terminate()

        class App(SdlProcess):
            answer = None

            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None:
                await self.spawn(Dialog)

            @on(start, Answer)
            async def answered(self, signal: SdlSignal) -> None:
                self.answer = signal.data

        app = await App.create(None, system=system)
        await run_until(system, lambda: app.answer)

        assert app.answer == "Keep"
        assert list(system.proc_map.values()) == [app]


class TestOwnership:
    async def test_indirect_creations_are_owned(self, system: SdlSystem) -> None:
        block = await SimpleBlock.create(None, system=system)
        child = await block.spawn(Plain)
        await child.spawn(Plain)
        inner = await child.spawn(SimpleBlock)
        await (await inner.spawn(Plain)).spawn(Plain)
        block.terminate()

        assert system.proc_map == {}

    async def test_survives_the_parent(self, system: SdlSystem) -> None:
        block = await SimpleBlock.create(None, system=system)
        child = await block.spawn(Plain)
        grandchild = await child.spawn(Plain)
        child.terminate()
        assert list(system.proc_map.values()) == [block, grandchild]

        block.terminate()
        assert system.proc_map == {}

    async def test_create_with_parent_pid(self, system: SdlSystem) -> None:
        block = await SimpleBlock.create(None, system=system)
        await Plain.create(block.pid(), system=system)
        block.terminate()

        assert system.proc_map == {}

    async def test_unrelated_processes_keep_running(self, system: SdlSystem) -> None:
        root = await Plain.create(None, system=system)
        block = await root.spawn(SimpleBlock)
        other = await root.spawn(SimpleBlock)
        in_other = await other.spawn(Plain)
        await block.spawn(Plain)
        block.terminate()

        assert list(system.proc_map.values()) == [root, other, in_other]

    async def test_inner_block_leaves_outer_running(self, system: SdlSystem) -> None:
        outer = await SimpleBlock.create(None, system=system)
        inner = await outer.spawn(SimpleBlock)
        await inner.spawn(Plain)
        inner.terminate()

        assert list(system.proc_map.values()) == [outer]
        assert outer._members == {}

    async def test_ordinary_processes_do_not_own(self, system: SdlSystem) -> None:
        parent = await Plain.create(None, system=system)
        child = await parent.spawn(Plain)
        parent.terminate()

        assert list(system.proc_map.values()) == [child]
        # Creating a process after stopping still works outside a block
        await parent.spawn(Plain)

    async def test_singleton_belongs_to_its_first_creator(
        self, system: SdlSystem
    ) -> None:
        first = await SimpleBlock.create(None, system=system)
        second = await SimpleBlock.create(None, system=system)
        service = await first.spawn(Service)
        assert await second.spawn(Service) is service

        second.terminate()
        assert service.pid() in system.proc_map
        first.terminate()
        assert system.proc_map == {}

    async def test_singleton_block(self, system: SdlSystem) -> None:
        class Only(SdlBlock, SdlSingletonProcess):
            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None:
                pass

        old = await Only.create(None, system=system)
        assert await Only.create(None, system=system) is old
        await old.spawn(Plain)
        old.terminate()
        assert system.proc_map == {}

        new = await Only.create(None, system=system)
        child = await new.spawn(Plain)
        old.terminate()
        assert list(system.proc_map.values()) == [new, child]


class TestTerminate:
    async def test_timers_and_queued_signals_go_too(self, system: SdlSystem) -> None:
        block = await SimpleBlock.create(None, system=system)
        child = await block.spawn(Polite)
        child.start_timer(Tick, delay=60)
        await child.stop()
        block.terminate()
        await drain(system)

        assert system.timer_map == {}
        assert system.proc_map == {}

    async def test_by_a_member(self, system: SdlSystem) -> None:
        block = await SimpleBlock.create(None, system=system)

        class Quitter(SdlProcess):
            @on(start, SdlStartSignal)
            async def begin(self, _: SdlSignal) -> None:
                block.terminate()

        await block.spawn(Quitter)
        await block.spawn(Plain)
        await drain(system)

        assert system.proc_map == {}

    async def test_unregister(self, system: SdlSystem) -> None:
        block = await SimpleBlock.create(None, system=system)
        await block.spawn(Plain)
        system.unregister(block)

        assert system.proc_map == {}

    async def test_member_whose_terminate_fails(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        class Broken(Plain):
            def terminate(self) -> None:
                msg = "broken"
                raise RuntimeError(msg)

        class Refuses(Plain):
            def terminate(self) -> None:
                pass

        block = await SimpleBlock.create(None, system=system)
        for process_type in (Plain, Broken, Refuses, Plain):
            await block.spawn(process_type)
        block.terminate()

        assert system.proc_map == {}
        assert "broken" in caplog.text

    @pytest.mark.parametrize("stop_block", [True, False])
    async def test_nothing_can_be_created_afterwards(
        self, system: SdlSystem, stop_block: bool
    ) -> None:
        block = await SimpleBlock.create(None, system=system)
        child = await block.spawn(Plain)
        (block if stop_block else child).terminate()

        with pytest.raises(ValidationError, match="has stopped"):
            await child.spawn(Plain)


class TestStop:
    async def test_members_finish_before_the_block(self, system: SdlSystem) -> None:
        block = await Block.create(None, system=system)
        first = await block.spawn(Polite)
        second = await block.spawn(Polite)
        await block.stop()
        await drain(system)

        assert block.events == [f"goodbye {second}", f"goodbye {first}", "stopping"]
        assert system.proc_map == {}
        assert system.timer_map == {}

    async def test_without_handlers(self, system: SdlSystem) -> None:
        block = await SimpleBlock.create(None, system=system)
        await block.spawn(Plain)
        inner = await block.spawn(SimpleBlock)
        await inner.spawn(Plain)
        await block.stop()
        await drain(system)

        assert system.proc_map == {}

    async def test_empty_block(self, system: SdlSystem) -> None:
        block = await Block.create(None, system=system)
        await block.stop()
        await drain(system)

        assert block.events == ["stopping"]

    async def test_nested(self, system: SdlSystem) -> None:
        outer = await Block.create(None, system=system)
        inner = await outer.spawn(Block)
        leaf = await inner.spawn(Polite)
        await outer.stop()
        await drain(system)

        assert inner.events == [f"goodbye {leaf}", "stopping"]
        assert outer.events == ["stopping"]
        assert system.proc_map == {}

    async def test_members_created_while_stopping(self, system: SdlSystem) -> None:
        class Parting(SdlProcess):
            @on(star, SdlStoppingSignal)
            async def stopping(self, _: SdlSignal) -> None:
                parent = self.get_parent()
                assert parent is not None
                await Polite.create(parent, system=self.system)
                self.terminate()

        block = await Block.create(None, system=system)
        await block.spawn(Parting)
        await block.stop()
        await drain(system)

        assert len(block.events) == 2
        assert block.events[0].startswith("goodbye Polite")
        assert block.events[1] == "stopping"
        assert system.proc_map == {}

    async def test_stopping_twice_asks_once(self, system: SdlSystem) -> None:
        block = await Block.create(None, system=system)
        stubborn = await block.spawn(Stubborn)
        await block.stop()
        await block.stop()
        await drain(system)
        assert stubborn.asked == 1
        assert block.events == []

        stubborn.terminate()
        await drain(system)
        assert block.events == ["stopping"]
        assert system.proc_map == {}

    async def test_time_limit(
        self,
        system: SdlSystem,
        run_until: Any,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        class Impatient(Block):
            stop_timeout = 0.02

        block = await Impatient.create(None, system=system)
        stubborn = await block.spawn(Stubborn)
        await block.spawn(Polite)
        await block.stop()
        await run_until(system, lambda: not system.proc_map)

        assert stubborn.asked == 1
        assert block.events[-1] == "stopping"
        assert len(block.events) == 2
        assert f"did not stop in time: {stubborn}" in caplog.text

    async def test_no_time_limit(self, system: SdlSystem) -> None:
        class Patient(Block):
            stop_timeout = None

        block = await Patient.create(None, system=system)
        await block.spawn(Stubborn)
        await block.stop()
        await drain(system)

        assert system.timer_map == {}
        assert block.pid() in system.proc_map

    async def test_member_whose_stop_fails(self, system: SdlSystem) -> None:
        class Broken(Plain):
            async def stop(self) -> None:
                msg = "broken"
                raise RuntimeError(msg)

        block = await Block.create(None, system=system)
        polite = await block.spawn(Polite)
        await block.spawn(Broken)
        await block.stop()
        await drain(system)

        assert block.events == [f"goodbye {polite}", "stopping"]
        assert system.proc_map == {}

    async def test_block_can_decide_to_go_on(self, system: SdlSystem) -> None:
        class Restarts(SdlBlock):
            @on(star, SdlStoppingSignal)
            async def stopping(self, _: SdlSignal) -> None:
                self.child = await self.spawn(Plain)

        block = await Restarts.create(None, system=system)
        await block.spawn(Plain)
        await block.stop()
        await drain(system)

        assert list(system.proc_map.values()) == [block, block.child]
        assert system.timer_map == {}
