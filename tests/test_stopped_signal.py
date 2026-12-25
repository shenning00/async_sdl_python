"""Tests for SdlStoppedSignal, which tells a parent that a child has stopped."""

from __future__ import annotations

from typing import Any

import pytest

from pysdl import (
    SdlBlock,
    SdlProcess,
    SdlSignal,
    SdlStarSignal,
    SdlStartSignal,
    SdlStoppedSignal,
    SdlStoppingSignal,
    SdlSystem,
    on,
    star,
    start,
)


class Report(SdlSignal):
    pass


class Child(SdlProcess):
    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        pass


class Reporter(SdlProcess):
    """Sends a report just before it stops."""

    @on(star, SdlStoppingSignal)
    async def stopping(self, _: SdlSignal) -> None:
        parent = self.get_parent()
        assert parent is not None
        await self.output(Report.create(), parent)
        self.terminate()


class Watching:
    """Records reports, and which children stopped."""

    events: list[Any]

    @on(star, Report)
    async def report(self, _: SdlSignal) -> None:
        self.events.append("report")

    @on(star, SdlStoppedSignal)
    async def child_stopped(self, signal: SdlSignal) -> None:
        self.events.append(signal.src())


class Parent(Watching, SdlProcess):
    pass


class Block(Watching, SdlBlock):
    pass


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def make(process_type: Any, system: SdlSystem) -> Any:
    process = await process_type.create(None, system=system)
    process.events = []
    return process


async def drain(system: SdlSystem) -> None:
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


async def test_sent_after_the_last_signal_of_the_child(system: SdlSystem) -> None:
    parent = await make(Parent, system)
    child = await parent.spawn(Reporter)
    await child.stop()
    await drain(system)

    assert parent.events == ["report", child.pid()]


async def test_sent_once(system: SdlSystem) -> None:
    parent = await make(Parent, system)
    child = await parent.spawn(Child)
    child.terminate()
    child.terminate()
    await drain(system)

    assert parent.events == [child.pid()]


async def test_not_sent_to_a_parent_without_a_handler(
    system: SdlSystem, caplog: pytest.LogCaptureFixture
) -> None:
    class CatchAll(SdlProcess):
        @on(star, SdlStarSignal)
        async def anything(self, signal: SdlSignal) -> None:
            self.events.append(signal)

    for parent_type in (Child, CatchAll):
        parent = await make(parent_type, system)
        await drain(system)
        parent.events.clear()
        (await parent.spawn(Child)).terminate()
        await drain(system)
        assert parent.events == []
    assert "SdlStoppedSignal" not in caplog.text


async def test_parent_hears_of_a_block_but_not_its_contents(
    system: SdlSystem,
) -> None:
    parent = await make(Parent, system)
    block = await parent.spawn(Block)
    block.events = []
    await (await block.spawn(Child)).spawn(Child)
    block.terminate()
    await drain(system)

    assert parent.events == [block.pid()]
    assert block.events == []


async def test_nothing_is_queued_inside_a_terminated_block(
    system: SdlSystem,
) -> None:
    block = await make(Block, system)
    inside = await block.spawn(Parent)
    await inside.spawn(Child)
    await drain(system)
    block.terminate()

    assert system._get_queue().empty()


async def test_block_hears_of_a_member_that_stops_by_itself(
    system: SdlSystem,
) -> None:
    block = await make(Block, system)
    child = await block.spawn(Child)
    child.terminate()
    await drain(system)

    assert block.events == [child.pid()]


@pytest.mark.parametrize("stops_first", [True, False])
async def test_block_that_replaces_children_can_be_stopped(
    system: SdlSystem, stops_first: bool
) -> None:
    class Supervisor(SdlBlock):
        replaced = 0

        @on(star, SdlStoppedSignal)
        async def child_stopped(self, _: SdlSignal) -> None:
            assert self.replaced < 5
            self.replaced += 1
            await self.spawn(Child)

    block = await Supervisor.create(None, system=system)
    child = await block.spawn(Child)
    await block.spawn(Child)
    if stops_first:
        child.terminate()
    await block.stop()
    await drain(system)

    assert block.replaced == int(stops_first)
    assert system.proc_map == {}
