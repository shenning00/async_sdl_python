"""SDL system core implementation.

This module provides the core event loop and system management functionality
for the PySDL framework. Manages process registration, signal routing, timer
scheduling, and the main event loop.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import warnings
from collections.abc import Callable
from time import time
from typing import TYPE_CHECKING

from .exceptions import (
    QueueError,
    SignalDeliveryError,
    TimerError,
    ValidationError,
)
from .logger import SdlLogger
from .registry import SdlRegistry
from .system_signals import SdlProcessNotExistSignal
from .timer import SdlTimer

if TYPE_CHECKING:
    from pysdl.process import SdlProcess
    from pysdl.signal import SdlSignal

# Called with the process, the signal, and the exception its handler raised
ErrorHook = Callable[["SdlProcess", "SdlSignal", Exception], object]


class SdlSystem:
    """Instance-based SDL system.

    Manages processes, timers, and signal routing for an independent SDL system instance.

    Attributes:
        proc_map: Registry mapping process IDs to SdlProcess instances.
        timer_map: Registry mapping process IDs to lists of active timers.
        registry: Names for looking up this system's processes.
        on_error: Called when a signal handler raises an exception.
        _queued_timers: Expired timers, by process ID, not yet handled.
        _queue: Asyncio queue for signal delivery (created lazily).
        _stop: Flag to stop the event loop.
    """

    def __init__(self, *, on_error: ErrorHook | None = None) -> None:
        """Initialize a new independent SDL system instance.

        Args:
            on_error: Function or coroutine function called with the process,
                the signal, and the exception when a signal handler raises. The
                error is logged first, and the system keeps running unless the
                hook stops it.
        """
        self.registry = SdlRegistry()
        self.on_error = on_error
        self.proc_map: dict[str, SdlProcess] = {}
        self.timer_map: dict[str, list[SdlTimer]] = {}
        self._queued_timers: dict[str, list[SdlTimer]] = {}
        self._queue: asyncio.Queue[SdlSignal] | None = None
        self._stop: bool = False

    def _get_queue(self) -> asyncio.Queue[SdlSignal]:
        """Get or create the asyncio.Queue lazily for this system instance.

        This is needed because asyncio.Queue must be created within
        a running event loop context.

        Returns:
            The queue for this system instance.
        """
        if self._queue is None:
            self._queue = asyncio.Queue()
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
            self.proc_map[pid] = process
            SdlLogger.event("Registered", process, pid, pid)
            return True

        SdlLogger.warning(f"Process {pid} already registered")
        return False

    def unregister(self, process: SdlProcess | None) -> bool:
        """Unregister a process from this system instance.

        Removes the process from proc_map and stops all its timers. Note: This does not send error signals for pending signals
        in the process's inbox, as those signals are in the system queue, not
        process-specific queues.

        Args:
            process: The process to unregister

        Returns:
            True if unregistered successfully, False if process is None

        Raises:
            ValidationError: If process is invalid
        """
        if process is None:
            raise ValidationError("process", "Cannot unregister None as a process")

        pid = process.pid()
        if not pid:
            raise ValidationError("pid", "Process has invalid PID")

        # remove from proc_map
        if pid in self.proc_map:
            del self.proc_map[pid]
            SdlLogger.event("Unregistered", process, pid, pid)
        else:
            SdlLogger.warning(f"Process {pid} was not in proc_map during unregister")

        # remove from timer_map
        if pid in self.timer_map:
            timer_count = len(self.timer_map[pid])
            del self.timer_map[pid]
            SdlLogger.event("TimersCleared", process, pid, f"{timer_count} timers")

        # cancel expiries that are queued but not handled yet
        for timer in self._queued_timers.pop(pid, []):
            timer._cancelled = True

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
        except Exception as e:
            SdlLogger.warning(f"Failed to enqueue signal {signal}: {e}")
            raise QueueError(f"Failed to enqueue signal: {e}") from e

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

        if pid not in self.timer_map:
            self.timer_map[pid] = []
        self.timer_map[pid].append(timer)

    def stop_timer(self, timer: SdlTimer | None) -> bool:
        """Stop a timer in this system instance.

        Removes only the specific timer from the timer map. If this was the last
        timer for the process, the PID entry is removed from the timer map entirely.
        If the timer has expired but has not been handled yet, the queued expiry is
        cancelled.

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

        queued = self._remove_timer(self._queued_timers, pid, timer)
        if queued is not None:
            queued._cancelled = True

        active = self._remove_timer(self.timer_map, pid, timer)
        return active is not None or queued is not None

    def startTimer(self, timer: SdlTimer | None) -> None:
        """Deprecated alias for start_timer()."""
        warnings.warn(
            "startTimer() is deprecated, use start_timer()",
            DeprecationWarning,
            stacklevel=2,
        )
        self.start_timer(timer)

    def stopTimer(self, timer: SdlTimer | None) -> bool:
        """Deprecated alias for stop_timer()."""
        warnings.warn(
            "stopTimer() is deprecated, use stop_timer()",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.stop_timer(timer)

    @staticmethod
    def _remove_timer(
        timers: dict[str, list[SdlTimer]], pid: str, timer: SdlTimer
    ) -> SdlTimer | None:
        """Remove a timer from a per-process map, dropping empty entries.

        Returns:
            The removed timer, or None if there was no matching timer
        """
        timer_list = timers.get(pid, [])
        if timer not in timer_list:
            return None

        removed = timer_list.pop(timer_list.index(timer))
        if not timer_list:
            del timers[pid]
        return removed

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
        if isinstance(signal, SdlTimer):
            if signal._cancelled:
                return
            # Being handled now, so it can no longer be cancelled
            queued = self._queued_timers.get(signal.src() or "", [])
            if any(timer is signal for timer in queued):
                self._remove_timer(self._queued_timers, signal.src() or "", signal)

        process = self.lookup_proc_map(signal.dst())  # type: ignore
        if process is None:
            SdlLogger.warning(f"Signal destination process not found: {signal.dst()}")
            return

        signal_handler = process._lookup_transition(signal)
        if signal_handler is None:
            SdlLogger.signal("SdlSig-NA", signal, process)
            return

        SdlLogger.signal("SdlSig", signal, process)
        try:
            await signal_handler(signal)
        except Exception as e:
            SdlLogger.error(
                f"Error in signal handler for {signal} in {process}: {e}", e
            )
            # Continue processing - don't crash the system
            await self._call_error_hook(process, signal, e)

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

    async def run(self) -> bool:
        """Main event loop for this SDL system instance.

        Processes signals from the queue and handles timer expiration.
        Continues running until stop() is called. The asyncio event loop is left
        running, and run() can be called again afterwards.

        Returns:
            True when stopped normally

        Raises:
            Various exceptions may be raised during signal processing
        """
        while True:
            try:
                # Get next signal with timeout to allow periodic timer checks
                signal = None
                try:
                    signal = await asyncio.wait_for(
                        self._get_next_signal(), timeout=0.01
                    )  # 10ms timeout
                except asyncio.TimeoutError:
                    # No signal available, continue to timer check
                    pass

                if signal is not None:
                    try:
                        await self._process_signal(signal)
                    except ValidationError as e:
                        SdlLogger.warning(f"Validation error processing signal: {e}")
                    finally:
                        del signal

                # Check for timer expiries
                try:
                    await self._expire(int(round(time() * 1000)))  # current time in ms
                except Exception as e:
                    SdlLogger.warning(f"Error processing timer expiration: {e}")

                # Check for stop of the system
                if self._stop is True:
                    self._stop = False
                    return True

                # Allow other async runners to run
                await asyncio.sleep(0)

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

    def stop(self) -> None:
        """Stop this SDL system instance."""
        self._stop = True

    async def _expire(self, msec: int) -> None:
        """Process timer expirations for this system instance.

        Checks all active timers and delivers expired timer signals.
        Removes expired timers from the timer map.

        Args:
            msec: Current time in milliseconds

        Raises:
            TimerError: If timer processing fails critically
        """
        expired: list[tuple[str, SdlTimer]] = []

        for pid, timerList in self.timer_map.items():
            for timer in timerList:
                try:
                    timer._expire(msec)
                    if timer._expired():
                        expired.append((pid, timer))
                except Exception as e:
                    SdlLogger.warning(
                        f"Error checking timer expiration for {timer}: {e}"
                    )

        for pid, timer in expired:
            try:
                if not self.stop_timer(timer):
                    SdlLogger.warning(f"Timer {timer} was already stopped")
            except Exception as e:
                SdlLogger.warning(f"Error removing expired timer {timer}: {e}")

            try:
                # Queue a copy, so that cancelling this expiry does not affect
                # the caller's timer if it is started again
                fired = copy.copy(timer)
                if await self.output(fired):
                    self._queued_timers.setdefault(pid, []).append(fired)
            except Exception as e:
                SdlLogger.warning(f"Failed to deliver expired timer {timer}: {e}")
