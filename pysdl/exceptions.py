"""
Custom exceptions for the SDL framework.

This module defines all custom exception classes used throughout the SDL system.
All exceptions inherit from SdlError, which is the base exception for the framework.
"""

from __future__ import annotations


class SdlError(Exception):
    """Base exception for all SDL framework errors.

    All custom SDL exceptions inherit from this base class, making it easy to
    catch all SDL-related errors with a single except clause.

    Attributes:
        message: The error message describing what went wrong
    """

    def __init__(self, message: str) -> None:
        """Initialize the exception.

        Args:
            message: Human-readable error message
        """
        self.message = message
        super().__init__(self.message)


class SignalDeliveryError(SdlError):
    """Exception raised when a signal cannot be delivered.

    This exception is raised when there are issues delivering a signal,
    such as when the destination process doesn't exist or when the signal
    queue encounters an error.

    Attributes:
        signal: The signal that failed to deliver (if available)
        destination: The intended destination PID
        message: The error message
    """

    def __init__(self, destination: str, message: str = "", signal: str = "") -> None:
        """Initialize the exception.

        Args:
            destination: The destination PID where delivery failed
            message: Optional additional context about the error
            signal: Optional signal type that failed to deliver
        """
        self.destination = destination
        self.signal = signal
        if not message:
            if signal:
                message = (
                    f"Failed to deliver signal '{signal}' to process '{destination}'"
                )
            else:
                message = f"Failed to deliver signal to process '{destination}'"
        super().__init__(message)


class TimerError(SdlError):
    """Exception raised when timer operations fail.

    This exception is raised when there are issues with timer management,
    such as starting a timer with invalid parameters, or when timer
    expiration encounters errors.

    Attributes:
        timer: String representation of the timer
        message: The error message
    """

    def __init__(self, timer: str = "", message: str = "") -> None:
        """Initialize the exception.

        Args:
            timer: Optional string representation of the timer
            message: Error message describing the problem
        """
        self.timer = timer
        if not message:
            if timer:
                message = f"Timer error: {timer}"
            else:
                message = "Timer operation failed"
        super().__init__(message)


class QueueError(SdlError):
    """Exception raised when queue operations fail.

    This exception is raised when there are issues with the signal queue,
    such as queue full conditions or other queue-related errors.

    Attributes:
        message: The error message
    """

    def __init__(self, message: str = "Queue operation failed") -> None:
        """Initialize the exception.

        Args:
            message: Error message describing the problem
        """
        super().__init__(message)


class ValidationError(SdlError):
    """Exception raised when input validation fails.

    This exception is raised when input parameters fail validation,
    such as invalid PIDs, signal types, or other parameter issues.

    Attributes:
        parameter: The parameter that failed validation
        message: The error message
    """

    def __init__(self, parameter: str, message: str = "") -> None:
        """Initialize the exception.

        Args:
            parameter: The parameter that failed validation
            message: Error message describing the validation failure
        """
        self.parameter = parameter
        if not message:
            message = f"Validation error: invalid {parameter}"
        super().__init__(message)
