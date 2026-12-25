"""
process.py
"""

from __future__ import annotations

import copy
import inspect
from collections.abc import Callable, Coroutine
from time import time
from typing import Any, TypeVar

from pysdl.exceptions import (
    TimerError,
    ValidationError,
)
from pysdl.id_generator import SdlIdGenerator
from pysdl.logger import SdlLogger
from pysdl.signal import SdlSignal
from pysdl.state import SdlState, start
from pysdl.state_machine import TRANSITIONS_ATTR, SdlStateMachine
from pysdl.system import SdlSystem
from pysdl.system_signals import (
    SdlStartSignal,
    SdlStoppingSignal,
)
from pysdl.timer import SdlTimer

T = TypeVar("T", bound="SdlProcess")


class SdlProcess:
    """Base SDL process class.

    Provides the foundation for all SDL processes including state machine
    management, signal handling, timer support, and lifecycle management.

    Processes define their behavior by decorating methods with @on(state, signal),
    by implementing _init_state_machine(), or both.
    Use the create() class method to properly instantiate and register processes.

    Class Attributes:
        _id: Unique ID for this process class (shared across instances).
        _instance_count: Counter for instances of this process class.
    """

    # Class variables (shared across all instances of this process type)
    _id: int | None = None
    _instance_count: int = 0

    @classmethod
    async def create(
        cls: type[T],
        parent_pid: str | None,
        config_data: Any | None = None,
        system: SdlSystem | None = None,
    ) -> T:
        """Create and register a process with a system.

        Args:
            parent_pid: Parent process ID (or None for root)
            config_data: Optional configuration data
            system: SdlSystem instance to register with (required)

        Returns:
            The created and registered process instance

        Raises:
            ValidationError: If system is None
        """
        if system is None:
            raise ValidationError(
                "system", "Process creation requires a system instance"
            )

        process = cls(parent_pid, config_data, system=system)
        await process._register()
        return process

    def __init__(
        self,
        parent_pid: str | None,
        config_data: Any | None = None,
        system: SdlSystem | None = None,
    ) -> None:
        """Initialize a process.

        Args:
            parent_pid: Parent process ID (or None for root)
            config_data: Optional configuration data
            system: SdlSystem instance to register with (required)

        Raises:
            ValidationError: If system is None

        Note:
            Instance variables initialized here:
            - _system: System instance this process belongs to
            - _parent: Parent process ID
            - _instance: Instance number for this process class
            - _pid: Process ID string
            - _FSM: State machine for this process
            - _state: Current state
            - _save_signals: Saved signals for state transitions
            - _config_data: Configuration data
        """
        if system is None:
            raise ValidationError("system", "SdlProcess requires a system instance")

        # Initialize instance variables
        self._system: SdlSystem = system
        self._parent: str | None = parent_pid
        self.__class__._id = self.__class__.id()

        if isinstance(self, SdlSingletonProcess):
            pass
        else:
            self.__class__.incr_instance()

        self._instance: int = self._instance_count
        self._pid: str = f"{self.name()}({self.id()}.{self.instance()})"
        self._FSM: SdlStateMachine = SdlStateMachine()
        self._state: SdlState = start
        self._save_signals: list[SdlSignal] = []
        self._config_data: Any | None = config_data

    def __str__(self) -> str:
        return self._pid

    def __repr__(self) -> str:
        return self._pid

    @classmethod
    def name(cls) -> str:
        """get class name"""
        return cls.__name__

    @classmethod
    def build_pid(cls, instance: int) -> str:
        return f"{cls.__name__}({cls.id()}.{instance})"

    def set_parent(self, parent: str) -> None:
        self._parent = parent

    def get_parent(self) -> str | None:
        return self._parent

    @classmethod
    def id(cls) -> int:
        # Look only at this class: an inherited ID belongs to the parent.
        class_id: int | None = cls.__dict__.get("_id")
        if class_id is None:
            class_id = SdlIdGenerator.next()
            cls._id = class_id
        return class_id

    @classmethod
    def incr_instance(cls) -> int | None:
        cls._instance_count += 1
        return cls._id

    def instance(self) -> int:
        return self._instance

    def pid(self) -> str:
        """get pid"""
        return self._pid

    def current_state(self) -> SdlState:
        """get state"""
        return self._state

    async def next_state(self, state: SdlState) -> None:
        """Transition to a new state.

        Args:
            state: The new state to transition to

        Raises:
            ValidationError: If state is None or invalid
        """
        if state is None:
            raise ValidationError("state", "Cannot transition to None state")

        if not isinstance(state, SdlState):
            raise ValidationError("state", f"Invalid state type: {type(state)}")

        if state != self._state:
            SdlLogger.state(self, self._state, state)
            self._state = state
            saved, self._save_signals = self._save_signals, []
            for signal in saved:
                try:
                    # Bypass self.output() to keep the original sender
                    await self._system.output(signal)
                except Exception as e:
                    SdlLogger.warning(
                        f"Failed to send saved signal {signal} in {self.pid()}: {e}"
                    )

    async def output(self, signal: SdlSignal, dst: str | SdlProcess) -> bool:
        """Send a signal to a destination process.

        A shallow copy of the signal is sent, so the same signal object can be
        sent to several destinations. The payload itself is not copied.

        Args:
            signal: The signal to send
            dst: Destination process, or its process ID

        Returns:
            True if signal was delivered successfully

        Raises:
            ValidationError: If signal or dst is invalid
        """
        if not isinstance(signal, SdlSignal):
            raise ValidationError("signal", "signal must be an instance of SdlSignal")

        if isinstance(dst, SdlProcess):
            dst = dst.pid()

        if not dst or not isinstance(dst, str):
            raise ValidationError("dst", f"Invalid destination PID: {dst}")

        outgoing = copy.copy(signal)
        outgoing.set_dst(dst)
        outgoing.set_src(self.pid())
        return await self._system.output(outgoing)

    def start_timer(self, timer: SdlTimer, msec: int) -> None:
        """Start a timer with relative time.

        Args:
            timer: The timer to start
            msec: Milliseconds from now when timer should expire

        Raises:
            ValidationError: If timer is invalid
            TimerError: If msec is negative
        """
        if not isinstance(timer, SdlTimer):
            raise ValidationError("timer", "timer must be an instance of SdlTimer")

        if msec < 0:
            raise TimerError(str(timer), f"Timer duration cannot be negative: {msec}ms")

        timer.set_dst(self.pid())
        timer.set_src(self.pid())
        abs_msec = int(round(time() * 1000)) + msec
        timer.start(abs_msec)
        self._system.start_timer(timer)

    def start_timer_abs(self, timer: SdlTimer, sec: int) -> None:
        """Start a timer with absolute time.

        Args:
            timer: The timer to start
            sec: Absolute time in seconds since the epoch when timer should expire

        Raises:
            ValidationError: If timer is invalid
            TimerError: If sec is invalid
        """
        if not isinstance(timer, SdlTimer):
            raise ValidationError("timer", "timer must be an instance of SdlTimer")

        if sec <= 0:
            raise TimerError(str(timer), f"Timer absolute time must be positive: {sec}")

        timer.set_dst(self.pid())
        timer.set_src(self.pid())
        timer.start(int(round(sec * 1000)))
        self._system.start_timer(timer)

    def stop_timer(self, timer: SdlTimer) -> None:
        """Stop a timer.

        Args:
            timer: The timer to stop

        Raises:
            ValidationError: If timer is invalid
        """
        if not isinstance(timer, SdlTimer):
            raise ValidationError("timer", "timer must be an instance of SdlTimer")

        timer.set_dst(self.pid())
        timer.set_src(self.pid())

        try:
            if not self._system.stop_timer(timer):
                SdlLogger.warning(f"Timer {timer} was not active")
        except Exception as e:
            SdlLogger.warning(f"Error stopping timer {timer}: {e}")

    async def stop(self) -> None:
        """Ask the process to stop by sending it SdlStoppingSignal.

        If the process has no handler for SdlStoppingSignal in any state, it is
        stopped when the signal is processed. Otherwise the handler is
        responsible for calling stop_process().
        """
        await self.output(SdlStoppingSignal.create(), self.pid())

    def stop_process(self) -> None:
        SdlLogger.event("Stopped", self, self.pid(), self.pid())
        self._system.unregister(self)

    # methods for derived classes to invoke
    async def _register(self) -> None:
        self._register_decorated_handlers()
        self._init_state_machine()
        self._system.register(self)
        SdlLogger.create(self, self._parent)
        SdlLogger.state(self, "none", self._state)  # type: ignore
        await self.output(SdlStartSignal.create(), self.pid())

    def _event(
        self,
        _state: SdlState,
        _signal: type[SdlSignal],
        _handler: Callable[..., Coroutine[Any, Any, None]],
    ) -> SdlProcess:
        """Add a (state, signal, handler) transition to the state machine.

        Raises:
            ValidationError: If the handler is not an async function
        """
        # Wrappers and lambdas may still return a coroutine, so allow those
        target = inspect.unwrap(_handler) if callable(_handler) else _handler
        if (
            (inspect.isfunction(target) or inspect.ismethod(target))
            and target.__name__ != "<lambda>"
            and not inspect.iscoroutinefunction(target)
        ):
            raise ValidationError(
                "handler",
                f"Handler {target.__qualname__} must be defined with 'async def'",
            )

        self._FSM.state(_state).event(_signal).handler(_handler)
        return self

    def _done(self) -> None:
        """state machine definition is done"""
        self._FSM.done()

    @classmethod
    def _decorated_transitions(
        cls,
    ) -> list[tuple[SdlState, type[SdlSignal], str]]:
        """Collect @on transitions, parent classes first so subclasses win."""
        return [
            (state, signal, name)
            for klass in reversed(cls.__mro__)
            for name, attr in vars(klass).items()
            for state, signal in getattr(attr, TRANSITIONS_ATTR, ())
        ]

    def _register_decorated_handlers(self) -> None:
        for state, signal, name in self._decorated_transitions():
            self._event(state, signal, getattr(self, name))

    def _init_state_machine(self) -> None:
        """Define transitions with _event().

        Not needed if all handlers are declared with @on. Transitions added here
        replace @on transitions for the same state and signal.
        """
        if not self._decorated_transitions():
            raise NotImplementedError(
                "Use @on or define _init_state_machine() in your SdlProcess"
            )

    def lookup_transition(
        self, signal: SdlSignal | None
    ) -> Callable[..., Coroutine[Any, Any, None]] | None:
        """Lookup state transition handler for a signal.

        Uses 4-level priority matching:
        1. Exact match (state, signal)
        2. Star state (any state, specific signal)
        3. Star signal (specific state, any signal)
        4. Double star (any state, any signal)

        Args:
            signal: The signal to find a handler for

        Returns:
            Handler function or None if not found

        Raises:
            ValidationError: If signal is None
        """
        if signal is None:
            raise ValidationError("signal", "Cannot lookup transition for None signal")

        found = self._FSM.find(self.current_state(), signal.id())
        if (
            found is None
            and isinstance(signal, SdlStoppingSignal)
            and not self._FSM.handles(SdlStoppingSignal)
        ):
            return self._default_stop

        if found is None:
            SdlLogger.warning(
                f"No handler for signal {signal.id()} ({signal.name()}) "
                f"in state {self.current_state()} for process {self.pid()}"
            )

        return found

    async def _default_stop(self, _: SdlSignal) -> None:
        self.stop_process()

    # methods for sdl system to invoke
    async def input(self, signal: SdlSignal) -> None:
        """Post a signal to the system queue.

        Args:
            signal: The signal to enqueue

        Raises:
            ValidationError: If signal is invalid
        """
        if not isinstance(signal, SdlSignal):
            raise ValidationError("signal", "signal must be an instance of SdlSignal")

        await self._system.enqueue(signal)

    async def save_signal(self, signal: SdlSignal) -> None:
        self._save_signals.append(signal)


S = TypeVar("S", bound="SdlSingletonProcess")


class SdlSingletonProcess(SdlProcess):
    """Singleton process base class.

    Ensures only one instance of this process type exists in each system.
    Subsequent calls to create() return the same instance until it is stopped.
    """

    @classmethod
    async def create(
        cls: type[S],
        parent_pid: str | None,
        config_data: Any | None = None,
        system: SdlSystem | None = None,
    ) -> S:
        """Create and register a singleton process with a system.

        Args:
            parent_pid: Parent process ID (or None for root)
            config_data: Optional configuration data
            system: SdlSystem instance to register with (required)

        Returns:
            The system's instance of this class, created if none is registered

        Raises:
            ValidationError: If system is None
        """
        if system is None:
            raise ValidationError(
                "system", "Singleton process creation requires a system instance"
            )

        existing = system.lookup_proc_map(cls.single_pid())
        if isinstance(existing, cls):
            return existing

        process = cls(parent_pid, config_data, system=system)
        await process._register()
        return process

    @classmethod
    def single_pid(cls) -> str:
        return f"{cls.__name__}({cls.id()}.0)"
