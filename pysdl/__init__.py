"""
Async SDL Python - A Python implementation of the SDL (Specification and Description Language) framework.

This package provides an asynchronous framework for building concurrent systems using
the actor model with processes, signals, and state machines.
"""

from __future__ import annotations

# Core components
from .block import SdlBlock
from .children_manager import SdlChildrenManager
from .diagram import state_diagram

# Exceptions
from .exceptions import (
    QueueError,
    SdlError,
    SignalDeliveryError,
    TimerError,
    ValidationError,
)
from .id_generator import SdlIdGenerator
from .logger import LogCategory, SdlLogger
from .process import SdlProcess, SdlSingletonProcess
from .registry import SdlRegistry
from .runner import run
from .signal import SdlSignal
from .state import SdlState, star, start, wait
from .state_machine import SdlStateMachine, on
from .system import SdlSystem

# System signals
from .system_signals import (
    SdlProcessNotExistSignal,
    SdlStarSignal,
    SdlStartSignal,
    SdlStoppedSignal,
    SdlStoppingSignal,
    SdlStopSignal,
    SdlWorkFailedSignal,
)
from .timer import SdlTimer
from .trace import SdlTrace
from .work import SdlWork

__all__ = [
    # Core components
    "SdlBlock",
    "SdlChildrenManager",
    "SdlIdGenerator",
    "SdlLogger",
    "SdlProcess",
    "SdlRegistry",
    "SdlSignal",
    "SdlSingletonProcess",
    "SdlState",
    "SdlStateMachine",
    "SdlSystem",
    "SdlTimer",
    "SdlTrace",
    "SdlWork",
    # Run a program
    "run",
    # Handler decorator
    "on",
    # Diagrams
    "state_diagram",
    # Logging categories
    "LogCategory",
    # State constants
    "star",
    "start",
    "wait",
    # System signals
    "SdlProcessNotExistSignal",
    "SdlStarSignal",
    "SdlStartSignal",
    "SdlStopSignal",
    "SdlStoppedSignal",
    "SdlStoppingSignal",
    "SdlWorkFailedSignal",
    # Exceptions
    "QueueError",
    "SdlError",
    "SignalDeliveryError",
    "TimerError",
    "ValidationError",
]
