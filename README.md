# PySDL - Python Asynchronous SDL Library

[![Python Version](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![CI](https://github.com/shenning00/async_sdl_python/actions/workflows/ci.yml/badge.svg)](https://github.com/shenning00/async_sdl_python/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/shenning00/async_sdl_python/branch/main/graph/badge.svg)](https://codecov.io/gh/shenning00/async_sdl_python)

A lightweight, asynchronous Python library implementing the **Specification and Description Language (SDL)** actor model pattern for building concurrent, event-driven applications.

## Overview

PySDL provides a clean, type-safe framework for building applications based on the actor model and finite state machines. It leverages Python's asyncio for efficient concurrent execution while maintaining clean separation of concerns through message passing.

**Key Features:**

- **Actor Model Implementation**: Processes communicate exclusively through asynchronous signals
- **Finite State Machines**: Define complex behavior through clean state transitions
- **Star Wildcard Matching**: Handle signals from any state or any signal in a state
- **Type-Safe Design**: Comprehensive type hints for better IDE support and type checking
- **Async/Await Native**: Built on asyncio for high-performance concurrent execution
- **Timer Support**: Multiple concurrent timers per process with millisecond precision
- **Process Hierarchies**: Parent-child process relationships with lifecycle management
- **Singleton Processes**: Built-in support for singleton service patterns
- **Configurable Logging**: Fine-grained control over logging with minimal performance overhead

## Quick Start

### Installation

**Using pip**:
```bash
pip install git+https://github.com/shenning00/async_sdl_python.git
```

> **Note:** This project is not on PyPI. The package named `pysdl` there is unrelated.

**From source**:
```bash
git clone https://github.com/shenning00/async_sdl_python.git
cd async_sdl_python
# Upgrade pip first to avoid installation issues
python -m pip install --upgrade pip
# Install in editable mode with dev dependencies
pip install -e ".[dev]"
```

> **Note:** Upgrading pip is recommended to ensure editable installs work correctly with pyproject.toml-based projects.

**Using PYTHONPATH** (for development):
```bash
export PYTHONPATH=/path/to/async_sdl_python:$PYTHONPATH
```

### Hello World Example

Here's a simple ping-pong example demonstrating the core concepts:

```python
import pysdl
from pysdl import SdlProcess, SdlSignal, SdlStartSignal, SdlState, SdlTimer, on, start


class Ping(SdlSignal):
    """A ping, sent back and forth."""


class PauseTimer(SdlTimer):
    """Wait before replying."""


class Player(SdlProcess):
    """Returns each ping after a pause."""

    @on(start, Ping)
    async def receive(self, signal):
        print(f"{self.pid()} received ping {signal.data}")
        self.ping = signal
        self.start_timer(PauseTimer, delay=0.5)

    @on(start, PauseTimer)
    async def reply(self, _):
        await self.output(Ping.create(self.ping.data + 1), self.ping.src())


class Game(SdlProcess):
    """Starts the game, and stops it after a few pings."""

    playing = SdlState()

    @on(start, SdlStartSignal)
    async def begin(self, _):
        self.player = await self.spawn(Player)
        await self.output(Ping.create(1), self.player)
        await self.next_state(self.playing)

    @on(playing, Ping)
    async def receive(self, signal):
        print(f"{self.pid()} received ping {signal.data}")
        if signal.data >= 5:
            self.system.stop()
        else:
            await self.output(Ping.create(signal.data + 1), self.player)


if __name__ == "__main__":
    pysdl.run(Game)
```

## Core Concepts

### Processes (Actors)

Processes are independent actors that:
- Maintain their own internal state
- Communicate only through signals (messages)
- Execute state transitions in response to signals
- Can create child processes
- Can own everything created inside them, as an `SdlBlock`
- Can start and stop timers
- Can run slow work in the background and get the result as a signal

### Signals (Messages)

Signals are typed messages that:
- Are routed between processes by PID
- Carry optional data payloads
- Trigger state transitions when received
- Are queued and processed asynchronously

### States & State Machines

State machines define process behavior:
- Each process has exactly one current state
- States define which signals trigger which handlers
- Handlers can have conditions
- Handlers can send signals and transition to new states
- State transitions are logged automatically

### Timers

Timers enable time-based behavior:
- Multiple concurrent timers per process
- Millisecond precision
- Automatic delivery as signals when expired
- Can be started, stopped, and restarted

## Documentation

- **[Architecture Guide](docs/architecture.md)**: Deep dive into design decisions and patterns
- **[API Reference](docs/api_reference.md)**: Complete API documentation with examples
- **[Getting Started Tutorial](docs/getting_started.md)**: Step-by-step guide for beginners
- **[Examples](docs/examples.md)**: Comprehensive examples demonstrating features
- **[Logging Configuration](docs/logging_configuration.md)**: Configure logging levels and categories
- **[Troubleshooting](docs/troubleshooting.md)**: Common issues and solutions

## Project Structure

```
async_sdl_python/
├── pysdl/                  # Core library package
│   ├── __init__.py         # Public API exports
│   ├── system.py           # Event loop and system management
│   ├── process.py          # Process base classes
│   ├── block.py            # Processes that own what they create
│   ├── runner.py           # run() entry point
│   ├── signal.py           # Signal base class
│   ├── state.py            # State representation
│   ├── state_machine.py    # FSM implementation
│   ├── diagram.py          # State diagrams of process classes
│   ├── trace.py            # Reports for debugging tools
│   ├── timer.py            # Timer implementation
│   ├── work.py             # Background work
│   ├── logger.py           # Event logging
│   ├── children_manager.py # Child process management
│   ├── id_generator.py     # Unique ID generation
│   ├── registry.py         # Name-based process registry
│   └── system_signals.py   # Built-in system signals
├── tests/                  # Test suite
├── docs/                   # Documentation
├── examples/               # Example applications
│   └── main.py             # Ping-pong example
└── README.md               # This file
```

## Requirements

- **Python**: 3.9 or higher (uses type hints and async features)
- **Dependencies**: None (uses only Python standard library)
- **Development Dependencies**:
  - pytest >= 8.0
  - pytest-asyncio >= 0.23
  - pytest-cov >= 4.1
  - mypy >= 1.13 (for type checking)
  - ruff >= 0.8 (for linting)

## Testing

Run the test suite:

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=pysdl --cov-report=html

# Run the benchmarks, or only some sections of them
PYTHONPATH=. python benchmarks/bench.py
PYTHONPATH=. python benchmarks/bench.py messaging timers

# Run type checking
mypy pysdl/

# Run linting
ruff check pysdl/
```

## Contributing

Contributions are welcome! Please:

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Add tests for new functionality
4. Ensure all tests pass and coverage remains high
5. Run type checking and linting
6. Commit your changes (`git commit -m 'Add amazing feature'`)
7. Push to the branch (`git push origin feature/amazing-feature`)
8. Open a Merge Request

### Development Guidelines

- **Type Safety**: All code must have comprehensive type hints
- **Testing**: Maintain >90% test coverage
- **Documentation**: Update docs for API changes
- **Code Style**: Follow PEP 8, use ruff formatter
- **Async**: Use async/await properly, avoid blocking calls
- **Logging**: Use SdlLogger for framework events

## License

This project is licensed under the MIT License - see the LICENSE file for details.

## Authors

- Scott Henning - Initial work

## Acknowledgments

- Inspired by the ITU-T Z.100 Specification and Description Language (SDL)
- Built on Python's powerful asyncio framework
- Designed for clarity, type safety, and performance

## Support

- **Issues**: Report bugs via GitHub Issues
- **Documentation**: See the [docs/](docs/) directory
- **Examples**: See [examples/main.py](examples/main.py) and [docs/examples.md](docs/examples.md)

## Roadmap

Future enhancements under consideration:

- [x] Instance-based system design (multiple independent systems) - **Completed in v1.0.0**
- [ ] Enhanced debugging and introspection tools
- [x] State machine visualization, with `pysdl.state_diagram()`
- [x] Performance benchmarking suite, in `benchmarks/bench.py`
- [ ] Additional example applications
- [ ] Integration with popular async frameworks

## Version History

- **2.0.0** (unreleased) - Bug fixes and API cleanup **[BREAKING CHANGES]**
  - See [MIGRATION_GUIDE.md](MIGRATION_GUIDE.md) to upgrade and [CHANGELOG.md](CHANGELOG.md) for details

- **1.0.0** (2024-10-26) - Instance-based system **[BREAKING CHANGES]**
  - Refactored `SdlSystem` from static class to instance-based
  - Added `system` parameter to `SdlProcess` creation and initialization
  - Processes now reference their system instance via `self._system`
  - Enables multiple independent systems in the same process
  - Eliminates global state for better testability
  - All tests updated (242 tests, 83% coverage)
  - All examples updated to use instance-based API

- **0.0.1** - Initial release
  - Core actor model implementation
  - Async signal routing
  - Finite state machines
  - Timer support
  - Process hierarchies
  - Type-safe API
