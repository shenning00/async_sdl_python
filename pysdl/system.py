"""SDL system core implementation.

This module provides the core event loop and system management functionality
for the PySDL framework. Manages process registration, signal routing, timer
scheduling, and the main event loop.
"""

from __future__ import annotations

import asyncio
import inspect
import sys
from collections import deque
from collections.abc import Awaitable, Callable
from heapq import heapify, heappop, heappush
from time import monotonic, time
from typing import TYPE_CHECKING

from .exceptions import (
    QueueError,
    SdlError,
    SignalDeliveryError,
    TimerError,
    ValidationError,
)
from .logger import SdlLogger
from .registry import SdlRegistry
from .system_signals import SdlProcessNotExistSignal
from .timer import SdlTimer
from .trace import SdlTrace, TraceEvent, TraceHook

if TYPE_CHECKING:
    from pysdl.process import SdlProcess
    from pysdl.signal import SdlSignal
    from pysdl.state import SdlState

# Called with the process, the signal, and the exception its handler raised
ErrorHook = Callable[["SdlProcess", "SdlSignal", Exception], object]

# Active timers by process ID, then by timer class ID and appcorr
_TimerMap = dict[str, dict[tuple[int, int], SdlTimer]]

# Expired timers in the same form. There can be several for one key, if a handler
# restarts a timer and then saves the expiry it is handling
_ExpiryMap = dict[str, dict[tuple[int, int], list[SdlTimer]]]

# When a timer is due, a number that increases with each start, the _active_as of
# that start, and the timer. The number is unique, so timers are never compared
_TimerEntry = tuple[int, int, tuple[str, tuple[int, int]], SdlTimer]

# Smallest heap of timers worth clearing of entries that are no longer active
_MIN_COMPACT = 64

# Longest time in seconds to sleep without checking for work. Signals, timers, and
# stop() wake the system at once. This is for what cannot: changes to the system
# clock, and signals sent from another thread.
_MAX_SLEEP = 1.0

# Shortest sleep while a timer is due, so that one that fails cannot use all CPU time
_MIN_SLEEP = 0.001

# Longest time in seconds to handle signals before letting other asyncio tasks run.
# Yielding takes about as long as handling a signal, so doing it after each is slow.
_MAX_BUSY = 0.001


class _SignalQueue(asyncio.Queue["SdlSignal"]):
    """A queue that can also be added to at the front.

    Uses the same extension points as asyncio.PriorityQueue.
    """

    _queue: deque[SdlSignal]
    _at_front = False

    def _put(self, item: SdlSignal) -> None:
        if self._at_front:
            self._queue.appendleft(item)
        else:
            self._queue.append(item)

    def put_front(self, item: SdlSignal) -> None:
        self._at_front = True
        try:
            self.put_nowait(item)
        finally:
            self._at_front = False


class SdlSystem:
    """Instance-based SDL system.

    Manages processes, timers, and signal routing for an independent SDL system instance.

    Attributes:
        proc_map: Registry mapping process IDs to SdlProcess instances.
        registry: Names for looking up this system's processes.
        on_error: Called when a signal handler raises an exception.
        on_trace: Called with an SdlTrace for each signal, change of state, and
            process that starts or stops.
        _timers: Active timers.
        _queued_timers: Expired timers that are queued or saved.
        _heaps: Timers ordered by when they are due, one heap for the monotonic
            clock (False) and one for the wall clock (True). Stopped timers stay
            until they are due or the heap is compacted.
        _compact_at: Size at which each heap is next compacted.
        _starts: Number of timers started so far.
        _queue: Asyncio queue for signal delivery (created lazily).
        _stop: Flag to stop the event loop.
        _finished: True if run() has stopped, and has not been called again.
        _wakeup: Set to end the sleep of an idle system. None if not running.
        _loop: The asyncio event loop that run() is using. None if not running.
    """

    def __init__(
        self, *, on_error: ErrorHook | None = None, on_trace: TraceHook | None = None
    ) -> None:
        """Initialize a new independent SDL system instance.

        Args:
            on_error: Function or coroutine function called with the process,
                the signal, and the exception when a signal handler raises. The
                error is logged first, and the system keeps running unless the
                hook stops it.
            on_trace: Function called with an SdlTrace each time something happens,
                for debugging tools. It runs in the middle of things, so it should
                only take note and return quickly. It can be set or removed at any
                time.
        """
        self.registry = SdlRegistry()
        self.on_error = on_error
        self.on_trace = on_trace
        self.proc_map: dict[str, SdlProcess] = {}
        self._timers: _TimerMap = {}
        self._queued_timers: _ExpiryMap = {}
        self._heaps: dict[bool, list[_TimerEntry]] = {False: [], True: []}
        self._compact_at = {False: _MIN_COMPACT, True: _MIN_COMPACT}
        self._starts = 0
        self._queue: _SignalQueue | None = None
        self._stop: bool = False
        self._finished: bool = False
        self._wakeup: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def timer_map(self) -> dict[str, list[SdlTimer]]:
        """Active timers by process ID.

        This is a copy, for inspection. Use start_timer() and stop_timer() to make
        changes.
        """
        return {pid: list(timers.values()) for pid, timers in self._timers.items()}

    def _get_queue(self) -> _SignalQueue:
        """Get or create the asyncio.Queue lazily for this system instance.

        This is needed because asyncio.Queue must be created within
        a running event loop context.

        Returns:
            The queue for this system instance.
        """
        if self._queue is None:
            self._queue = _SignalQueue()
        return self._queue

    def register(self, process: SdlProcess | None) -> bool:
        """Register a process with this system instance.

        Args:
            process: The process to register

        Returns:
            True if registered successfully, False if already registered

        Raises:
            ValidationError: If process is None or invalid
        """
        if process is None:
            raise ValidationError("process", "Cannot register None as a process")

        pid = process.pid()
        if not pid or not isinstance(pid, str):
            raise ValidationError("pid", f"Process has invalid PID: {pid}")

        if pid not in self.proc_map:
            parent = self.proc_map.get(process.get_parent() or "")
            self.proc_map[pid] = process
            process._terminated = False
            process._block = parent._enclosing_block() if parent else None
            if process._block is not None:
                process._block._add_member(process)
            if self.on_trace is not None:
                self._trace("created", process)
            SdlLogger.event("Registered", process, pid, pid)
            return True

        SdlLogger.warning(f"Process {pid} already registered")
        return False

    def unregister(self, process: SdlProcess | None) -> bool:
        """Unregister a process from this system instance.

        Removes the process from proc_map, stops all its timers and background work,
        and removes its names from the registry. If it is a block, everything in it is terminated.
        Signals that are still queued for it are dropped when their turn comes,
        without an error signal to the sender. Its parent gets SdlStoppedSignal, if
        it handles that.

        Args:
            process: The process to unregister

        Returns:
            True if unregistered, False if another process has taken its place

        Raises:
            ValidationError: If process is invalid
        """
        if process is None:
            raise ValidationError("process", "Cannot unregister None as a process")

        pid = process.pid()
        if not pid:
            raise ValidationError("pid", "Process has invalid PID")

        # A singleton that was created again has the same PID
        if self.proc_map.get(pid, process) is not process:
            SdlLogger.warning(f"Process {pid} has already been replaced")
            return False

        # remove from proc_map
        was_registered = pid in self.proc_map
        if was_registered:
            del self.proc_map[pid]
            SdlLogger.event("Unregistered", process, pid, pid)
        else:
            SdlLogger.warning(f"Process {pid} was not in proc_map during unregister")

        process._terminated = True
        self.registry._remove_process(process)

        # remove active timers
        timers = self._timers.pop(pid, None)
        if timers:
            SdlLogger.event("TimersCleared", process, pid, f"{len(timers)} timers")

        # cancel expiries that are queued but not handled yet
        for expiries in self._queued_timers.pop(pid, {}).values():
            for timer in expiries:
                timer._cancelled = True

        if was_registered and self.on_trace is not None:
            self._trace("stopped", process)

        parent = self.proc_map.get(process.get_parent() or "")
        if was_registered and parent is not None:
            parent._child_stopped(process)
        if process._block is not None:
            process._block._remove_member(process)
        process._unregistered()

        return True

    async def _enqueue(self, signal: SdlSignal) -> None:
        """Enqueue a signal for processing in this system instance.

        Args:
            signal: The signal to enqueue

        Raises:
            ValidationError: If signal is None or invalid
            QueueError: If queue operation fails
        """
        if signal is None:
            raise ValidationError("signal", "Cannot enqueue None as a signal")

        try:
            await self._get_queue().put(signal)
            self._wake()
        except Exception as e:
            SdlLogger.warning(f"Failed to enqueue signal {signal}: {e}")
            raise QueueError(f"Failed to enqueue signal: {e}") from e
        if self.on_trace is not None:
            self._trace("sent", signal._receiver, signal)

    def _post(
        self, process: SdlProcess, signal: SdlSignal, src: SdlProcess | None = None
    ) -> None:
        """Queue a signal without having to await.

        Args:
            process: The process to send it to
            signal: The signal, which is not copied
            src: The sender. The same as process if left out
        """
        signal.set_dst(process.pid())
        signal.set_src((src or process).pid())
        signal._receiver = process
        self._get_queue().put_nowait(signal)
        self._wake()
        if self.on_trace is not None:
            self._trace("sent", process, signal)

    def _requeue(self, process: SdlProcess, signals: list[SdlSignal]) -> None:
        """Put signals that a process saved back at the front of the queue.

        They arrived before everything that is waiting, so they go first, in the
        order given.
        """
        queue = self._get_queue()
        for signal in reversed(signals):
            signal._receiver = process
            queue.put_front(signal)
        self._wake()

    def lookup_proc_map(self, dst: str) -> SdlProcess | None:
        """Lookup a process by PID in this system instance.

        Args:
            dst: The process ID to lookup

        Returns:
            The process if found, None otherwise

        Raises:
            ValidationError: If dst is None or invalid
        """
        if not dst or not isinstance(dst, str):
            raise ValidationError("dst", f"Invalid destination PID: {dst}")

        return self.proc_map.get(dst)

    async def output(self, signal: SdlSignal) -> bool:
        """Send a signal to its destination process in this system instance.

        If the destination process does not exist, a SdlProcessNotExistSignal
        is sent back to the source process (if it exists) to notify it of the
        delivery failure.

        Args:
            signal: The signal to send

        Returns:
            True if signal was delivered, False if destination not found

        Raises:
            ValidationError: If signal is None or invalid
            SignalDeliveryError: If signal delivery to destination fails
        """
        if signal is None:
            raise ValidationError("signal", "Cannot output None as a signal")

        dst = signal.dst()
        if not dst:
            raise ValidationError("signal.dst", "Signal has no destination")

        if dst in self.proc_map:
            process = self.proc_map[dst]
            try:
                await process._input(signal)
                return True
            except Exception as e:
                SdlLogger.warning(f"Failed to deliver signal {signal} to {dst}: {e}")
                raise SignalDeliveryError(
                    destination=dst,
                    message=f"Failed to deliver signal to process {dst}: {e}",
                    signal=str(type(signal).__name__),
                ) from e
        else:
            # Send error signal back to source if it exists
            src = signal.src()
            SdlLogger.warning(f"Signal {signal.name()} to nonexistent process {dst}")
            if self.on_trace is not None:
                self._trace("dropped", None, signal)

            if src and src in self.proc_map:
                error_signal = SdlProcessNotExistSignal(
                    original_signal=type(signal).__name__, destination=dst, source=src
                )
                error_signal.set_dst(src)
                error_signal.set_src("SdlSystem")

                try:
                    source_process = self.proc_map[src]
                    await source_process._input(error_signal)
                    SdlLogger.signal("SdlProcessNotExist", error_signal, source_process)
                except Exception as e:
                    SdlLogger.warning(
                        f"Failed to send error signal to source {src}: {e}"
                    )

            return False

    def start_timer(self, timer: SdlTimer | None) -> None:
        """Start a timer in this system instance.

        Starts a timer for a process. If the timer is already running, it is
        stopped first. Multiple timers can be active for the same process.

        Args:
            timer: The timer to start

        Raises:
            ValidationError: If timer is None
            TimerError: If timer has no source PID
        """
        if timer is None:
            raise ValidationError("timer", "Cannot start None as a timer")

        pid = timer.src()
        if not pid:
            raise TimerError(str(timer), "Timer has no source PID")

        # Stop timer if already running to prevent duplicates
        # Use try-except since stop_timer now raises on None
        try:
            self.stop_timer(timer)
        except ValidationError:
            # Timer not running, that's fine
            pass

        key = (timer.id(), timer.appcorr())
        self._timers.setdefault(pid, {})[key] = timer
        timer._active_as = (pid, key)

        clock = timer._wall_clock
        heap = self._heaps[clock]
        if len(heap) >= self._compact_at[clock]:
            # Waiting for the heap to double keeps the average cost per start low
            heap[:] = filter(self._is_active, heap)
            heapify(heap)
            self._compact_at[clock] = max(_MIN_COMPACT, 2 * len(heap))

        self._starts += 1
        entry = (timer._duration, self._starts, timer._active_as, timer)
        heappush(heap, entry)
        if heap[0] is entry:
            self._wake()

    def _is_active(self, entry: _TimerEntry) -> bool:
        """Check that a timer has not been stopped or restarted since this entry."""
        _, _, active_as, timer = entry
        pid, key = active_as
        return (
            timer._active_as is active_as
            and self._timers.get(pid, {}).get(key) is timer
        )

    def stop_timer(self, timer: SdlTimer | None) -> bool:
        """Stop a timer in this system instance.

        Removes only the specific timer. If this was the last timer for the process,
        the process no longer appears in timer_map.
        If the timer has expired but has not been handled yet, the expiry is
        cancelled, whether it is queued or saved.

        Args:
            timer: The timer to stop

        Returns:
            True if timer was found and stopped, False otherwise

        Raises:
            ValidationError: If timer is None
        """
        if timer is None:
            raise ValidationError("timer", "Cannot stop None as a timer")

        pid = timer.src()
        if not pid:
            SdlLogger.warning(f"Timer {timer} has no source PID")
            return False

        key = (timer.id(), timer.appcorr())
        expiries = self._queued_timers.get(pid, {}).pop(key, [])
        if pid in self._queued_timers and not self._queued_timers[pid]:
            del self._queued_timers[pid]
        for expiry in expiries:
            expiry._cancelled = True

        return self._remove_active(timer) or bool(expiries)

    def _remove_active(self, timer: SdlTimer) -> bool:
        """Remove a timer that is running, leaving any earlier expiry alone.

        Returns:
            True if there was a matching timer
        """
        pid, key = timer.src() or "", (timer.id(), timer.appcorr())

        # Prefer this very timer, whose appcorr may have changed since it started
        if timer._active_as is not None:
            old_pid, old_key = timer._active_as
            if self._timers.get(old_pid, {}).get(old_key) is timer:
                pid, key = old_pid, old_key

        process_timers = self._timers.get(pid)
        if process_timers is None:
            return False

        removed = process_timers.pop(key, None)
        if not process_timers:
            del self._timers[pid]
        return removed is not None

    def _track_expiry(self, process: SdlProcess, expiry: SdlTimer) -> None:
        """Remember an expired timer, so that stopping the timer cancels it."""
        if process._terminated:
            return
        key = (expiry.id(), expiry.appcorr())
        by_key = self._queued_timers.setdefault(process.pid(), {})
        by_key.setdefault(key, []).append(expiry)

    def _forget_expiry(self, expiry: SdlTimer) -> None:
        """Undo _track_expiry(), because the expired timer is being handled."""
        pid, key = expiry.src() or "", (expiry.id(), expiry.appcorr())
        by_key = self._queued_timers.get(pid)
        if by_key is None or key not in by_key:
            return
        # Compare by identity, because timers with the same key are equal
        by_key[key] = [other for other in by_key[key] if other is not expiry]
        if not by_key[key]:
            del by_key[key]
        if not by_key:
            del self._queued_timers[pid]

    async def _get_next_signal(self) -> SdlSignal:
        """Get the next signal from the queue for this system instance.

        Returns:
            The next signal in the queue

        Raises:
            QueueError: If queue operation fails
        """
        try:
            return await self._get_queue().get()
        except Exception as e:
            SdlLogger.warning(f"Failed to get next signal from queue: {e}")
            raise QueueError(f"Failed to get signal from queue: {e}") from e

    async def _process_signal(self, signal: SdlSignal) -> None:
        """Process a single signal by finding and executing its handler.

        Args:
            signal: The signal to process

        Raises:
            ValidationError: If signal validation fails
        """
        if signal._cancelled:
            if self.on_trace is not None:
                self._trace("dropped", signal._receiver, signal)
            # It may have been waiting for a condition, with others behind it
            owner = signal._receiver
            if owner is not None and owner._waiting_count and not owner._terminated:
                owner._release_waiting()
            return
        if isinstance(signal, SdlTimer):
            # Being handled now, so it can no longer be cancelled
            self._forget_expiry(signal)

        process = self._take_receiver(signal)
        if process is None:
            return

        signal_handler = process._lookup_transition(signal)
        if signal_handler is None:
            SdlLogger.signal("SdlSig-NA", signal, process)
            if self.on_trace is not None:
                self._trace("dropped", process, signal)
        else:
            SdlLogger.signal("SdlSig", signal, process)
            # A signal that has to wait is reported as saved instead
            if self.on_trace is not None and (
                signal_handler != process._wait_for_condition
            ):
                self._trace("handled", process, signal)
            await self._call_handler(process, signal, signal_handler)

        # A signal that has started to wait does not change any condition
        if process._waiting_count and not signal._waiting and not process._terminated:
            process._release_waiting()

    def _take_receiver(self, signal: SdlSignal) -> SdlProcess | None:
        """Get the process to handle a signal, unless it has stopped."""
        receiver, signal._receiver = signal._receiver, None
        process = self.lookup_proc_map(signal.dst())  # type: ignore
        if process is not None and (receiver is None or receiver is process):
            return process

        if process is None:
            SdlLogger.warning(f"Signal destination process not found: {signal.dst()}")
        else:
            SdlLogger.warning(
                f"Signal {signal.name()} was for a stopped process: {signal.dst()}"
            )
        if self.on_trace is not None:
            self._trace("dropped", receiver, signal)
        return None

    def _trace(
        self,
        event: TraceEvent,
        process: SdlProcess | None,
        signal: SdlSignal | None = None,
        old_state: SdlState | None = None,
    ) -> None:
        """Call the on_trace hook. Check that there is one first, which is faster."""
        if self.on_trace is None:
            return
        state = None if process is None else process.current_state()
        try:
            self.on_trace(
                SdlTrace(event, monotonic(), process, state, old_state, signal)
            )
        except Exception as e:
            SdlLogger.error(f"Error in on_trace hook: {e}", e)

    async def _call_handler(
        self,
        process: SdlProcess,
        signal: SdlSignal,
        signal_handler: Callable[[SdlSignal], Awaitable[None]],
    ) -> None:
        """Run a signal handler, and report any error it raises."""
        try:
            await signal_handler(signal)
        except Exception as e:
            SdlLogger.error(
                f"Error in signal handler for {signal} in {process}: {e}", e
            )
            # Continue processing - don't crash the system
            await self._call_error_hook(process, signal, e)
        except asyncio.CancelledError as e:
            if self._is_run_cancelled():
                raise
            # Not an Exception, but no reason to stop every other process
            error = SdlError("Signal handler awaited something that was cancelled")
            error.__cause__ = e
            SdlLogger.error(
                f"Error in signal handler for {signal} in {process}: {error}", error
            )
            await self._call_error_hook(process, signal, error)

    @staticmethod
    def _is_run_cancelled() -> bool:
        """Check if a CancelledError is meant for the task that is in run().

        Before Python 3.11 there is no way to tell, so assume that it is.
        """
        if sys.version_info >= (3, 11):
            task = asyncio.current_task()
            return task is None or task.cancelling() > 0
        else:  # noqa: RET505 - mypy needs the else to skip this branch
            return True

    async def _call_error_hook(
        self, process: SdlProcess, signal: SdlSignal, error: Exception
    ) -> None:
        if self.on_error is None:
            return
        try:
            result = self.on_error(process, signal, error)
            if inspect.isawaitable(result):
                await result
        except Exception as e:
            SdlLogger.error(f"Error in on_error hook: {e}", e)
        except asyncio.CancelledError as e:
            if self._is_run_cancelled():
                raise
            SdlLogger.error("on_error hook awaited something that was cancelled", e)

    async def run(self) -> bool:
        """Main event loop for this SDL system instance.

        Processes signals from the queue and handles timer expiration.
        Other asyncio tasks run whenever it is idle, and at least about once per
        millisecond while it is busy, unless a handler takes longer than that.
        Continues running until stop() is called. The asyncio event loop is left
        running, and run() can be called again afterwards.

        Returns:
            True when stopped normally

        Raises:
            Various exceptions may be raised during signal processing
        """
        self._loop = loop = asyncio.get_running_loop()
        self._wakeup = wakeup = asyncio.Event()
        self._finished = False
        try:
            self._finished = await self._run_until_stopped(loop, wakeup)
            return self._finished
        finally:
            self._loop = self._wakeup = None

    async def _run_until_stopped(
        self, loop: asyncio.AbstractEventLoop, wakeup: asyncio.Event
    ) -> bool:
        yield_at = monotonic() + _MAX_BUSY
        while True:
            try:
                await self._wait_for_work(loop, wakeup)

                # Everything runs in one task, so the queue cannot empty meanwhile
                signal = None
                if not self._get_queue().empty():
                    signal = await self._get_next_signal()

                if signal is not None:
                    try:
                        await self._process_signal(signal)
                    except ValidationError as e:
                        SdlLogger.warning(f"Validation error processing signal: {e}")
                    finally:
                        del signal

                # Check for timer expiries
                try:
                    if self._is_timer_due():
                        await self._expire(
                            round(monotonic() * 1000), round(time() * 1000)
                        )
                except Exception as e:
                    SdlLogger.warning(f"Error processing timer expiration: {e}")

                # Check for stop of the system
                if self._stop is True:
                    self._stop = False
                    return True

                # Allow other async runners to run
                if monotonic() >= yield_at:
                    await asyncio.sleep(0)
                    yield_at = monotonic() + _MAX_BUSY

            except QueueError as e:
                SdlLogger.warning(f"Queue error in main loop: {e}")
                # Continue running - the queue error may be transient
                await asyncio.sleep(0.1)
            except KeyboardInterrupt:
                SdlLogger.warning("Keyboard interrupt received, stopping system")
                return True
            except Exception as e:
                SdlLogger.warning(f"Unexpected error in main loop: {e}")
                # Continue running to avoid complete system failure
                await asyncio.sleep(0.1)

    async def _wait_for_work(
        self, loop: asyncio.AbstractEventLoop, wakeup: asyncio.Event
    ) -> None:
        """Sleep until there is a signal, a timer is due, or stop() is called."""
        # Clear before checking, so that a wake-up after the check is not lost
        wakeup.clear()
        if self._stop or not self._get_queue().empty():
            return

        seconds = _MAX_SLEEP
        for wall_clock, heap in self._heaps.items():
            while heap and not self._is_active(heap[0]):
                heappop(heap)
            if not heap:
                continue
            until_due = heap[0][0] / 1000 - (time() if wall_clock else monotonic())
            seconds = min(seconds, max(until_due, _MIN_SLEEP))

        alarm = loop.call_later(seconds, wakeup.set)
        try:
            await wakeup.wait()
        finally:
            alarm.cancel()

    def _wake(self) -> None:
        if self._wakeup is not None:
            self._wakeup.set()

    def stop(self) -> None:
        """Stop this SDL system instance.

        If called before run(), run() returns almost at once. Has no effect if the
        system has already stopped.

        Can be called from another thread, or from an operating system signal
        handler.
        """
        loop = self._loop
        if loop is None and self._finished:
            return
        self._stop = True
        if loop is not None:
            loop.call_soon_threadsafe(self._wake)

    def _is_timer_due(self) -> bool:
        """Check if _expire() has anything to do, including for stopped timers."""
        monotonic_heap, wall_heap = self._heaps[False], self._heaps[True]
        return bool(
            (monotonic_heap and monotonic_heap[0][0] <= round(monotonic() * 1000))
            or (wall_heap and wall_heap[0][0] <= round(time() * 1000))
        )

    async def _expire(self, msec: int, wall_msec: int | None = None) -> None:
        """Process timer expirations for this system instance.

        Delivers expired timer signals, the most overdue first, and removes the
        timers. Does nothing until the earliest timer is due.

        Args:
            msec: Current time on the monotonic clock, in milliseconds
            wall_msec: Current time since the epoch, in milliseconds. The same as
                msec if left out

        Raises:
            TimerError: If timer processing fails critically
        """
        # How far each timer is from being due (zero or less), its start number, and
        # its entry. Sorting by that puts timers from both clocks in one order
        overdue: list[tuple[int, int, _TimerEntry]] = []
        for heap, now in (
            (self._heaps[False], msec),
            (self._heaps[True], msec if wall_msec is None else wall_msec),
        ):
            while heap and heap[0][0] <= now:
                entry = heappop(heap)
                if self._is_active(entry):
                    overdue.append((entry[0] - now, entry[1], entry))
        if not overdue:
            return
        overdue.sort()

        expired: list[tuple[str, SdlTimer]] = []

        for lateness, _, entry in overdue:
            due, _, (pid, _), timer = entry
            try:
                timer._expire(due - lateness)
                if timer._expired():
                    expired.append((pid, timer))
                    continue
            except Exception as e:
                SdlLogger.warning(f"Error checking timer expiration for {timer}: {e}")
            # Still active, so try again later
            heappush(self._heaps[timer._wall_clock], entry)

        for pid, timer in expired:
            try:
                if not self._remove_active(timer):
                    SdlLogger.warning(f"Timer {timer} was already stopped")
            except Exception as e:
                SdlLogger.warning(f"Error removing expired timer {timer}: {e}")

            try:
                # Queue a copy, so that cancelling this expiry does not affect
                # the caller's timer if it is started again
                fired = timer._copy()
                fired._cancelled = False
                if await self.output(fired):
                    self._track_expiry(self.proc_map[pid], fired)
            except Exception as e:
                SdlLogger.warning(f"Failed to deliver expired timer {timer}: {e}")
