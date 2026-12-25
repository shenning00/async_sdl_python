"""Tests for background work: start_work(), stop_work(), and SdlWorkFailedSignal."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from pysdl import (
    SdlBlock,
    SdlError,
    SdlProcess,
    SdlSignal,
    SdlStarSignal,
    SdlState,
    SdlSystem,
    SdlWorkFailedSignal,
    ValidationError,
    on,
    star,
    start,
)


class Done(SdlSignal):
    pass


class Ping(SdlSignal):
    pass


class Worker(SdlProcess):
    """Records results and pings."""

    def __init__(
        self, parent_pid: str | None, config_data: Any = None, *, system: SdlSystem
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        self.received: list[Any] = []

    @on(star, Done)
    async def done(self, signal: SdlSignal) -> None:
        self.received.append(signal.data)

    @on(star, Ping)
    async def ping(self, _: SdlSignal) -> None:
        self.received.append("ping")


class Careful(Worker):
    """Handles failures too."""

    @on(star, SdlWorkFailedSignal)
    async def failed(self, signal: SdlSignal) -> None:
        self.received.append(signal)


@pytest.fixture
def system() -> SdlSystem:
    return SdlSystem()


async def drain(system: SdlSystem) -> None:
    await asyncio.sleep(0.01)
    while not system._get_queue().empty():
        await system._process_signal(await system._get_next_signal())


async def give(value: Any) -> Any:
    return value


async def fail() -> None:
    msg = "no luck"
    raise RuntimeError(msg)


class TestResult:
    async def test_others_run_meanwhile(
        self, system: SdlSystem, run_until: Any
    ) -> None:
        """The work can only finish after a signal has been handled."""
        worker = await Worker.create(None, system=system)
        release = threading.Event()

        class Releaser(SdlProcess):
            @on(start, Ping)
            async def ping(self, _: SdlSignal) -> None:
                worker.received.append("other")
                release.set()

        def block() -> str:
            return "in time" if release.wait(1) else "too late"

        other = await Releaser.create(None, system=system)
        worker.start_work(asyncio.to_thread(block), Done)
        await worker.output(Ping.create(), other)
        await run_until(system, lambda: len(worker.received) == 2)

        assert worker.received == ["other", "in time"]

    async def test_result_wakes_an_idle_system(
        self, system: SdlSystem, run_until: Any
    ) -> None:
        worker = await Worker.create(None, system=system)

        async def later() -> float:
            await asyncio.sleep(0.05)
            return asyncio.get_running_loop().time()

        worker.start_work(later(), Done)
        await run_until(system, lambda: worker.received)
        # An idle system would otherwise sleep for a second
        assert asyncio.get_running_loop().time() - worker.received[0] < 0.5

    async def test_comes_from_the_process_itself(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        work = worker.start_work(give(1), Done)
        await drain(system)

        assert worker.received == [1]
        assert work._signal is not None
        assert work._signal.src() == work._signal.dst() == worker.pid()
        assert worker._works == set()

    @pytest.mark.parametrize("reply", [None, "Done", int, Done.create()])
    async def test_invalid_reply(self, system: SdlSystem, reply: Any) -> None:
        worker = await Worker.create(None, system=system)
        with pytest.raises(ValidationError, match="reply"):
            worker.start_work(give(1), reply)

    async def test_invalid_work(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        with pytest.raises(ValidationError, match="awaitable"):
            worker.start_work(give, Done)  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="SdlWork"):
            worker.stop_work(None)  # type: ignore[arg-type]


class TestFailure:
    async def test_handled(self, system: SdlSystem) -> None:
        errors: list[Exception] = []
        system.on_error = lambda process, signal, error: errors.append(error)
        worker = await Careful.create(None, system=system)
        worker.start_work(fail(), Done)
        await drain(system)

        (signal,) = worker.received
        assert str(signal.error) == "no luck"
        assert signal.reply is Done
        assert "Done" in str(signal)
        assert errors == []

    async def test_reported_if_not_handled(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        class CatchAll(Worker):
            @on(star, SdlStarSignal)
            async def anything(self, signal: SdlSignal) -> None:
                pass

        class ElsewhereOnly(Worker):
            elsewhere = SdlState()

            @on(elsewhere, SdlWorkFailedSignal)
            async def failed(self, _: SdlSignal) -> None:
                pass

        errors: list[Any] = []
        system.on_error = lambda process, signal, error: errors.append((process, error))
        for worker_type in (Worker, CatchAll, ElsewhereOnly):
            worker = await worker_type.create(None, system=system)
            worker.start_work(fail(), Done)
            await drain(system)
            process, error = errors.pop()
            assert process is worker
            assert str(error) == "no luck"
        assert "no luck" in caplog.text

    async def test_reply_that_cannot_be_created(self, system: SdlSystem) -> None:
        class Picky(SdlSignal):
            @classmethod
            def create(cls, data: Any = None) -> Any:  # noqa: ARG003
                msg = "bad data"
                raise ValueError(msg)

        worker = await Careful.create(None, system=system)
        worker.start_work(give(1), Picky)
        await drain(system)

        assert str(worker.received[0].error) == "bad data"

    async def test_work_that_cancels_itself(self, system: SdlSystem) -> None:
        async def cancelled() -> None:
            raise asyncio.CancelledError

        worker = await Careful.create(None, system=system)
        worker.start_work(cancelled(), Done)
        await drain(system)

        assert isinstance(worker.received[0].error, SdlError)


class TestStop:
    @pytest.mark.parametrize("wait", [False, True])
    async def test_running_work_is_cancelled(
        self, system: SdlSystem, wait: bool
    ) -> None:
        worker = await Careful.create(None, system=system)
        work = worker.start_work(asyncio.sleep(60), Done)
        if wait:
            await asyncio.sleep(0)
        worker.stop_work(work)
        await drain(system)

        assert work._future is not None
        assert work._future.cancelled()
        assert worker.received == []
        assert worker._works == set()

    async def test_queued_result_is_dropped(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        old = worker.start_work(give("old"), Done)
        await asyncio.sleep(0.01)
        assert not system._get_queue().empty()
        worker.stop_work(old)
        worker.start_work(give("new"), Done)
        await drain(system)

        assert worker.received == ["new"]

    async def test_saved_result_is_dropped(self, system: SdlSystem) -> None:
        class Saver(SdlProcess):
            ready = SdlState()
            received = False

            @on(start, Done)
            async def keep(self, signal: SdlSignal) -> None:
                await self.save_signal(signal)

            @on(ready, Done)
            async def done(self, _: SdlSignal) -> None:
                self.received = True

        saver = await Saver.create(None, system=system)
        work = saver.start_work(give(1), Done)
        await drain(system)
        saver.stop_work(work)
        await saver.next_state(saver.ready)
        await drain(system)

        assert not saver.received

    async def test_after_the_result_was_handled(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        work = worker.start_work(give(1), Done)
        await drain(system)
        worker.stop_work(work)

        assert worker.received == [1]

    async def test_error_while_stopping_is_logged(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        async def clumsy() -> None:
            try:
                await asyncio.sleep(60)
            finally:
                await fail()

        worker = await Careful.create(None, system=system)
        work = worker.start_work(clumsy(), Done)
        await asyncio.sleep(0)
        worker.stop_work(work)
        await drain(system)

        assert worker.received == []
        assert "no luck" in caplog.text


class TestTermination:
    async def test_block_cancels_the_work_inside(self, system: SdlSystem) -> None:
        class Block(SdlBlock, Worker):
            pass

        block = await Block.create(None, system=system)
        inside = await block.spawn(Worker)
        works = [p.start_work(asyncio.sleep(60), Done) for p in (block, inside)]
        block.terminate()
        await drain(system)

        assert all(work._future and work._future.cancelled() for work in works)
        assert block._works == inside._works == set()

    async def test_thread_that_finishes_afterwards(self, system: SdlSystem) -> None:
        worker = await Worker.create(None, system=system)
        release = threading.Event()
        worker.start_work(asyncio.to_thread(release.wait, 1), Done)
        await asyncio.sleep(0.01)
        worker.terminate()
        release.set()
        await drain(system)

        assert worker.received == []

    @pytest.mark.filterwarnings("error")
    async def test_not_started_afterwards(
        self, system: SdlSystem, caplog: pytest.LogCaptureFixture
    ) -> None:
        worker = await Worker.create(None, system=system)
        worker.terminate()
        future = asyncio.get_running_loop().create_future()
        worker.stop_work(worker.start_work(give(1), Done))
        worker.start_work(future, Done)
        await drain(system)

        assert future.cancelled()
        assert worker.received == []
        assert "Work not started" in caplog.text
