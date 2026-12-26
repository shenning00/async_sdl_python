# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.0.0] - Unreleased

See [MIGRATION_GUIDE.md](MIGRATION_GUIDE.md) for upgrade instructions.

### Added
- `pysdl.run(process_type)`, which creates a system and runs one root process
- `SdlProcess.spawn(process_type)`, which creates a child process
- `SdlState()` without a name takes the name of its class attribute
- `start_timer()` accepts a timer class, and returns the timer
- `start_timer(timer, delay=...)` in seconds or as a `timedelta`, and `at=datetime`
- `SdlSystem(on_error=...)`, called when a signal handler raises an exception
- `SdlSystem.registry`, and `SdlRegistry.remove()`
- `SdlProcess.terminate()`
- `SdlBlock`, a process that owns everything created inside it. When it stops, they all
  stop too
- `SdlStoppedSignal`, sent to a parent that handles it when one of its children stops
- `SdlProcess.start_work()`, which runs something slow in the background and sends the
  result as a signal, and `stop_work()`
- `@on(state, signal, when=...)`, which runs a handler only if a condition holds. If no
  handler applies, the signal waits until one does
- `state_diagram(process_type)`, which describes a process class as a Mermaid diagram, and
  `@on(state, signal, to=...)` to declare the states a handler leads to
- `SdlSystem(on_trace=...)`, called with an `SdlTrace` for each signal, change of state,
  and process that starts or stops
- `@on(state, signal)` decorator, which makes `_init_state_machine()` optional
- `benchmarks/bench.py`, which measures messaging, timers, process lifecycle, latency,
  memory, and the cost of logging and tracing
- `SdlProcess.output()` accepts a process as well as a PID
- `SdlProcess.system`, the system a process belongs to
- Type checkers use PySDL's type hints (`py.typed`)
- `star`, `wait`, `on`, and `LogCategory` can be imported from `pysdl`

### Fixed
- `create(data=...)` works as documented for signals and timers. The parameter was
  named `_data`
- Sending one signal object to several processes no longer misroutes it
- Signal, timer, and process subclasses no longer share their parent's ID
- Saved signals are replayed once, with their original sender
- Timers with an absolute time wait until that time instead of firing immediately
- Stopping or restarting a timer cancels an expiry that is queued or saved but not
  handled
- A terminated process can no longer start timers
- A handler that awaits a cancelled task no longer ends `run()` (Python 3.11 and later)
- Calling `SdlSystem.stop()` again after the system has stopped no longer ends the next
  `run()`
- Singleton processes are now per system and can be recreated after being stopped
- Signals without a source are no longer dropped when debug logging is enabled
- Timers with different `appcorr` values are ordered correctly
- States with the same name are now equal
- `stop()` stops a process that has a catch-all `SdlStarSignal` handler but none for
  `SdlStoppingSignal`
- A singleton that is stopped and created again no longer receives signals queued for
  the old instance, and the old instance can no longer stop it
- Saved signals are handled before signals that arrived after them
- Overdue timers expire in the order they were due, not the order they were started
- Changing the system clock no longer affects timers started with a delay

### Removed
- The workflow that published to PyPI
- `start_timer(timer, msec)` and `start_timer_abs()`; use `delay=` and `at=`
- `SdlProcess.stop_process()`; use `terminate()`
- `SdlSystem.startTimer()` and `stopTimer()`; use `start_timer()` and `stop_timer()`
- `InvalidStateError`, `ProcessNotFoundError`, and `StateTransitionError`, which were
  never raised
- Internal methods from the public API: `SdlProcess.input()`, `lookup_transition()`, and
  `incr_instance()`; `SdlSystem.enqueue()`, `get_next_signal()`, and `expire()`;
  `SdlTimer.start()`, `expire()`, and `expired()`
- `SdlSystem.ready_list`, which was never read and grew with every signal

### Changed
- Messages are handled faster, and running timers no longer slow them down
- A busy system lets other asyncio tasks run about once per millisecond, instead of after
  every signal
- `@on` transitions are collected once per class, when its first process is created
- Creating a process is faster, and stopping one no longer takes longer in proportion to
  the number of names in the registry
- Expiring a timer no longer takes longer in proportion to the number of timers
- An idle system sleeps until there is work instead of checking every 10 ms, so timers
  expire closer to their time
- `SdlSystem.timer_map` is a read-only copy. Use `start_timer()` and `stop_timer()`
- Importing PySDL no longer configures Python logging. Call `SdlLogger.configure()` to
  see output below WARNING
- `SdlLogger.configure(level=...)` takes precedence over `SDL_LOG_LEVEL`
- Exceptions in signal handlers are logged as errors, with a traceback
- Processes without a handler for `SdlStartSignal` no longer cause a warning
- `system` is a required keyword argument when creating a process
- Names are removed from the registry when their process stops
- Building PySDL needs setuptools 77 or later
- `SdlRegistry` is no longer a singleton, and `get()` returns `None` for unknown names
- `SdlSystem.run()` no longer stops the asyncio event loop. Programs that use
  `loop.run_forever()` must switch to `asyncio.run(main())`, or they will not exit
- `SdlProcess.output()` sends a copy and leaves the original signal unchanged
- A handler registered for a signal class no longer matches its subclasses, which
  previously happened only if the parent's ID was assigned first
- `SdlProcess.stop()` stops a process that has no `SdlStoppingSignal` handler
- Registering a handler that is not defined with `async def` raises `ValidationError`
- Optimized CI cache configuration
- Removed temporary test scripts and improved .gitignore

## [1.0.0] - 2025-10-26

### Breaking Changes
- Refactored `SdlSystem` from static class to instance-based design
- All `SdlProcess.create()` and `__init__()` now require `system` parameter
- Processes must reference their system via `self._system` attribute instead of static methods
- All `SdlSystem.method()` static calls are now `system.method()` instance calls

### Added
- Instance-based SdlSystem design enabling multiple independent systems in the same process
- Star signal wildcard matching with 4-level priority system for flexible event handling
- System parameter requirement for proper isolation between SDL systems
- Comprehensive test suite with 242 tests achieving 84% code coverage
- Environment variable debugging capabilities in CI pipeline
- Enhanced logging format with improved trace capabilities

### Changed
- Eliminated global state in SdlSystem for better testability and isolation
- Updated all examples to use instance-based API
- `SdlRegistry.get()` now raises `KeyError` for missing keys when no default is provided
- Improved error handling and validation throughout the codebase

### Fixed
- Black formatting compliance in state_machine.py
- Claude Code CI job authentication and MCP server issues
- Registry behavior to be more Pythonic with proper exception handling

### Documentation
- Added log trace format enhancement design document
- Updated all documentation to reflect instance-based API
- Improved troubleshooting guide with common migration issues

### Migration
## [0.0.1] - Initial Release

### Added
- Core actor model implementation based on SDL (Specification and Description Language)
- Asynchronous signal routing with asyncio for efficient concurrent execution
- Finite state machine framework with clean state transition definitions
- Timer support with millisecond precision and multiple concurrent timers per process
- Process hierarchies with parent-child relationships and lifecycle management
- Singleton process support for service patterns
- Type-safe API with comprehensive type hints for Python 3.9+
- Configurable logging system with fine-grained control and minimal performance overhead
- Complete documentation suite including:
  - Architecture guide with design patterns and decisions
  - API reference with comprehensive examples
  - Getting started tutorial for beginners
  - Examples demonstrating all major features
  - Logging configuration guide
  - Troubleshooting guide
- Zero external dependencies (Python standard library only)
- Initial test coverage with pytest and pytest-asyncio

### Features
- Processes communicate exclusively through asynchronous signals
- State machines define complex behavior through clean transitions
- Parent-child process relationships with automatic lifecycle management
- Name-based process registry for singleton patterns
- Unique PID generation for process identification
- Event logging for debugging and monitoring
- Async/await native implementation leveraging Python's asyncio

---

## Release Notes

### Version 1.0.0 Highlights

This major release represents a significant architectural improvement, transitioning from a static class-based system to an instance-based design. This change:

- Enables running multiple independent SDL systems in the same Python process
- Eliminates global state, making the framework more testable and maintainable
- Provides better isolation between different system instances
- Follows modern Python best practices for library design

The migration from v0.0.1 requires updating code to create `SdlSystem` instances and pass them to processes. While this is a breaking change, it provides a cleaner, more flexible architecture that supports advanced use cases like running multiple systems concurrently or testing with isolated system instances.

### Version 0.0.1 Highlights

The initial release established the core framework with:

- A clean, type-safe implementation of the SDL actor model
- Comprehensive async/await support for concurrent execution
- Zero external dependencies for easy adoption
- Complete documentation and examples
- Strong foundation for building event-driven applications

---

[Unreleased]: https://github.com/shenning00/async_sdl_python/compare/v2.0.0...HEAD
[2.0.0]: https://github.com/shenning00/async_sdl_python/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/shenning00/async_sdl_python/compare/v0.0.1...v1.0.0
[0.0.1]: https://github.com/shenning00/async_sdl_python/releases/tag/v0.0.1
