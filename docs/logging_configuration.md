# PySDL Logging Configuration Guide

## Overview

The PySDL framework includes a powerful and flexible logging system that allows you to control what events are logged, at what verbosity level, and with minimal performance overhead.

## Table of Contents

1. [Quick Start](#quick-start)
2. [Log Levels](#log-levels)
3. [Log Categories](#log-categories)
4. [Configuration Methods](#configuration-methods)
5. [Performance Considerations](#performance-considerations)
6. [Common Configurations](#common-configurations)
7. [Best Practices](#best-practices)

## Quick Start

### Default Configuration

Importing PySDL does not change your application's logging. Until you enable more, only warnings and errors are shown:

```python
from pysdl.logger import SdlLogger

SdlLogger.info("System starting")  # Not shown
SdlLogger.configure()              # Enable everything, at DEBUG level
SdlLogger.info("System starting")  # Shown
```

Messages go to the `pysdl` logger of Python's `logging` module. If your application has set up handlers, PySDL uses those. Otherwise, `configure()` writes to stdout. If you use `logging.basicConfig()`, call it before `SdlLogger.configure()`, or messages will appear twice.

Signal, state, and process events are logged at DEBUG level, so they need `level="DEBUG"`.

### Basic Configuration

Configure logging at application startup:

```python
from pysdl.logger import SdlLogger

# Set log level to INFO (hide DEBUG messages)
SdlLogger.configure(level="INFO")

# Enable only specific categories
SdlLogger.configure(
    level="DEBUG",
    categories={"signals": True, "states": True, "processes": False}
)
```

### Environment Variable Configuration

Configure via environment variables (useful for deployment):

```bash
# Set log level
export SDL_LOG_LEVEL=WARNING

# Enable specific categories
export SDL_LOG_CATEGORIES=signals,states

# Run your application
python examples/main.py
```

## Log Levels

PySDL supports standard Python logging levels:

| Level | Value | Description | Use Case |
|-------|-------|-------------|----------|
| DEBUG | 10 | Detailed diagnostic information | Development, troubleshooting |
| INFO | 20 | General informational messages | Production monitoring |
| WARNING | 30 | Warning messages for unusual situations | Production monitoring |
| ERROR | 40 | Error messages for failures | Production monitoring |
| CRITICAL | 50 | Critical failures | Disables all framework logging (no built-in methods log at this level) |

### Setting Log Level

```python
from pysdl.logger import SdlLogger

# Set to INFO - hides DEBUG messages
SdlLogger.configure(level="INFO")

# Set to WARNING - only warnings and errors
SdlLogger.configure(level="WARNING")

# Effectively disable logging
SdlLogger.configure(level="CRITICAL")
```

## Log Categories

PySDL organizes logging into six categories that can be independently controlled:

| Category | Description | Events Logged |
|----------|-------------|---------------|
| `signals` | Signal delivery and routing | Signal sends, deliveries, non-deliveries |
| `states` | State machine transitions | State changes |
| `processes` | Process lifecycle | Process creation, stopping, registration |
| `timers` | Timer events | Timer starts, expirations, cancellations |
| `system` | System-level events | System start, stop, errors |
| `application` | Application messages | Custom app-level logging |

### Controlling Categories

```python
from pysdl.logger import SdlLogger

# Enable only signal and state logging
SdlLogger.configure(
    categories={
        "signals": True,
        "states": True,
        "processes": False,
        "timers": False,
        "system": False,
        "application": False
    }
)

# Disable only signal logging
SdlLogger.configure(
    categories={"signals": False}
)
```

## Configuration Methods

### 1. Direct API Configuration

Most flexible method, configured programmatically:

```python
from pysdl.logger import SdlLogger

# Configure at application startup
SdlLogger.configure(
    level="INFO",
    categories={"signals": True, "states": True}
)

# Check current configuration
config = SdlLogger.get_configuration()
print(f"Log level: {config['level']}")
print(f"Enabled categories: {config['categories']}")

# Reset to defaults
SdlLogger.configure(reset=True)
```

### 2. Environment Variables

Best for deployment and containerized environments:

```bash
# Set log level
export SDL_LOG_LEVEL=INFO

# Enable specific categories (comma-separated)
export SDL_LOG_CATEGORIES=signals,states,processes

# Disable all logging
export SDL_LOG_LEVEL=CRITICAL
```

**Note**: Environment variables are read once, on the first logging call or the first call to `configure()`. Arguments to `configure()` take precedence over them.

### 3. Checking If Logging Is Enabled

For expensive operations, check before logging:

```python
from pysdl.logger import SdlLogger, LogCategory

# Use is_enabled() to avoid expensive operations before logging
if SdlLogger.is_enabled(LogCategory.SIGNALS):
    # Perform expensive formatting only if logging is enabled
    formatted_data = format_complex_signal_data()

# Note: Specialized methods like signal() already check categories internally
SdlLogger.signal("SdlSig", signal, process)

# For general logging, just call the methods directly
SdlLogger.debug("Simple debug message")
SdlLogger.info("System started")
```

## Performance Considerations

### Performance Impact

Logging has a performance cost, especially at DEBUG level with all categories enabled. The PySDL logger uses several optimization techniques:

1. **Lazy Evaluation**: Expensive formatting only occurs if logging is enabled
2. **Category Filtering**: Early exit if category is disabled
3. **Level Checking**: Level checked before any processing

### Benchmark Results

Signals, changes of state, and process events are all logged at DEBUG level. Any
higher level therefore costs the same: next to nothing. At DEBUG level, each category
that is enabled adds the cost of formatting and writing its messages.

Measured with `benchmarks/bench.py logging` on Python 3.13 and an Apple M4, with the
output discarded. Writing to a terminal or a file takes longer.

| Configuration | Two processes exchanging signals | Process that changes state on every signal |
|---------------|---------------------|-------|
| Not configured, or INFO, WARNING, or CRITICAL level | 2.3 µs per signal | 2.7 µs per signal |
| DEBUG, signals and states disabled | 2.4 µs | 2.8 µs |
| DEBUG, signals disabled | 2.4 µs | 9.0 µs |
| DEBUG, states disabled | 8.8 µs | 9.3 µs |
| DEBUG, all categories | 8.8 µs | 14.7 µs |

A logged message costs about 6 µs, which is more than twice the cost of handling the
signal itself.

### Recommended Configurations by Environment

#### Development

Maximum visibility for debugging:

```python
SdlLogger.configure(level="DEBUG")  # All categories enabled by default
```

#### Testing

Signals, states, and processes, to verify behavior. These are logged at DEBUG level:

```python
SdlLogger.configure(
    level="DEBUG",
    categories={"signals": True, "states": True, "processes": True}
)
```

#### Production

Minimal overhead, capture only important events:

```python
SdlLogger.configure(
    level="WARNING",
    categories={"signals": False, "states": False, "processes": True}
)
```

#### Performance-Critical Production

Maximum performance, logging disabled:

```python
SdlLogger.configure(level="CRITICAL")
```

## Common Configurations

### 1. Debug Signal Routing Issues

```python
SdlLogger.configure(
    level="DEBUG",
    categories={
        "signals": True,     # See all signal deliveries
        "states": False,     # Hide state transitions
        "processes": False   # Hide process lifecycle
    }
)
```

### 2. Debug State Machine Issues

```python
SdlLogger.configure(
    level="DEBUG",
    categories={
        "signals": False,    # Hide signals
        "states": True,      # See state transitions
        "processes": True    # See process lifecycle
    }
)
```

### 3. Monitor Process Creation

```python
SdlLogger.configure(
    level="DEBUG",  # Process events are logged at this level
    categories={
        "signals": False,
        "states": False,
        "processes": True    # Only process events
    }
)
```

### 4. Production Monitoring

```python
SdlLogger.configure(
    level="WARNING",  # Only warnings and errors
    categories={
        "system": True,      # System events
        "processes": True    # Process lifecycle
    }
)
```

### 5. Silent Mode (Testing)

```python
SdlLogger.configure(
    level="CRITICAL"  # Effectively silent
)
```

## Best Practices

### 1. Configure Early

Configure logging at application startup, before creating any processes:

```python
from pysdl.logger import SdlLogger
from pysdl.system import SdlSystem

async def main():
    # Configure logging first
    SdlLogger.configure(level="INFO")

    # Then create processes and run system
    system = SdlSystem()
    await MyProcess.create(None, system=system)
    await system.run()
```

### 2. Use Environment Variables for Deployment

For containerized or cloud deployments, use environment variables:

```dockerfile
# Dockerfile
ENV SDL_LOG_LEVEL=WARNING
ENV SDL_LOG_CATEGORIES=processes,system
```

### 3. Check Configuration Programmatically

Verify configuration in tests or at startup:

```python
config = SdlLogger.get_configuration()
assert config['level'] == 'WARNING'
assert config['categories']['signals'] is False
```

### 4. Use Appropriate Levels

- **DEBUG**: Detailed information, typically only for diagnosing problems
- **INFO**: General informational messages confirming normal operation
- **WARNING**: Something unexpected happened, but application continues
- **ERROR**: Serious problem, some functionality is not working

```python
SdlLogger.debug("Signal queue has 5 pending items")
SdlLogger.info("System initialized successfully")
SdlLogger.warning("Process exceeded normal response time")
SdlLogger.error("Failed to deliver signal to destination")
```

### 5. Optimize Hot Paths

For code that runs frequently, check if logging is enabled to avoid overhead:

```python
from pysdl.logger import SdlLogger, LogCategory

# Pattern 1: Optimize when you have expensive PRE-PROCESSING
def process_many_signals(signals):
    signals_enabled = SdlLogger.is_enabled(LogCategory.SIGNALS)
    for signal in signals:
        if signals_enabled:
            # Expensive operation you want to skip if logging is disabled
            detailed_context = gather_expensive_context_data(signal)
        # signal() already checks internally - this is just for optimization
        SdlLogger.signal("SdlSig", signal, process)

# Pattern 2: Most common case - just call the method directly
def process_many_signals_simple(signals):
    for signal in signals:
        # signal() checks internally - no manual check needed
        SdlLogger.signal("SdlSig", signal, process)
```

### 6. Reset Between Tests

In test suites, reset configuration to avoid test pollution:

```python
def test_something():
    # Reset to defaults at start of test
    SdlLogger.configure(reset=True)

    # Configure for this specific test
    SdlLogger.configure(level="DEBUG")

    # Run test...
```

## Example: Dynamic Configuration

You can change configuration at runtime:

```python
import asyncio
from pysdl.logger import SdlLogger
from pysdl.system import SdlSystem

async def main():
    # Start with minimal logging
    SdlLogger.configure(level="WARNING")

    # Create and start system
    system = SdlSystem()
    await MyProcess.create(None, system=system)
    runner = asyncio.create_task(system.run())

    # Run for a while...
    await asyncio.sleep(1.0)

    # Enable verbose logging to debug an issue
    SdlLogger.configure(level="DEBUG", categories={"signals": True})

    # Continue running with verbose logging...
    await runner
```

## Troubleshooting

### Logging Not Appearing

Check that:
1. Log level is set appropriately (DEBUG is most verbose)
2. Category is enabled for the type of event you expect
3. Your logger configuration is called before creating processes

### Too Much Logging

Reduce verbosity:
```python
# Increase log level threshold
SdlLogger.configure(level="INFO")  # or "WARNING"

# Disable noisy categories
SdlLogger.configure(categories={"signals": False})
```

### Performance Issues

If logging is causing performance problems:
```python
# Option 1: Increase threshold
SdlLogger.configure(level="WARNING")

# Option 2: Disable categories
SdlLogger.configure(categories={"signals": False, "states": False})

# Option 3: Disable entirely
SdlLogger.configure(level="CRITICAL")
```

## API Reference

### SdlLogger.configure()

```python
@classmethod
def configure(
    cls,
    level: Optional[str] = None,
    categories: Optional[Dict[str, bool]] = None,
    reset: bool = False
) -> None:
```

Configure logger settings.

**Parameters**:
- `level`: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
- `categories`: Dict mapping category names to enabled status
- `reset`: If True, reset to defaults before applying settings

### SdlLogger.is_enabled()

```python
@classmethod
def is_enabled(cls, category: LogCategory, level: int = logging.DEBUG) -> bool:
```

Check if logging is enabled for a category and level.

**Parameters**:
- `category`: LogCategory enum value
- `level`: Logging level to check (default: DEBUG)

**Returns**: True if logging is enabled, False otherwise

### SdlLogger.get_configuration()

```python
@classmethod
def get_configuration(cls) -> Dict[str, Any]:
```

Get current logger configuration.

**Returns**: Dict with 'level' and 'categories' keys

## Additional Resources

- [PySDL Architecture](architecture.md) - Understand the framework
- [API Reference](api_reference.md) - Complete API documentation
- [Troubleshooting Guide](troubleshooting.md) - Common issues and solutions
