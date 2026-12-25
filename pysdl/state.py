"""State management for PySDL framework.

This module defines the base state class and predefined states used in
state machines throughout the PySDL framework.
"""

from __future__ import annotations

from pysdl.exceptions import ValidationError


class SdlState:
    """Base SDL state class.

    Represents a state in a finite state machine. States are used to define
    process behavior and transition logic based on incoming signals.

    A state created without a name takes the name of the class attribute it is
    assigned to.

    Attributes:
        _name: Internal state identifier, or None if not named yet.

    Example:
        >>> class Door(SdlProcess):
        ...     closed = SdlState()
        >>> Door.closed.name()
        'closed'
    """

    _name: str | None

    def __init__(self, name: str | None = None) -> None:
        """Initialize a state.

        Args:
            name: The state identifier. May be left out for class attributes.
        """
        self._name = name

    def __set_name__(self, owner: type, name: str) -> None:
        """Take the attribute's name, unless the state already has one."""
        if self._name is None:
            self._name = name

    def __str__(self) -> str:
        """Return string representation of the state.

        Returns:
            The state name.
        """
        return "<unnamed>" if self._name is None else self._name

    def __eq__(self, other: object) -> bool:
        """States are equal when their names are equal."""
        if not isinstance(other, SdlState):
            return NotImplemented
        if self._name is None:
            return self is other
        return self._name == other._name

    def __hash__(self) -> int:
        """Hash by name, consistent with equality.

        Raises:
            ValidationError: If the state has no name yet
        """
        return hash(self.name())

    def __format__(self, formatspec: str) -> str:
        """Format the state name.

        Args:
            formatspec: The format specification.

        Returns:
            Formatted state name.
        """
        return format(str(self), formatspec)

    def id(self) -> str:
        """Get the state identifier.

        Returns:
            The state identifier string.

        Raises:
            ValidationError: If the state has no name yet
        """
        return self.name()

    def name(self) -> str:
        """Get the state name.

        Returns:
            The state name string.

        Raises:
            ValidationError: If the state has no name yet
        """
        if self._name is None:
            raise ValidationError(
                "state",
                "State has no name. Assign it to a class attribute, "
                "or use SdlState('name')",
            )
        return self._name

    def _set_name(self, _name: str) -> None:
        """Set the state name (internal method).

        Args:
            _name: The new state name.

        Note:
            This is a private method used for internal state management.
        """
        self._name = _name


# Predefined states used throughout the framework
start = SdlState("start")
"""The initial state for all processes."""

wait = SdlState("wait")
"""A common waiting state for processes."""

star = SdlState("*")
"""Wildcard state for catch-all state machine handlers."""
