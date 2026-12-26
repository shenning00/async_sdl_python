"""Blocks: processes that own everything created inside them."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from pysdl.logger import SdlLogger
from pysdl.process import SdlProcess
from pysdl.signal import SdlSignal
from pysdl.system import SdlSystem
from pysdl.system_signals import SdlStoppingSignal
from pysdl.timer import SdlTimer


class _StopTimeout(SdlTimer):
    """Expires when the processes in a block have had long enough to stop."""


class SdlBlock(SdlProcess):
    """A process that owns everything created inside it.

    A block has states and handlers like any other process. It also owns the
    processes it creates, the processes those create, and so on. When the block
    stops, for whatever reason, they all stop too. A block inside a block belongs
    to the outer one, and owns its own contents.

    Ownership is decided when a process is created, by its parent. It lasts until
    the process stops, even if the parent stops first or set_parent() is called.
    A singleton belongs to the block it was first created in, if any.

    terminate() stops the block and its contents immediately. stop() first asks the
    contents to stop, so that they can clean up. The block keeps handling signals
    until they are gone, and only then gets its own SdlStoppingSignal. It gets no
    SdlStoppedSignal for children that it asked to stop.

    Class Attributes:
        stop_timeout: Seconds that stop() gives the contents to stop, before it
            terminates those that are left. None to wait for as long as it takes.

    Example:
        >>> class Dialog(SdlBlock):
        ...     asking = SdlState()
        ...
        ...     @on(start, SdlStartSignal)
        ...     async def begin(self, _):
        ...         await self.spawn(Button, "Keep")
        ...         await self.spawn(Button, "Discard")
        ...         await self.next_state(self.asking)
        ...
        ...     @on(asking, Clicked)
        ...     async def clicked(self, signal):
        ...         await self.output(Answer.create(signal.data), self.get_parent())
        ...         self.terminate()  # both buttons stop too
    """

    stop_timeout: float | None = 5.0

    def __init__(
        self,
        parent_pid: str | None,
        config_data: Any | None = None,
        *,
        system: SdlSystem,
    ) -> None:
        super().__init__(parent_pid, config_data, system=system)
        # Processes this block owns, by PID, oldest first. The contents of a nested
        # block are not included, because that block owns them
        self._members: dict[str, SdlProcess] = {}
        # PIDs of members that have been asked to stop
        self._asked: set[str] = set()
        self._stop_timer: _StopTimeout | None = None

    def _enclosing_block(self) -> SdlBlock | None:
        return self

    def _add_member(self, process: SdlProcess) -> None:
        self._members[process.pid()] = process

    def _remove_member(self, process: SdlProcess) -> None:
        """Forget a member that has stopped, and continue stop() if it was the last."""
        pid = process.pid()
        if self._members.get(pid) is not process:
            return
        del self._members[pid]

        if not self._members and self._stop_timer is not None:
            self.stop_timer(self._stop_timer)
            self._stop_timer = None

        if pid in self._asked:
            self._asked.remove(pid)
            if not self._asked and not self._terminated:
                # Goes behind anything the members sent before they stopped. If
                # others were created meanwhile, they are asked when it arrives
                self._system._post(self, SdlStoppingSignal.create())

    def _child_stopped(self, child: SdlProcess) -> None:
        # While stopping, the block gets one signal when all members are gone. A
        # handler that replaces stopped children would keep it from ever ending
        if child.pid() not in self._asked:
            super()._child_stopped(child)

    def _unregistered(self) -> None:
        super()._unregistered()
        self._terminate_members()

    def _terminate_members(self) -> None:
        """Terminate all members, newest first."""
        while self._members:
            # Looking for the last entry with reversed() passes over every slot that
            # was deleted before, which takes long in a large block. popitem() gives
            # those slots up. The member goes back in, to be removed as usual
            pid, member = self._members.popitem()
            self._members[pid] = member
            self._terminate_member(member)

    def _terminate_member(self, member: SdlProcess) -> None:
        try:
            member.terminate()
        except Exception as e:
            SdlLogger.error(f"Error terminating {member} in block {self}: {e}", e)
        # A subclass may have replaced terminate() with something that failed
        if not member._terminated:
            self._system.unregister(member)
        self._remove_member(member)

    def _lookup_transition(
        self, signal: SdlSignal | None
    ) -> Callable[..., Coroutine[Any, Any, None]] | None:
        if isinstance(signal, _StopTimeout):
            return self._stop_timed_out
        if isinstance(signal, SdlStoppingSignal) and self._members:
            return self._stop_members
        return super()._lookup_transition(signal)

    async def _stop_members(self, _: SdlSignal) -> None:
        """Ask the members to stop. The last to do so sends this signal again."""
        if self._stop_timer is None and self.stop_timeout is not None:
            self._stop_timer = self.start_timer(_StopTimeout, delay=self.stop_timeout)

        members = [m for pid, m in self._members.items() if pid not in self._asked]
        # Before asking any, so that one that stops at once is not taken for the last
        self._asked.update(member.pid() for member in members)
        for member in reversed(members):
            try:
                await member.stop()
            except Exception as e:
                SdlLogger.error(f"Error stopping {member} in block {self}: {e}", e)
                self._terminate_member(member)

    async def _stop_timed_out(self, _: SdlSignal) -> None:
        self._stop_timer = None
        SdlLogger.warning(
            f"Block {self} is terminating processes that did not stop in time: "
            f"{', '.join(self._members)}"
        )
        self._terminate_members()
