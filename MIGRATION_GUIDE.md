# Migrating from 1.0 to 2.0

## Must change

### Programs that use `loop.run_forever()`

`system.run()` returns when the system stops, but no longer stops the asyncio event loop. Without this change, your program will not exit.

```python
# Before
loop = asyncio.new_event_loop()
loop.create_task(main())
loop.run_forever()

# After
asyncio.run(main())
```

### Passing `system`

`system` must be passed by keyword, including to `super().__init__()`.

```python
# Before
def __init__(self, parent_pid, config_data=None, system=None):
    super().__init__(parent_pid, config_data, system)

# After
def __init__(self, parent_pid, config_data=None, *, system):
    super().__init__(parent_pid, config_data, system=system)
```

### Logging

Importing PySDL no longer turns on logging, so only warnings and errors are shown. To see everything, as before:

```python
SdlLogger.configure()
```

If you use `logging.basicConfig()`, call it before `SdlLogger.configure()`.

### Registry

Each system has its own registry. `SdlRegistry()` now creates a separate, empty one.

```python
# Before
SdlRegistry().add("database", self.pid())

# After
self.system.registry.add("database", self.pid())
```

`get()` returns `None` for an unknown name instead of raising `KeyError`.

Names for a process are removed when it stops. A singleton that is created again must add its name again.

### `self.system`

This is now a read-only property of every process. If your class sets `self.system` itself, remove that line. If it uses the name for something else, rename it.

### Timers

Delays are now in **seconds**, and must be passed by keyword.

| 1.0 | 2.0 |
|---|---|
| `self.start_timer(timer, 1500)` | `self.start_timer(timer, delay=1.5)` |
| `self.start_timer_abs(timer, seconds)` | `self.start_timer(timer, at=datetime.fromtimestamp(seconds))` |
| `system.startTimer()`, `system.stopTimer()` | `system.start_timer()`, `system.stop_timer()` |

`system.timer_map` is now a read-only copy. Changing it has no effect on the running timers.

### Stopping a process

`stop_process()` is now `terminate()`. If you override `stop_process()`, rename your method too: PySDL no longer calls it, and there is no error to warn you.

### Removed names

| Removed | Use instead |
|---|---|
| `process.input(signal)` | `process.output(signal, destination)`, or `system.output(signal)` after `signal.set_dst(pid)` |
| `SdlSystem.enqueue()` | `system.output(signal)` |
| `InvalidStateError`, `ProcessNotFoundError`, `StateTransitionError` | Nothing. They were never raised |
| `SdlSystem.ready_list` | Nothing. It had no effect |
| `lookup_transition()`, `incr_instance()`, `get_next_signal()`, `expire()`, and `SdlTimer.start()`, `expire()`, `expired()` | Nothing. They are internal |

## Check your code for these

- **Handlers must use `async def`.** Others are rejected when registered.
- **`output()` sends a copy.** The original signal's `src()` and `dst()` are left unchanged.
- **Handlers no longer match subclasses of their signal.** Register each signal class, or use `SdlStarSignal`.
- **`stop()` stops a process that has no `SdlStoppingSignal` handler.** Before, it had no effect. A catch-all `SdlStarSignal` handler does not count, so if yours cleans up when the process stops, handle `SdlStoppingSignal` by name.
- **Stopping or restarting a timer cancels an expiry saved with `save_signal()`.** A handler that restarts a repeating timer and saves each expiry keeps only the last one.
- **Saved signals are handled before waiting ones.** Before, they went to the back of the queue.
- **States with the same name are equal.**
- **Signals and timers take `data`, not `_data`,** as a keyword argument.

## Shorter ways

These are optional. The longer forms still work.

| Longer | Shorter |
|---|---|
| `Worker.create(self.pid(), config, system=self._system)` | `self.spawn(Worker, config)` |
| `main()` with `SdlSystem()`, `create()`, `run()`, and `asyncio.run()` | `pysdl.run(Worker)` |
| `idle = SdlState("idle")` in a class | `idle = SdlState()` |
| `self.start_timer(Timeout.create(), delay=5)` | `self.start_timer(Timeout, delay=5)` |
| `_init_state_machine()` with `_event()` | `@on(state, signal)` on each handler |
