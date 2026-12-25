"""Name-based process registry for PySDL framework.

This module provides the SdlRegistry class for registering and looking up
processes by symbolic names rather than PIDs. This is useful for well-known
services that other processes need to locate.

Example:
    Registering and looking up processes::

        # Register a service
        system.registry.add("database", db_process.pid())

        # Look up the service from another process
        db_pid = self.system.registry.get("database")
        if db_pid is not None:
            await self.output(query, db_pid)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pysdl.process import SdlProcess


class SdlRegistry:
    """Maps names to process IDs or other values.

    Each system has its own registry, available as system.registry, or as
    self.system.registry inside a process. When a process is stopped, names for
    its PID are removed.
    """

    def __init__(self) -> None:
        self._registry: dict[str, Any] = {}
        # The names of each value, so that a process's names are found quickly
        self._names: dict[str | int, set[str]] = {}

    @staticmethod
    def _value_key(value: Any) -> str | int:
        """Identify a value: strings by content, and anything else by identity."""
        return value if isinstance(value, str) else id(value)

    def add(self, key: str, value: Any) -> None:
        """Add a value under a name, replacing any existing one.

        Args:
            key: The name to register.
            value: The value to associate with the name (typically a PID).
        """
        self.remove(key)
        self._registry[key] = value
        self._names.setdefault(self._value_key(value), set()).add(key)

    def get(self, key: str) -> Any | None:
        """Look up a name.

        Args:
            key: The name to look up.

        Returns:
            The registered value, or None if the name is not registered.
        """
        return self._registry.get(key)

    def remove(self, key: str) -> bool:
        """Remove a name.

        Args:
            key: The name to remove.

        Returns:
            True if the name was registered, False otherwise.
        """
        if key not in self._registry:
            return False
        value_key = self._value_key(self._registry.pop(key))
        names = self._names[value_key]
        names.remove(key)
        if not names:
            del self._names[value_key]
        return True

    def _remove_process(self, process: SdlProcess) -> None:
        """Remove every name for a process, whether by its PID or the process."""
        for value in (process.pid(), process):
            for name in self._names.pop(self._value_key(value), ()):
                del self._registry[name]
