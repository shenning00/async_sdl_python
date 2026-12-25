"""State diagrams of process classes."""

from __future__ import annotations

import re

from pysdl.exceptions import ValidationError
from pysdl.process import SdlProcess
from pysdl.state import SdlState, star, start
from pysdl.state_machine import SdlTransition
from pysdl.system_signals import SdlStarSignal


def state_diagram(process_type: type[SdlProcess]) -> str:
    """Describe the states of a process class as a Mermaid state diagram.

    GitHub and many other tools draw Mermaid text as a picture, for example in a
    Markdown code block marked "mermaid". No process is created.

    Each handler declared with @on(..., to=...) is drawn as an arrow to each of the
    states it names. A handler without that is listed inside its own state, because
    there is no telling which state it leads to. Handlers for the star state start
    from a box called "any state". A condition is shown in brackets, by name if it
    is a named function.

    Args:
        process_type: The process class to describe. Inherited handlers are included

    Returns:
        The diagram as Mermaid text

    Raises:
        ValidationError: If process_type is not a process class, or has no handlers
            declared with @on

    Example:
        >>> print(state_diagram(Dialog))
    """
    if not (isinstance(process_type, type) and issubclass(process_type, SdlProcess)):
        raise ValidationError(
            "process_type", "process_type must be a subclass of SdlProcess"
        )
    transitions = process_type._decorated_transitions()
    if not transitions:
        raise ValidationError(
            "process_type", f"{process_type.name()} has no handlers declared with @on"
        )

    states = dict.fromkeys(
        state for t in transitions for state in (t.state, *t.to) if state != start
    )
    ids = _make_ids([start, *states])

    lines = ["---", f"title: {process_type.name()}", "---", "stateDiagram-v2"]
    if process_type._init_state_machine is not SdlProcess._init_state_machine:
        lines.append("    %% Handlers added in _init_state_machine() are not shown")
    for state, state_id in ids.items():
        name = "any state" if state == star else state.name().replace('"', "'")
        lines.append(f'    state "{name}" as {state_id}')
    lines.append(f"    [*] --> {ids[start]}")

    # Several handlers can lead to the same line, which is only needed once
    arrows = dict.fromkeys(
        line for transition in transitions for line in _describe(transition, ids)
    )
    return "\n".join([*lines, *arrows]) + "\n"


def _make_ids(states: list[SdlState]) -> dict[SdlState, str]:
    """Give each state an ID that Mermaid accepts and does not use itself."""
    ids: dict[SdlState, str] = {}
    for state in states:
        base = "any" if state == star else re.sub(r"\W", "_", state.name())
        state_id, number = f"s_{base}", 2
        while state_id in ids.values():
            state_id, number = f"s_{base}_{number}", number + 1
        ids[state] = state_id
    return ids


def _describe(transition: SdlTransition, ids: dict[SdlState, str]) -> list[str]:
    signal = transition.signal
    label = "any signal" if signal is SdlStarSignal else signal.__name__
    if transition.when is not None:
        name = getattr(transition.when, "__name__", "<lambda>")
        label += " [condition]" if name == "<lambda>" else f" [{name}]"

    source = ids[transition.state]
    if not transition.to:
        return [f"    {source} : {label}"]
    return [f"    {source} --> {ids[state]} : {label}" for state in transition.to]
