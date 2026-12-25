"""Reports of what happens in a system, for debugging tools."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Literal, NamedTuple

if TYPE_CHECKING:
    from pysdl.process import SdlProcess
    from pysdl.signal import SdlSignal
    from pysdl.state import SdlState

TraceEvent = Literal[
    "created", "sent", "handled", "saved", "dropped", "state", "stopped"
]


class SdlTrace(NamedTuple):
    """Something that happened in a system, as passed to its on_trace hook.

    Events:
        created: A process was registered.
        sent: A signal was queued for a process. Timers that expire count too.
        handled: A process is about to run its handler for a signal.
        saved: A process keeps a signal for later, because of save_signal() or
            because no condition holds. It is not sent again, but handled, saved, or
            dropped when its turn comes.
        dropped: A signal will not be handled. Its destination does not exist or has
            stopped, no handler applies, or its timer or work was stopped.
        state: A process changed its state.
        stopped: A process was unregistered.

    Attributes:
        event: What happened
        time: When, in seconds on the clock of time.monotonic()
        process: The process it happened to. For a signal that is the receiver, or
            None if there is no such process
        state: The state that process is in now
        old_state: The state it was in before. Only for "state"
        signal: The signal, with its src(), dst(), and data. The same object in every
            event about it. None for "created", "state", and "stopped"
    """

    event: TraceEvent
    time: float
    process: SdlProcess | None
    state: SdlState | None
    old_state: SdlState | None = None
    signal: SdlSignal | None = None


TraceHook = Callable[[SdlTrace], object]
