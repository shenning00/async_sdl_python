"""State machine implementation for PySDL framework.

This module provides the finite state machine implementation used to define
process behavior based on state and signal combinations. Supports 4-level
priority wildcard matching for flexible handler resolution.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Coroutine, Iterable
from typing import Any, NamedTuple, TypeVar

from pysdl.exceptions import ValidationError
from pysdl.signal import SdlSignal
from pysdl.state import SdlState, star
from pysdl.system_signals import SdlStarSignal

H = TypeVar("H", bound=Callable[..., Coroutine[Any, Any, None]])

# Decides if a handler applies. Called with the process and the signal
Condition = Callable[[Any, Any], object]

Handler = Callable[..., Coroutine[Any, Any, None]]

# Attribute holding what on() declared for a method, as arguments of SdlTransition
TRANSITIONS_ATTR = "_sdl_transitions"


class SdlTransition(NamedTuple):
    """What on() declared for one state and signal, and the method it was used on."""

    state: SdlState
    signal: type[SdlSignal]
    when: Condition | None
    to: tuple[SdlState, ...]
    name: str


def _check_state(state: SdlState) -> None:
    if state is None:
        raise ValidationError("state", "State cannot be None")

    if not isinstance(state, SdlState):
        raise ValidationError("state", f"Expected SdlState, got {type(state).__name__}")


def _check_condition(when: object) -> None:
    if not callable(when):
        raise ValidationError("when", "Condition must be a function")
    if inspect.iscoroutinefunction(when):
        # Its result would always count as true
        raise ValidationError("when", "Condition must not be defined with 'async def'")


def on(
    state: SdlState,
    signal: type[SdlSignal],
    *,
    when: Condition | None = None,
    to: SdlState | Iterable[SdlState] = (),
) -> Callable[[H], H]:
    """Mark a process method as the handler for a signal in a state.

    Can be stacked to handle several states or signals with one method. A
    subclass that overrides the method keeps its transitions.

    With a condition, the handler is only used if the condition holds when the
    signal's turn comes. Several handlers for the same state and signal are tried in
    the order they are defined, and the one without a condition last. If none
    applies, the search goes on as if they were not there, first to handlers for the
    star state or star signal.

    If nothing applies in the end, the signal waits. The conditions are checked again
    each time the process has handled another signal, and when its state changes. To
    drop the signal instead, add a handler without a condition that does nothing.

    Args:
        state: State in which the handler is active
        signal: Signal class that triggers the handler
        when: Function that is called with the process and the signal, and returns
            whether the handler applies. It should not change anything
        to: State that the handler can change to, or several. This is only used to
            draw state_diagram(). The handler still has to call next_state()

    Returns:
        A decorator that returns the method unchanged

    Raises:
        ValidationError: If state or signal is invalid

    Example:
        >>> class Player(SdlProcess):
        ...     @on(start, SdlStartSignal)
        ...     async def begin(self, signal): ...
        ...
        ...     @on(ready, Play, when=lambda self, signal: self.lives > 0, to=playing)
        ...     async def play(self, signal): ...
    """
    # Reuse the state machine's own argument checks. The state may not have its
    # name yet, because classes name their attributes after the class body runs
    _check_state(state)
    SdlStateMachine().event(signal)
    if when is not None:
        _check_condition(when)
    targets = (to,) if isinstance(to, SdlState) else tuple(to)
    for target in targets:
        _check_state(target)

    def decorate(method: H) -> H:
        transitions = getattr(method, TRANSITIONS_ATTR, ())
        setattr(
            method, TRANSITIONS_ATTR, (*transitions, (state, signal, when, targets))
        )
        return method

    return decorate


class SdlStateMachine:
    """Base SDL state machine class.

    Implements a finite state machine with state/signal-based handler routing.
    Supports wildcard matching for flexible handler definitions.

    Attributes:
        _state: Current state being configured (builder pattern).
        _event: Current event ID being configured (builder pattern).
        _states: Registry of all defined states.
        _events: Registry of all defined event IDs.
        _handlers: Nested mapping from (state, event_id) to handler functions.
        _conditional: Handlers that have a condition, in the order to try them,
            by state and event ID.
    """

    _state: SdlState | None
    _event: int | None
    _states: dict[SdlState, None]
    _events: dict[int, None]
    _handlers: dict[SdlState, dict[int, Handler]]
    _conditional: dict[
        SdlState, dict[int, list[tuple[Callable[[Any], object], Handler]]]
    ]

    def __init__(self) -> None:
        self._state = None
        self._event = None
        self._states = {}
        self._events = {}
        self._handlers = {}
        self._conditional = {}

    def state(self, state: SdlState) -> SdlStateMachine:
        """Set the current state for defining transitions.

        Args:
            state: The state to set as current

        Returns:
            Self for method chaining

        Raises:
            ValidationError: If state is None or invalid type
        """
        _check_state(state)

        self._state = state
        self._states[state] = None
        return self

    def event(self, event: type[SdlSignal]) -> SdlStateMachine:
        """Set the current event/signal for defining transitions.

        Args:
            event: The signal class to set as current event

        Returns:
            Self for method chaining

        Raises:
            ValidationError: If event is None or not a SdlSignal subclass
        """
        if event is None:
            raise ValidationError("event", "Event cannot be None")

        try:
            if not issubclass(event, SdlSignal):
                raise ValidationError(
                    "event", f"Expected SdlSignal subclass, got {event}"
                )
        except TypeError as exc:
            raise ValidationError(
                "event", f"Event must be a class, got {type(event)}"
            ) from exc

        self._event = event.id()
        self._events[self._event] = None
        return self

    def handler(
        self, handle: Handler, *, when: Callable[[Any], object] | None = None
    ) -> SdlStateMachine:
        """Register a handler for the current state and event.

        If a handler already exists for this state/event combination, it will be
        replaced (overwritten) with the new handler. Handlers with a condition are
        added to the existing ones instead, and tried first, in the order added.

        Args:
            handle: The async handler function to register
            when: Function that is called with the signal, and returns whether the
                handler applies

        Returns:
            Self for method chaining

        Raises:
            ValidationError: If handler or condition is not valid, or state/event
                not set
        """
        if not callable(handle):
            raise ValidationError("handler", "Handler must be callable")

        if self._state is None:
            raise ValidationError("state", "State must be set before adding handler")

        if self._event is None:
            raise ValidationError("event", "Event must be set before adding handler")

        if when is not None:
            _check_condition(when)
            by_event = self._conditional.setdefault(self._state, {})
            by_event.setdefault(self._event, []).append((when, handle))
            return self

        if self._state not in self._handlers:
            self._handlers[self._state] = {}

        self._handlers[self._state][self._event] = handle
        return self

    def handles(self, event: type[SdlSignal]) -> bool:
        """Check if any state has a handler for exactly this signal.

        Args:
            event: The signal class to look for

        Returns:
            True if a handler is registered in at least one state, with or without
            a condition
        """
        event_id = event.id()
        return any(event_id in events for events in self._handlers.values()) or any(
            event_id in events for events in self._conditional.values()
        )

    def _has_condition(self, state: SdlState, event: int) -> bool:
        """Check if find() can pass over a handler for this signal."""
        if not self._conditional:
            return False
        star_id = SdlStarSignal.id()
        return any(
            event in events or star_id in events
            for events in (self._conditional.get(key, ()) for key in (state, star))
        )

    def done(self) -> bool:
        """Complete state machine definition.

        Signals that all states, events, and handlers have been defined.
        This is part of the builder pattern API.

        Returns:
            True to indicate successful completion.
        """
        return True

    def find(
        self, state: SdlState, event: int, signal: SdlSignal | None = None
    ) -> Handler | None:
        """Find handler with 4-level priority wildcard matching.

        Priority order (highest to lowest):
        1. Exact match: (state, event)
        2. Star state: (star, event) - any state, specific signal
        3. Star signal: (state, SdlStarSignal.id()) - specific state, any signal
        4. Double star: (star, SdlStarSignal.id()) - any state, any signal

        At each level, handlers whose condition does not hold are passed over.

        Args:
            state: The state to lookup
            event: The event ID to lookup
            signal: The signal to check conditions with

        Returns:
            The handler function if found, None otherwise

        Raises:
            ValidationError: If state or event is None/invalid
        """
        if state is None:
            raise ValidationError("state", "Cannot find handler for None state")

        if event is None:
            raise ValidationError("event", "Cannot find handler for None event")

        if self._conditional:
            return self._find_conditional(state, event, signal)

        # Hashing a state is slow, so look each one up only once
        # Priority 1: Exact match (state, event)
        handlers = self._handlers.get(state)
        if handlers is not None and event in handlers:
            return handlers[event]

        # Priority 2: Star state (star, event) - specific signal, any state
        star_handlers = self._handlers.get(star)
        if star_handlers is not None and event in star_handlers:
            return star_handlers[event]

        # Priority 3: Star signal (state, SdlStarSignal) - any signal, specific state
        star_id = SdlStarSignal.id()
        if handlers is not None and star_id in handlers:
            return handlers[star_id]

        # Priority 4: Double star (star, SdlStarSignal) - catch-all
        if star_handlers is not None:
            return star_handlers.get(star_id)

        return None

    def _find_conditional(
        self, state: SdlState, event: int, signal: SdlSignal | None
    ) -> Handler | None:
        """Do the same as find(), for a state machine that has conditions."""
        star_id = SdlStarSignal.id()
        for key in ((state, event), (star, event), (state, star_id), (star, star_id)):
            of_state, of_event = key
            for when, handler in self._conditional.get(of_state, {}).get(of_event, ()):
                if when(signal):
                    return handler
            unconditional = self._handlers.get(of_state, {}).get(of_event)
            if unconditional is not None:
                return unconditional
        return None
