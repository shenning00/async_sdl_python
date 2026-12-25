"""
process.py
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Coroutine
from datetime import datetime, timedelta
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, TypeVar

from pysdl.exceptions import (
    TimerError,
    ValidationError,
)
from pysdl.id_generator import SdlIdGenerator
from pysdl.logger import SdlLogger
from pysdl.signal import SdlSignal
from pysdl.state import SdlState, start
from pysdl.state_machine import TRANSITIONS_ATTR, SdlStateMachine, SdlTransition
from pysdl.system import SdlSystem
from pysdl.system_signals import (
    SdlStartSignal,
    SdlStoppedSignal,
    SdlStoppingSignal,
    SdlWorkFailedSignal,
)
from pysdl.timer import SdlTimer
from pysdl.work import SdlWork, discard

if TYPE_CHECKING:
    from pysdl.block import SdlBlock

T = TypeVar("T", bound="SdlProcess")
TimerT = TypeVar("TimerT", bound=SdlTimer)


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

    # The class's @on transitions, once they have been collected
    _transitions: tuple[SdlTransition, ...] | None = None

    # True once the process is unregistered from its system
    _terminated: bool = False

    # The innermost block that the process was created in
    _block: SdlBlock | None = None

    # How many of the saved signals are waiting for a condition to hold
    _waiting_count: int = 0

    @classmethod
    async def create(
        cls: type[T],
        parent_pid: str | None,
        config_data: Any | None = None,
        *,
        system: SdlSystem,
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
        *,
        system: SdlSystem,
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
            - _save_signals: Saved signals, and those waiting for a condition
            - _config_data: Configuration data
            - _works: Background work that has not finished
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
            self.__class__._incr_instance()

        self._instance: int = self._instance_count
        self._pid: str = f"{self.name()}({self.id()}.{self.instance()})"
        self._FSM: SdlStateMachine = SdlStateMachine()
        self._state: SdlState = start
        self._save_signals: list[SdlSignal] = []
        self._config_data: Any | None = config_data
        self._works: set[SdlWork] = set()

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

    @property
    def system(self) -> SdlSystem:
        """The system this process belongs to."""
        return self._system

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
    def _incr_instance(cls) -> int | None:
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

        Saved signals, and those waiting for a condition, are handled next in the
        order they arrived, before any signal that is still queued.

        Args:
            state: The new state to transition to

        Raises:
            ValidationError: If state is None, invalid, or has no name
        """
        if state is None:
            raise ValidationError("state", "Cannot transition to None state")

        if not isinstance(state, SdlState):
            raise ValidationError("state", f"Invalid state type: {type(state)}")

        state.name()  # Raises if the state has no name

        if state != self._state:
            SdlLogger.state(self, self._state, state)
            self._state = state
            saved, self._save_signals = self._save_signals, []
            for signal in saved:
                signal._waiting = False
            self._waiting_count = 0
            self._system._requeue(self, saved)

    async def spawn(self, process_type: type[T], config_data: Any | None = None) -> T:
        """Create a child of this process in the same system.

        Args:
            process_type: The process class to create
            config_data: Optional configuration data

        Returns:
            The created process. For a singleton that is already running, the
            running instance, whose parent does not change

        Raises:
            ValidationError: If process_type is not a process class, or if this
                process has stopped and is a block or was created in one
        """
        if not (
            isinstance(process_type, type) and issubclass(process_type, SdlProcess)
        ):
            raise ValidationError(
                "process_type", "process_type must be a subclass of SdlProcess"
            )
        if self._terminated and self._enclosing_block() is not None:
            # The block could not own the new process, so nothing would stop it
            raise ValidationError(
                "process", f"{self.pid()} has stopped, so it cannot create processes"
            )
        return await process_type.create(self.pid(), config_data, system=self._system)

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

        outgoing = signal._copy()
        outgoing.set_dst(dst)
        outgoing.set_src(self.pid())
        return await self._system.output(outgoing)

    def start_timer(
        self,
        timer: TimerT | type[TimerT],
        *,
        delay: float | timedelta | None = None,
        at: datetime | None = None,
    ) -> TimerT:
        """Start a timer, restarting it if it is already running.

        Exactly one of delay and at must be given. Does nothing except log a
        warning if the process has been terminated.

        Args:
            timer: The timer to start, or a timer class to create one from
            delay: Time from now, in seconds or as a timedelta. Changes to the
                system clock do not affect it
            at: Time at which the timer should expire. A datetime without a
                timezone is in local time. The timer expires at once if it is past

        Returns:
            The started timer, which can be passed to stop_timer()

        Raises:
            ValidationError: If timer is invalid
            TimerError: If delay is negative, or not exactly one time is given
        """
        if isinstance(timer, type) and issubclass(timer, SdlTimer):
            timer = timer.create()
        self._check_timer(timer)
        if (delay is None) == (at is None):
            raise TimerError(str(timer), "Give exactly one of delay and at")

        if at is not None:
            self._start_timer_at(timer, at.timestamp() * 1000, wall_clock=True)
            return timer

        if isinstance(delay, timedelta):
            delay = delay.total_seconds()
        delay_msec = (delay or 0) * 1000
        if delay_msec < 0:
            raise TimerError(
                str(timer), f"Timer duration cannot be negative: {delay_msec}ms"
            )
        self._start_timer_at(timer, monotonic() * 1000 + delay_msec)
        return timer

    @staticmethod
    def _check_timer(timer: SdlTimer) -> None:
        if not isinstance(timer, SdlTimer):
            raise ValidationError("timer", "timer must be an instance of SdlTimer")

    def _start_timer_at(
        self, timer: SdlTimer, msec: float, *, wall_clock: bool = False
    ) -> None:
        timer.set_dst(self.pid())
        timer.set_src(self.pid())
        timer._start(round(msec), wall_clock=wall_clock)
        if self._terminated:
            SdlLogger.warning(f"Timer {timer} not started: process has terminated")
            return
        self._system.start_timer(timer)

    def stop_timer(self, timer: SdlTimer) -> None:
        """Stop a timer.

        Also cancels its expiry if that is queued, or saved with save_signal().

        Args:
            timer: The timer to stop

        Raises:
            ValidationError: If timer is invalid
        """
        self._check_timer(timer)

        timer.set_dst(self.pid())
        timer.set_src(self.pid())

        try:
            if not self._system.stop_timer(timer):
                SdlLogger.warning(f"Timer {timer} was not active")
        except Exception as e:
            SdlLogger.warning(f"Error stopping timer {timer}: {e}")

    def start_work(self, work: Awaitable[Any], reply: type[SdlSignal]) -> SdlWork:
        """Run something slow in the background, and get the result as a signal.

        A handler that awaits something slow keeps every process waiting. This
        returns at once instead, and all processes go on handling signals. When the
        work is done, this process gets a reply signal with the result as its data.
        If the work raises, it gets SdlWorkFailedSignal.

        The work is cancelled when the process stops. If the process has been
        terminated already, this does nothing except log a warning.

        Args:
            work: What to run, usually a coroutine. For a function that blocks or
                computes for long, use asyncio.to_thread(function, *args). The
                thread cannot be interrupted, but its result is dropped if the work
                is stopped
            reply: Signal class to send the result with

        Returns:
            The started work, which can be passed to stop_work()

        Raises:
            ValidationError: If work cannot be awaited or reply is not a signal class

        Example:
            >>> self.start_work(asyncio.to_thread(path.read_text), Loaded)
        """
        if not inspect.isawaitable(work):
            raise ValidationError("work", "work must be awaitable, such as a coroutine")
        is_signal = isinstance(reply, type) and issubclass(reply, SdlSignal)
        if not is_signal:
            discard(work)
            raise ValidationError("reply", "reply must be a subclass of SdlSignal")

        started = SdlWork(self, reply)
        if self._terminated:
            discard(work)
            SdlLogger.warning(f"Work not started: {self} has terminated")
            return started
        self._works.add(started)
        started._start(work)
        return started

    def stop_work(self, work: SdlWork) -> None:
        """Cancel background work. Its signal will not arrive.

        That holds even if the work has finished and its signal is queued, or saved
        with save_signal(). Does nothing if the signal has been handled.

        Args:
            work: The work to stop, as returned by start_work()

        Raises:
            ValidationError: If work is invalid
        """
        if not isinstance(work, SdlWork):
            raise ValidationError("work", "work must be an instance of SdlWork")
        work._stop()

    async def stop(self) -> None:
        """Ask the process to stop by sending it SdlStoppingSignal.

        If the process has no handler for SdlStoppingSignal in any state, it is
        stopped when the signal is processed, even if it has a catch-all
        SdlStarSignal handler. Otherwise the handler is responsible for calling
        terminate().

        Does nothing if another process has taken this one's place, as when a
        singleton was terminated and created again.
        """
        if self._system.proc_map.get(self.pid(), self) is not self:
            SdlLogger.warning(f"Process {self.pid()} has already been replaced")
            return
        await self.output(SdlStoppingSignal.create(), self.pid())

    def terminate(self) -> None:
        """Stop the process immediately and unregister it from its system.

        Use stop() instead to let the process clean up first.
        """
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
        *,
        when: Callable[[Any], object] | None = None,
    ) -> SdlProcess:
        """Add a (state, signal, handler) transition to the state machine.

        The condition, if any, works as in @on, but is only called with the signal.

        Raises:
            ValidationError: If the handler is not an async function, or the
                condition is not valid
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

        self._FSM.state(_state).event(_signal).handler(_handler, when=when)
        return self

    def _done(self) -> None:
        """state machine definition is done"""
        self._FSM.done()

    @classmethod
    def _decorated_transitions(cls) -> tuple[SdlTransition, ...]:
        """Collect @on transitions, in the order to try them for a state and signal.

        Those of a subclass come before those it inherits, and within a class those
        with a condition come first. Anything after one without a condition could
        never be used, so it is left out. A method that a subclass declares again for
        the same state and signal loses the condition it had.

        They are collected once per class, when its first process is created.
        """
        # Look only at this class: inherited transitions belong to the parent.
        collected: tuple[SdlTransition, ...] | None
        collected = cls.__dict__.get("_transitions")
        if collected is None:
            found: dict[tuple[SdlState, int], list[SdlTransition]] = {}
            for klass in cls.__mro__:
                own: dict[tuple[SdlState, int], list[SdlTransition]] = {}
                for name, attr in vars(klass).items():
                    for state, signal, when, to in getattr(attr, TRANSITIONS_ATTR, ()):
                        transition = SdlTransition(state, signal, when, to, name)
                        own.setdefault((state, signal.id()), []).append(transition)
                for key, transitions in own.items():
                    cls._add_inherited(found.setdefault(key, []), transitions)
            collected = tuple(t for chosen in found.values() for t in chosen)
            cls._transitions = collected
        return collected

    @staticmethod
    def _add_inherited(
        chosen: list[SdlTransition], inherited: list[SdlTransition]
    ) -> None:
        """Add a class's transitions for a state and signal to those of subclasses."""
        if chosen and chosen[-1].when is None:
            return
        names = {t.name for t in chosen}
        inherited = [t for t in inherited if t.name not in names]
        chosen += [t for t in inherited if t.when is not None]
        chosen += [t for t in inherited if t.when is None][-1:]

    def _register_decorated_handlers(self) -> None:
        for state, signal, when, _, name in self._decorated_transitions():
            self._event(
                state,
                signal,
                getattr(self, name),
                when=None if when is None else partial(when, self),
            )

    def _init_state_machine(self) -> None:
        """Define transitions with _event().

        Not needed if all handlers are declared with @on. Transitions added here
        replace @on transitions for the same state and signal, except those that have
        a condition.
        """
        if not self._decorated_transitions():
            raise NotImplementedError(
                "Use @on or define _init_state_machine() in your SdlProcess"
            )

    def _lookup_transition(
        self, signal: SdlSignal | None
    ) -> Callable[..., Coroutine[Any, Any, None]] | None:
        """Lookup state transition handler for a signal.

        Uses 4-level priority matching:
        1. Exact match (state, signal)
        2. Star state (any state, specific signal)
        3. Star signal (specific state, any signal)
        4. Double star (any state, any signal)

        SdlStoppingSignal must be handled by name. If no state does, the process is
        stopped rather than leaving the signal to a star signal handler. In the same
        way, an SdlWorkFailedSignal that is not handled is reported as an error.

        Args:
            signal: The signal to find a handler for

        Returns:
            Handler function or None if not found

        Raises:
            ValidationError: If signal is None
        """
        if signal is None:
            raise ValidationError("signal", "Cannot lookup transition for None signal")

        if isinstance(signal, SdlStoppingSignal) and not self._FSM.handles(
            SdlStoppingSignal
        ):
            return self._default_stop

        if isinstance(signal, SdlWorkFailedSignal) and not self._FSM.handles(
            SdlWorkFailedSignal
        ):
            return self._default_work_failed

        try:
            found = self._FSM.find(self.current_state(), signal.id(), signal)
        except Exception as e:
            return self._fail_with(e)
        if found is None and self._FSM._has_condition(self._state, signal.id()):
            return self._wait_for_condition
        if found is None and isinstance(signal, SdlWorkFailedSignal):
            return self._default_work_failed

        # Every process gets a start signal, but not all of them need it
        if found is None and not isinstance(signal, SdlStartSignal):
            SdlLogger.warning(
                f"No handler for signal {signal.id()} ({signal.name()}) "
                f"in state {self.current_state()} for process {self.pid()}"
            )

        return found

    def _enclosing_block(self) -> SdlBlock | None:
        """The block that owns what this process creates."""
        return self._block

    def _child_stopped(self, child: SdlProcess) -> None:
        """Called by the system when a child has been unregistered."""
        if self._block is not None and self._block._terminated:
            return  # This process is about to be terminated too
        if self._FSM.handles(SdlStoppedSignal):
            self._system._post(self, SdlStoppedSignal.create(), src=child)

    def _unregistered(self) -> None:
        """Called by the system when the process has been unregistered."""
        for work in list(self._works):
            work._stop()

    async def _default_stop(self, _: SdlSignal) -> None:
        self.terminate()

    @staticmethod
    def _fail_with(error: Exception) -> Callable[..., Coroutine[Any, Any, None]]:
        """Make a handler that raises an error, to report it like any other."""

        async def fail(_: SdlSignal) -> None:
            raise error

        return fail

    async def _default_work_failed(self, signal: SdlSignal) -> None:
        """Report the error as if a handler had raised it."""
        assert isinstance(signal, SdlWorkFailedSignal)
        raise signal.error

    # methods for sdl system to invoke
    async def _input(self, signal: SdlSignal) -> None:
        """Post a signal to the system queue.

        Args:
            signal: The signal to enqueue

        Raises:
            ValidationError: If signal is invalid
        """
        if not isinstance(signal, SdlSignal):
            raise ValidationError("signal", "signal must be an instance of SdlSignal")

        signal._receiver = self
        await self._system._enqueue(signal)

    async def _wait_for_condition(self, signal: SdlSignal) -> None:
        """Keep a signal until a condition of one of its handlers holds."""
        SdlLogger.debug(
            f"Signal {signal.name()} waits for a condition "
            f"in state {self.current_state()} for process {self.pid()}"
        )
        signal._waiting = True
        self._waiting_count += 1
        await self.save_signal(signal)

    def _release_waiting(self) -> None:
        """Queue the first waiting signal that no longer has to wait.

        Called after each signal that the process handles, so the next one follows
        when this one has been handled. That keeps them in order.
        """
        if any(s._waiting and s._cancelled for s in self._save_signals):
            self._save_signals = [
                s for s in self._save_signals if not (s._waiting and s._cancelled)
            ]
            self._waiting_count = sum(s._waiting for s in self._save_signals)

        for index, signal in enumerate(self._save_signals):
            if signal._waiting and not self._must_wait(signal):
                del self._save_signals[index]
                signal._waiting = False
                self._waiting_count -= 1
                self._system._requeue(self, [signal])
                return

    def _must_wait(self, signal: SdlSignal) -> bool:
        try:
            found = self._FSM.find(self._state, signal.id(), signal)
        except Exception:
            return False  # It is reported when the signal is handled
        return found is None and self._FSM._has_condition(self._state, signal.id())

    async def save_signal(self, signal: SdlSignal) -> None:
        """Keep a signal until the next change of state, and handle it then.

        Args:
            signal: The signal to save
        """
        if isinstance(signal, SdlTimer) and signal.src() == self.pid():
            self._system._track_expiry(self, signal)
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
        *,
        system: SdlSystem,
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
