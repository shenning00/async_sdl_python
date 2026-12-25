"""Timer implementation for PySDL framework.

This module provides timer functionality for scheduling delayed signal delivery.
Timers inherit from SdlSignal and are delivered to processes when they expire.
"""

from __future__ import annotations

from typing import Any, TypeVar

from pysdl.signal import SdlSignal

T = TypeVar("T", bound="SdlTimer")


class SdlTimer(SdlSignal):
    """SDL timer class.

    Extends SdlSignal to provide timer functionality with expiration tracking.
    Timers are scheduled with the system and delivered as signals when they expire.

    Attributes:
        _id: Unique class-level timer ID (inherited from SdlSignal).
        _appcorr: Application correlator for distinguishing timer instances.
        _duration: Time at which the timer is due, in milliseconds.
        _expiry: Time when the timer was last checked, in milliseconds.
        _wall_clock: True if these times are since the epoch, False if they are on
            the monotonic clock.
        _cancelled: True if stopped after expiring but before being handled.
        _active_as: Process ID and key under which the timer was last started.
        data: Optional data payload carried by the timer signal.
    """

    _id: int | None = None
    _appcorr: int
    _duration: int
    _expiry: int
    _wall_clock: bool
    _cancelled: bool
    _active_as: tuple[str, tuple[int, int]] | None

    @classmethod
    def create(cls: type[T], data: Any | None = None) -> T:
        signal = cls(data)
        signal._id = signal.id()
        return signal

    def __init__(self, data: Any | None = None) -> None:
        super().__init__()
        self._appcorr = 0
        self._duration = 0
        self._expiry = 0
        self._wall_clock = False
        self._cancelled = False
        self._active_as = None
        self.data = data

    def __str__(self) -> str:
        base = super().__str__()
        return f"[{base} appcorr: {self._appcorr}]"

    def dumpdata(self) -> str:
        """Return pretty-printed timer data.

        Returns:
            String containing the application correlator value.
        """
        return f"appcorr: {self._appcorr}"

    def __eq__(self, rhs: object) -> bool:
        if not isinstance(rhs, SdlTimer):
            return NotImplemented
        return self._compare(rhs) == 0

    def __ne__(self, rhs: object) -> bool:
        if not isinstance(rhs, SdlTimer):
            return NotImplemented
        return self._compare(rhs) != 0

    def __lt__(self, rhs: SdlTimer) -> bool:
        return self._compare(rhs) < 0

    def __le__(self, rhs: SdlTimer) -> bool:
        return self._compare(rhs) <= 0

    def __gt__(self, rhs: SdlTimer) -> bool:
        return self._compare(rhs) > 0

    def __ge__(self, rhs: SdlTimer) -> bool:
        return self._compare(rhs) >= 0

    def appcorr(self) -> int:
        """Get the application correlator.

        Returns:
            The application correlator value.
        """
        return self._appcorr

    def set_appcorr(self, _appcorr: int) -> None:
        """Set the application correlator.

        Args:
            _appcorr: The application correlator value to set.
        """
        self._appcorr = _appcorr

    def _start(self, msec: int, *, wall_clock: bool = False) -> None:
        """Set the time at which the timer is due.

        Args:
            msec: Time in milliseconds.
            wall_clock: True if msec is since the epoch, False if it is on the
                monotonic clock.
        """
        self._duration = msec
        self._wall_clock = wall_clock
        self._expiry = 0

    def _expired(self) -> bool:
        """Check if the timer has expired.

        Returns:
            True if expired, False otherwise.
        """
        return self._expiry >= self._duration

    def _expire(self, msec: int) -> None:
        """Update timer expiry with current time.

        Args:
            msec: Current time in milliseconds.
        """
        self._expiry = msec

    def _compare(self, rhs: SdlTimer) -> int:
        """Compare this timer with another for sorting.

        Args:
            rhs: The timer to compare with.

        Returns:
            -1 if self < rhs, 1 if self > rhs, 0 if equal.

        Note:
            Comparison is based on timer ID and application correlator.
        """
        if self.id() < rhs.id():
            return -1
        if self.id() > rhs.id():
            return 1
        if self.appcorr() < rhs.appcorr():
            return -1
        if self.appcorr() > rhs.appcorr():
            return 1
        return 0
