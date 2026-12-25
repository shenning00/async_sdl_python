"""Integration tests for async_sdl_python.

This module tests full scenarios including:
- Complete ping-pong communication
- Process creation and destruction
- Complex state machines
- Timer-based transitions
- Error conditions
"""

from typing import Any, Optional

import pytest

from pysdl.process import SdlProcess
from pysdl.signal import SdlSignal
from pysdl.state import SdlState, start
from pysdl.system import SdlSystem
from pysdl.system_signals import SdlStartSignal, SdlStoppingSignal
from pysdl.timer import SdlTimer


class TestIntegration:
    """Integration test cases."""

    @pytest.fixture
    def sdl_system(self) -> SdlSystem:
        """Provide a fresh SdlSystem instance for each test."""
        return SdlSystem()

    class SimplePingPongProcess(SdlProcess):
        """Simplified ping-pong process for testing."""

        class PingSignal(SdlSignal):
            """Ping signal."""

        class PongSignal(SdlSignal):
            """Pong signal."""

        class StopSignal(SdlSignal):
            """Stop signal."""

        state_wait_ping = SdlState("wait_ping")
        state_wait_pong = SdlState("wait_pong")
        state_wait_stopping = SdlState("wait_stopping")

        def __init__(
            self,
            parent_pid: Optional[str],
            peer_pid: Optional[str] = None,
            system: Optional[SdlSystem] = None,
        ) -> None:
            super().__init__(parent_pid, config_data=peer_pid, system=system)
            self.peer_pid = peer_pid
            self.ping_count = 0
            self.pong_count = 0
            self.max_pings = 3

        def _init_state_machine(self) -> None:
            """Initialize state machine."""
            self._event(start, SdlStartSignal, self.start_transition)
            self._event(self.state_wait_ping, self.PingSignal, self.handle_ping)
            self._event(self.state_wait_pong, self.PongSignal, self.handle_pong)
            self._event(self.state_wait_pong, self.StopSignal, self.handle_stop)
            self._event(
                self.state_wait_stopping, SdlStoppingSignal, self.handle_stopping
            )

        async def start_transition(self, _: SdlSignal) -> None:
            """Start: if peer, send ping and wait for pong."""
            if self.peer_pid is not None:
                await self.output(self.PingSignal.create(), self.peer_pid)
                await self.next_state(self.state_wait_pong)
            else:
                await self.next_state(self.state_wait_ping)

        async def handle_ping(self, signal: SdlSignal) -> None:
            """Handle ping signal."""
            self.ping_count += 1
            src = signal.src()
            if src is not None:
                if self.ping_count >= self.max_pings:
                    await self.output(self.StopSignal.create(), src)
                    await self.stop()
                    await self.next_state(self.state_wait_stopping)
                else:
                    await self.output(self.PongSignal.create(), src)

        async def handle_pong(self, signal: SdlSignal) -> None:
            """Handle pong signal."""
            self.pong_count += 1
            src = signal.src()
            if src is not None:
                await self.output(self.PingSignal.create(), src)

        async def handle_stop(self, _: SdlSignal) -> None:
            """Handle stop signal."""
            await self.stop()
            await self.next_state(self.state_wait_stopping)

        async def handle_stopping(self, _: SdlSignal) -> None:
            """Handle stopping signal."""
            self.terminate()

    @pytest.mark.asyncio
    async def test_ping_pong_scenario(self, sdl_system, run_until) -> None:
        """Test full ping-pong communication scenario."""
        # Create two processes
        # Note: peer_pid is passed as config_data parameter to create()
        p1 = await self.SimplePingPongProcess.create(
            None, config_data=None, system=sdl_system
        )
        p2 = await self.SimplePingPongProcess.create(
            None, config_data=p1.pid(), system=sdl_system
        )

        # Both processes stop themselves after the third ping
        await run_until(sdl_system, lambda: not sdl_system.proc_map)

        assert (p1.ping_count, p1.pong_count) == (3, 0)
        assert (p2.ping_count, p2.pong_count) == (0, 2)

    @pytest.mark.asyncio
    async def test_process_creation_and_destruction(
        self, sdl_system, run_until
    ) -> None:
        """Test process lifecycle from creation to destruction."""

        class TestProcess(SdlProcess):
            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)
                self._event(
                    self.state_stopping, SdlStoppingSignal, self.handle_stopping
                )

            state_stopping = SdlState("stopping")

            async def handle_start(self, _: SdlSignal) -> None:
                await self.stop()
                await self.next_state(self.state_stopping)

            async def handle_stopping(self, _: SdlSignal) -> None:
                self.terminate()

        # Create process
        process = await TestProcess.create(None, system=sdl_system)
        pid = process.pid()

        assert pid in sdl_system.proc_map
        assert process.current_state() == start

        await run_until(sdl_system, lambda: pid not in sdl_system.proc_map)

        assert process.current_state() == process.state_stopping

    @pytest.mark.asyncio
    async def test_timer_based_state_transition(self, sdl_system, run_until) -> None:
        """Test state machine with timer-based transitions."""

        class TimerProcess(SdlProcess):
            class TimeoutTimer(SdlTimer):
                pass

            state_waiting = SdlState("waiting")
            state_timeout = SdlState("timeout")

            def __init__(
                self,
                parent_pid: Optional[str],
                config_data: Optional[Any] = None,
                system: Optional[SdlSystem] = None,
            ) -> None:
                super().__init__(parent_pid, config_data, system=system)
                self.timed_out = False

            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)
                self._event(self.state_waiting, self.TimeoutTimer, self.handle_timeout)

            async def handle_start(self, _: SdlSignal) -> None:
                self.start_timer(self.TimeoutTimer.create(), delay=0.02)
                await self.next_state(self.state_waiting)

            async def handle_timeout(self, _: SdlSignal) -> None:
                self.timed_out = True
                await self.next_state(self.state_timeout)

        process = await TimerProcess.create(None, system=sdl_system)

        await run_until(
            sdl_system, lambda: process.current_state() == process.state_waiting
        )
        assert process.timed_out is False
        assert process.pid() in sdl_system.timer_map

        await run_until(sdl_system, lambda: process.timed_out)

        assert process.current_state() == process.state_timeout
        assert process.pid() not in sdl_system.timer_map

    @pytest.mark.asyncio
    async def test_parent_child_process_hierarchy(self, sdl_system, run_until) -> None:
        """Test parent-child process relationships."""

        started: list[SdlProcess] = []

        class ChildProcess(SdlProcess):
            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)

            async def handle_start(self, _: SdlSignal) -> None:
                started.append(self)

        class ParentProcess(SdlProcess):
            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)

            async def handle_start(self, _: SdlSignal) -> None:
                # Create child processes
                await ChildProcess.create(self.pid(), system=self._system)
                await ChildProcess.create(self.pid(), system=self._system)

        parent = await ParentProcess.create(None, system=sdl_system)

        await run_until(sdl_system, lambda: len(started) == 2)

        assert len(sdl_system.proc_map) == 3
        assert [child.get_parent() for child in started] == [parent.pid()] * 2

    @pytest.mark.asyncio
    async def test_multiple_timers_per_process(self, sdl_system, run_until) -> None:
        """Test process with multiple concurrent timers."""

        class MultiTimerProcess(SdlProcess):
            class Timer1(SdlTimer):
                pass

            class Timer2(SdlTimer):
                pass

            class Timer3(SdlTimer):
                pass

            def __init__(
                self,
                parent_pid: Optional[str],
                config_data: Optional[Any] = None,
                system: Optional[SdlSystem] = None,
            ) -> None:
                super().__init__(parent_pid, config_data, system=system)
                self.fired: list[int] = []

            def _init_state_machine(self) -> None:
                state_running = SdlState("running")
                self._event(start, SdlStartSignal, self.handle_start)
                self._event(state_running, self.Timer1, self.handle_timer1)
                self._event(state_running, self.Timer2, self.handle_timer2)
                self._event(state_running, self.Timer3, self.handle_timer3)
                self.state_running = state_running

            async def handle_start(self, _: SdlSignal) -> None:
                self.start_timer(self.Timer1.create(), delay=0.03)
                self.start_timer(self.Timer2.create(), delay=0.06)
                self.start_timer(self.Timer3.create(), delay=0.001)
                await self.next_state(self.state_running)

            async def handle_timer1(self, _: SdlSignal) -> None:
                self.fired.append(1)

            async def handle_timer2(self, _: SdlSignal) -> None:
                self.fired.append(2)

            async def handle_timer3(self, _: SdlSignal) -> None:
                self.fired.append(3)

        process = await MultiTimerProcess.create(None, system=sdl_system)

        await run_until(sdl_system, lambda: len(process.fired) == 3)

        # Fired once each, in order of expiry rather than creation
        assert process.fired == [3, 1, 2]
        assert sdl_system.timer_map == {}

    @pytest.mark.asyncio
    async def test_error_condition_nonexistent_destination(
        self, sdl_system, run_until
    ) -> None:
        """Test sending signal to non-existent destination."""

        results: list[bool] = []

        class SenderProcess(SdlProcess):
            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)

            async def handle_start(self, _: SdlSignal) -> None:
                # Try to send to non-existent process
                results.append(
                    await self.output(SdlSignal.create(), "NonExistent(0.0)")
                )

        await SenderProcess.create(None, system=sdl_system)

        await run_until(sdl_system, lambda: results)

        assert results == [False]

    @pytest.mark.asyncio
    async def test_complex_state_machine(self, sdl_system, run_until) -> None:
        """Test complex state machine with multiple states and transitions."""

        class ComplexProcess(SdlProcess):
            class EventA(SdlSignal):
                pass

            class EventB(SdlSignal):
                pass

            class EventC(SdlSignal):
                pass

            state_A = SdlState("state_A")
            state_B = SdlState("state_B")
            state_C = SdlState("state_C")
            state_final = SdlState("final")

            def __init__(
                self,
                parent_pid: Optional[str],
                config_data: Optional[Any] = None,
                system: Optional[SdlSystem] = None,
            ) -> None:
                super().__init__(parent_pid, config_data, system=system)
                self.path = []

            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)
                self._event(self.state_A, self.EventA, self.handle_a)
                self._event(self.state_B, self.EventB, self.handle_b)
                self._event(self.state_C, self.EventC, self.handle_c)

            async def handle_start(self, _: SdlSignal) -> None:
                self.path.append("start")
                await self.next_state(self.state_A)

            async def handle_a(self, _: SdlSignal) -> None:
                self.path.append("A")
                await self.next_state(self.state_B)

            async def handle_b(self, _: SdlSignal) -> None:
                self.path.append("B")
                await self.next_state(self.state_C)

            async def handle_c(self, _: SdlSignal) -> None:
                self.path.append("C")
                await self.next_state(self.state_final)

        process = await ComplexProcess.create(None, system=sdl_system)

        # EventC is not handled in state_A, so it must be ignored the first time
        for event in ("EventC", "EventA", "EventB", "EventC"):
            await process.output(getattr(process, event).create(), process.pid())
        await run_until(
            sdl_system, lambda: process.current_state() == process.state_final
        )

        assert process.path == ["start", "A", "B", "C"]

    @pytest.mark.asyncio
    async def test_signal_between_multiple_processes(
        self, sdl_system, run_until
    ) -> None:
        """Test signal routing between multiple processes."""

        class EchoProcess(SdlProcess):
            class EchoRequest(SdlSignal):
                pass

            class EchoReply(SdlSignal):
                pass

            state_ready = SdlState("ready")

            def __init__(
                self,
                parent_pid: Optional[str],
                config_data: Optional[Any] = None,
                system: Optional[SdlSystem] = None,
            ) -> None:
                super().__init__(parent_pid, config_data, system=system)
                self.echo_count = 0

            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)
                self._event(
                    self.state_ready, self.EchoRequest, self.handle_echo_request
                )

            async def handle_start(self, _: SdlSignal) -> None:
                await self.next_state(self.state_ready)

            async def handle_echo_request(self, signal: SdlSignal) -> None:
                self.echo_count += 1
                src = signal.src()
                if src is not None:
                    await self.output(self.EchoReply.create(self.echo_count), src)

        class ClientProcess(SdlProcess):
            def __init__(
                self,
                parent_pid: Optional[str],
                config_data: Optional[Any] = None,
                system: Optional[SdlSystem] = None,
            ) -> None:
                super().__init__(parent_pid, config_data, system=system)
                self.replies: list[int] = []

            def _init_state_machine(self) -> None:
                self._event(start, SdlStartSignal, self.handle_start)
                self._event(start, EchoProcess.EchoReply, self.handle_reply)

            async def handle_start(self, _: SdlSignal) -> None:
                for _i in range(2):
                    await self.output(
                        EchoProcess.EchoRequest.create(), self._config_data
                    )

            async def handle_reply(self, signal: SdlSignal) -> None:
                self.replies.append(signal.data)

        server = await EchoProcess.create(None, system=sdl_system)
        clients = [
            await ClientProcess.create(None, server.pid(), system=sdl_system)
            for _ in range(3)
        ]

        await run_until(sdl_system, lambda: all(len(c.replies) == 2 for c in clients))

        # Each client got its own two replies, and no reply went astray
        assert server.echo_count == 6
        assert sorted(n for c in clients for n in c.replies) == [1, 2, 3, 4, 5, 6]
