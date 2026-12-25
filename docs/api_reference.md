# PySDL API Reference

Complete API documentation for PySDL with examples and usage patterns.

## Table of Contents

1. [Core Classes](#core-classes)
2. [SdlSystem](#sdlsystem)
3. [SdlProcess](#sdlprocess)
4. [SdlSingletonProcess](#sdlsingletonprocess)
5. [SdlBlock](#sdlblock)
6. [SdlSignal](#sdlsignal)
7. [SdlTimer](#sdltimer)
8. [SdlState](#sdlstate)
9. [SdlStateMachine](#sdlstatemachine)
10. [System Signals](#system-signals)
11. [SdlLogger](#sdllogger)
12. [SdlChildrenManager](#sdlchildrenmanager)
13. [Utilities](#utilities)

---

## Core Classes

The PySDL framework consists of these primary classes:

| Class | Purpose |
|-------|---------|
| `SdlSystem` | Central event loop and process registry |
| `SdlProcess` | Base class for all processes (actors) |
| `SdlSingletonProcess` | Base class for singleton processes |
| `SdlBlock` | Base class for processes that own what is created inside them |
| `SdlSignal` | Base class for all signals (messages) |
| `SdlTimer` | Timer signal for time-based events |
| `SdlState` | State representation for FSMs |
| `SdlStateMachine` | Finite state machine implementation |
| `SdlLogger` | Event and debug logging |
| `SdlChildrenManager` | Child process tracking and filtering |

---

## `run()`

```python
pysdl.run(process_type, config_data=None, *, on_error=None, on_trace=None) -> None
```

Create a system with one root process, and run it until a process calls `self.system.stop()`.

**Parameters:**
- `process_type`: Class of the root process
- `config_data`: Optional configuration data for the root process
- `on_error`: Called when a signal handler raises, as in [`SdlSystem`](#sdlsystem)
- `on_trace`: Called each time something happens, as in [Tracing](#tracing)

**Raises:**
- `RuntimeError`: If an asyncio event loop is already running. Create an `SdlSystem` and await its `run()` method instead

**Example:**
```python
pysdl.run(MyProcess, {"port": 8080})
```

---

## `state_diagram()`

```python
pysdl.state_diagram(process_type: Type[SdlProcess]) -> str
```

Describe the states of a process class as a [Mermaid](https://mermaid.js.org) diagram. GitHub draws it as a picture when it is in a Markdown code block marked `mermaid`. No process is created.

```python
class Gate(SdlProcess):
    locked = SdlState()
    unlocked = SdlState()

    @on(start, SdlStartSignal, to=locked)
    async def begin(self, _):
        await self.next_state(self.locked)

    @on(locked, Coin, to=unlocked)
    async def coin(self, _):
        await self.next_state(self.unlocked)

    @on(locked, Push)
    async def rattle(self, _):
        print("Insert a coin")

    @on(unlocked, Push, to=locked)
    async def push(self, _):
        await self.next_state(self.locked)

print(pysdl.state_diagram(Gate))
```

```mermaid
---
title: Gate
---
stateDiagram-v2
    state "start" as s_start
    state "locked" as s_locked
    state "unlocked" as s_unlocked
    [*] --> s_start
    s_start --> s_locked : SdlStartSignal
    s_locked --> s_unlocked : Coin
    s_locked : Push
    s_unlocked --> s_locked : Push
```

- Arrows come from `to=`. A handler without it is listed inside its state, because there is no telling which state it leads to
- Handlers for the star state start from a box called "any state"
- Conditions are shown in brackets. A named function is shown by its name, and a lambda as `[condition]`
- Handlers added in `_init_state_machine()` are not shown. If the class has that method, a comment in the text says so

Raises a `ValidationError` if `process_type` is not a process class, or has no handlers declared with `@on`.

---

## SdlSystem

The central system class managing the event loop, process registry, and signal routing.

**Instance-based design (v1.0.0+)**: SdlSystem is now instance-based, allowing multiple independent SDL systems in the same process.

### Instance Variables

```python
class SdlSystem:
    proc_map: Dict[str, SdlProcess]       # Process registry
    timer_map: Dict[str, List[SdlTimer]]  # Active timers (read-only copy)
    registry: SdlRegistry                 # Names of this system's processes
    on_error: Callable | None             # Called when a handler raises
    on_trace: Callable | None             # Called each time something happens
    _queue: asyncio.Queue[SdlSignal] | None  # Lazily initialized signal queue
    _stop: bool                            # Stop flag
```

### Constructor

```python
def __init__(self, *, on_error=None, on_trace=None)
```

Creates a new SDL system instance with empty registries.

**Parameters:**
- `on_error`: Optional function or coroutine function, called as `on_error(process, signal, exception)` when a signal handler raises. The error and its traceback are logged first. The system keeps running unless the hook stops it. If a handler awaits something that was cancelled, `exception` is an `SdlError` whose `__cause__` is the `CancelledError` (Python 3.11 and later; before that, `run()` ends)
- `on_trace`: Optional function, called with an [`SdlTrace`](#tracing) each time something happens

**Stop on the first error:**
```python
system = SdlSystem()
system.on_error = lambda process, signal, error: system.stop()
```

**Example:**
```python
system = SdlSystem()
```

### Tracing

Set `system.on_trace` to a function to follow what happens in a system, for example in a debugging tool. It is called with an `SdlTrace` for each signal, change of state, and process that starts or stops. Set it to `None` to stop. When it is not set, tracing costs next to nothing.

```python
last_signal = {}

def show(trace):
    if trace.event == "handled":
        last_signal[trace.process] = trace.signal
    elif trace.event == "state":
        cause = last_signal.get(trace.process)
        print(f"{trace.process}: {trace.old_state} -> {trace.state}",
              f"({cause.name()})" if cause else "")
    elif trace.event == "stopped":
        last_signal.pop(trace.process, None)

system.on_trace = show
```

| `event` | Meaning |
|---|---|
| `"created"` | A process was registered |
| `"sent"` | A signal was queued for a process. This includes timers that expire, and signals from the system |
| `"handled"` | A process is about to run its handler for a signal. Changes of state that the handler makes come after this |
| `"saved"` | A process keeps a signal for later, because of `save_signal()` or because no condition holds. It is not sent again, but handled, saved, or dropped when its turn comes |
| `"dropped"` | A signal will not be handled. Its destination does not exist or has stopped, no handler applies, or its timer or work was stopped |
| `"state"` | A process changed its state |
| `"stopped"` | A process was unregistered. Signals that it had saved are not reported again |

| Attribute | Meaning |
|---|---|
| `event` | What happened |
| `time` | When, in seconds on the clock of `time.monotonic()` |
| `process` | The process it happened to. For a signal that is the receiver, or `None` if there is no such process |
| `state` | The state that process is in now |
| `old_state` | The state it was in before. Only for `"state"` |
| `signal` | The signal, with its `src()`, `dst()`, and `data`. It is the same object in every event about it, so `"sent"` can be matched with `"handled"` |

- The function runs in the middle of things, so it should only take note and return quickly. It must not be `async`
- An error it raises is logged, and does not affect the system
- There is one function per system. To have several, set one that calls the others
- Keeping traces also keeps their processes and signals in memory

### Instance Methods

#### `register(process: Optional[SdlProcess]) -> bool`

Register a process with the system.

**Parameters:**
- `process`: Process instance to register

**Returns:**
- `True` if registered successfully, `False` if already registered

**Raises:**
- `ValidationError`: If process is None or has invalid PID

**Example:**
```python
# Usually called automatically by Process.create()
system = SdlSystem()
process = MyProcess(parent_pid, config_data, system=system)
system.register(process)
```

---

#### `unregister(process: Optional[SdlProcess]) -> bool`

Unregister a process and clean up its resources.

**Parameters:**
- `process`: Process instance to unregister

**Returns:**
- `True`, or `False` if another process with the same PID has taken its place

**Raises:**
- `ValidationError`: If process is None or has invalid PID

**Side Effects:**
- Removes process from `proc_map`
- Removes all timers for the process from `timer_map`
- Removes its names from `system.registry`

**Example:**
```python
# Usually called by process.terminate()
system.unregister(process)
```

---

#### `async output(signal: SdlSignal) -> bool`

Route a signal to its destination process.

**Parameters:**
- `signal`: Signal to route (must have destination set)

**Returns:**
- `True` if delivered successfully, `False` otherwise

**Raises:**
- `ValidationError`: If signal is None or has no destination
- `SignalDeliveryError`: If signal delivery to destination fails

**Side Effects:**
- Enqueues signal to process inbox

**Example:**
```python
# Usually called by process.output()
signal = MySignal.create()
signal.set_dst(target_pid)
signal.set_src(source_pid)
await system.output(signal)
```

---

#### `start_timer(timer: Optional[SdlTimer]) -> None`

Start a timer for a process.

**Parameters:**
- `timer`: Timer to start

**Raises:**
- `ValidationError`: If timer is None
- `TimerError`: If timer has no source PID

**Side Effects:**
- Stops timer if already running (prevents duplicates)
- Adds timer to `timer_map[pid]`

**Note:** Called by `SdlProcess.start_timer()`, which also sets the expiry time. Use that instead.

---

#### `stop_timer(timer: Optional[SdlTimer]) -> bool`

Stop a specific timer.

**Parameters:**
- `timer`: Timer to stop

**Returns:**
- `True` if timer was found and stopped, `False` otherwise

**Raises:**
- `ValidationError`: If timer is None

**Side Effects:**
- Removes timer from `timer_map[pid]`
- Deletes PID entry if no timers remain

**Example:**
```python
# Usually called by process.stop_timer()
system.stop_timer(timer)
```

---

#### `async run() -> bool`

Run the main event loop.

**Returns:**
- `True` once `stop()` is called. The asyncio event loop keeps running, and `run()` can be called again.

**Behavior:**
- Processes signals from queue
- Checks for timer expiries
- Yields to other asyncio tasks when idle, and about once per millisecond while busy
- Stops when `SdlSystem.stop()` is called

**Example:**
```python
async def main():
    system = SdlSystem()
    await MyProcess.create(None, None, system=system)
    await system.run()  # Runs until system.stop() is called

asyncio.run(main())
```

---

#### `stop() -> None`

Signal the system to stop.

**Side Effects:**
- Sets internal `_stop` flag. If called before the first `run()`, `run()` returns almost at once
- Has no effect if the system has already stopped
- `run()` returns on its next iteration; the asyncio event loop is not stopped

**Example:**
```python
# Called by a process to shut down the system
system.stop()

# Or from within a process:
self.system.stop()
```

---

## SdlProcess

Base class for all processes (actors).

### Constructor

```python
def __init__(self, parent_pid: Optional[str], config_data: Optional[Any] = None, *, system: SdlSystem)
```

**Parameters:**
- `parent_pid`: PID of parent process (or None for root processes)
- `config_data`: Optional configuration data
- `system`: SDL system instance (required, by keyword). Available afterwards as the read-only property `self.system`

**Note:** Use `await Process.create()` instead of calling `__init__` directly.

---

### Class Methods

#### `async create(parent_pid: Optional[str], config_data: Optional[Any] = None, *, system: SdlSystem) -> SdlProcess`

Factory method to create and register a process.

**Parameters:**
- `parent_pid`: PID of parent process
- `config_data`: Optional configuration data
- `system`: SDL system instance (required, by keyword)

**Returns:**
- Fully initialized and registered process instance

**Example:**
```python
class MyProcess(SdlProcess):
    def _init_state_machine(self):
        self._event(start, SdlStartSignal, self.start_handler)
        self._done()

    async def start_handler(self, signal):
        await self.next_state(SdlState("running"))

# Create system and process
system = SdlSystem()
process = await MyProcess.create(None, {"key": "value"}, system=system)
```

---

#### `name() -> str`

Get the class name.

**Returns:**
- Class name as string

**Example:**
```python
MyProcess.name()  # Returns: "MyProcess"
```

---

#### `id() -> int`

Get the unique class ID.

**Returns:**
- Unique integer ID for this class

**Example:**
```python
MyProcess.id()  # Returns: 1 (first class registered)
```

---

### Instance Methods

#### `pid() -> str`

Get the process ID.

**Returns:**
- PID in format `ClassName(id.instance)`

**Example:**
```python
process.pid()  # Returns: "MyProcess(1.1)" for the first instance
```

---

#### `current_state() -> SdlState`

Get the current state.

**Returns:**
- Current state object

**Example:**
```python
state = process.current_state()
print(state.name())  # "running"
```

---

#### `async next_state(state: SdlState) -> None`

Transition to a new state.

**Parameters:**
- `state`: New state to transition to

**Side Effects:**
- Updates current state
- Logs state transition
- Re-delivers saved signals, in the order they were saved, before any signal that is still waiting

**Example:**
```python
async def handler(self, signal):
    # Do work...
    await self.next_state(self.state_done)
```

---

#### `async spawn(process_type: Type[SdlProcess], config_data: Optional[Any] = None) -> SdlProcess`

Create a child of this process in the same system. Short for `process_type.create(self.pid(), config_data, system=self.system)`.

**Raises:**
- `ValidationError`: If `process_type` is not a process class

**Example:**
```python
worker = await self.spawn(WorkerProcess, {"queue": "mail"})
```

---

#### `async output(signal: SdlSignal, dst: str | SdlProcess) -> bool`

Send a signal to another process.

**Parameters:**
- `signal`: Signal to send
- `dst`: Destination process, or its PID

**Returns:**
- `True` if sent successfully, `False` otherwise

**Side Effects:**
- Sends a shallow copy of the signal, with source `self.pid()` and destination `dst`
- Leaves the original signal unchanged, so it can be sent to several processes

**Raises:**
- `ValidationError`: If signal is not an SdlSignal instance

**Example:**
```python
async def handler(self, signal):
    response = MySignal.create(data="response")
    await self.output(response, signal.src())
```

---

#### `start_timer(timer: SdlTimer | Type[SdlTimer], *, delay, at) -> SdlTimer`

Start a timer, restarting it if it is already running. Give exactly one of `delay` and `at`.

**Parameters:**
- `timer`: Timer instance, or a timer class to create one from
- `delay`: Time from now, in seconds (`float`) or as a `timedelta`. Not affected by changes to the system clock
- `at`: `datetime` at which the timer should expire. Without a timezone, it is in local time. A past time expires at once

**Returns:**
- The started timer, which can be passed to `stop_timer()`

**Side Effects:**
- Sets timer source/destination to `self.pid()`
- Registers timer with system

**Raises:**
- `ValidationError`: If timer is not an SdlTimer instance or class
- `TimerError`: If `delay` is negative, or not exactly one of `delay` and `at` is given

**Example:**
```python
from datetime import datetime, timedelta, timezone

class MyProcess(SdlProcess):
    class TimeoutTimer(SdlTimer):
        pass

    async def handler(self, signal):
        self.timeout = self.start_timer(self.TimeoutTimer, delay=1.5)

    async def nightly(self, signal):
        tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
        self.start_timer(self.TimeoutTimer, at=tomorrow)
```

---

#### `stop_timer(timer: SdlTimer) -> None`

Stop a running timer.

If it has expired but has not been handled, the expiry is cancelled, whether it is queued or saved with `save_signal()`.

**Parameters:**
- `timer`: Timer instance to stop

**Side Effects:**
- Removes timer from system timer map

**Raises:**
- `ValidationError`: If timer is not an SdlTimer instance

**Example:**
```python
# Stop a previously started timer
self.stop_timer(self.timeout_timer)
```

---

#### `start_work(work: Awaitable, reply: Type[SdlSignal]) -> SdlWork`

Run something slow in the background, and get the result as a signal.

A handler that awaits something slow keeps every process in the system waiting, even with `await`. `start_work()` returns at once, and all processes go on handling signals.

**Parameters:**
- `work`: What to run, usually a coroutine. For a function that blocks or computes for long, use `asyncio.to_thread(function, *args)`
- `reply`: Signal class that brings the result, as its `data`

**Returns:**
- The started work, for `stop_work()`

**Raises:**
- `ValidationError`: If `work` cannot be awaited, or `reply` is not a signal class

**Example:**
```python
class Loaded(SdlSignal):
    pass

class Viewer(SdlProcess):
    loading = SdlState()
    showing = SdlState()

    @on(start, Open)
    async def open(self, signal):
        self.start_work(asyncio.to_thread(signal.data.read_text), Loaded)
        await self.next_state(self.loading)

    @on(loading, Loaded)
    async def loaded(self, signal):
        self.text = signal.data
        await self.next_state(self.showing)

    @on(loading, SdlWorkFailedSignal)
    async def failed(self, signal):
        print(f"Could not open the file: {signal.error}")
        await self.next_state(start)
```

**Behavior:**
- If the work raises, the process gets [`SdlWorkFailedSignal`](#sdlworkfailedsignal) instead of the reply
- When the process stops, its work is cancelled. The same goes for everything inside a block that stops
- A thread cannot be interrupted. If the work is stopped, the function runs to its end and its result is dropped. The program does not exit until then
- A long computation in a thread still slows the others down, because Python threads take turns. For heavy computing, use `loop.run_in_executor()` with a `ProcessPoolExecutor` as the work
- Handlers run while the work is in progress. Give the work what it needs as arguments, and change the process in the handler for the reply

---

#### `stop_work(work: SdlWork) -> None`

Cancel background work. Its signal will not arrive, even if the work has finished and the signal is queued or saved. Does nothing if the signal has been handled.

**Example:**
```python
@on(star, SearchText)
async def search(self, signal):
    if self.lookup:
        self.stop_work(self.lookup)            # no results for the old text
    self.lookup = self.start_work(find(signal.data), Results)
```

---

#### `async stop() -> None`

Initiate process shutdown.

**Side Effects:**
- Sends `SdlStoppingSignal` to self
- If the process has no `SdlStoppingSignal` handler in any state, it is stopped when the signal is processed
- Otherwise, the handler must call `terminate()`
- A catch-all `SdlStarSignal` handler does not count, and does not receive this signal unless another state handles `SdlStoppingSignal` by name

**Example:**
```python
async def shutdown_handler(self, signal):
    await self.stop()
```

---

#### `terminate() -> None`

Immediately stop and unregister the process.

**Side Effects:**
- Unregisters process from system
- Stops all timers. Starting another has no effect except a warning
- Cancels all background work, in the same way
- Removes its names from the registry
- Sends `SdlStoppedSignal` to its parent, if the parent handles that
- Logs stop event

**Example:**
```python
async def stopping_handler(self, signal):
    self.terminate()
```

---

### Declaring Handlers

#### `@on(state, signal, *, when=None, to=())`

Mark an async method as the handler for a signal in a state.

- Stack it to handle several states or signals with one method
- `when` sets a [condition](#conditions), and `to` declares [target states](#target-states)
- A subclass that overrides the method keeps its transitions
- `_init_state_machine()` is not needed when every handler uses `@on`
- Transitions are collected when the first process of a class is created. `@on` methods added to the class later are ignored

**Raises:**
- `ValidationError`: If `state` is not an `SdlState` or `signal` is not an `SdlSignal` subclass, or if `when` is not a function or is `async`

**Example:**
```python
from pysdl import SdlProcess, SdlStartSignal, SdlState, on, start

class Player(SdlProcess):
    waiting = SdlState("waiting")

    @on(start, SdlStartSignal)
    async def begin(self, signal):
        await self.next_state(self.waiting)

    @on(waiting, PingSignal)
    async def reply(self, signal):
        await self.output(PongSignal.create(), signal.src())
```

---

#### Conditions

`@on(state, signal, when=condition)` uses the handler only if the condition holds. The condition is a function that gets the process and the signal:

```python
class Button(SdlProcess):
    idle = SdlState()
    pressed = SdlState()
    enabled = True

    @on(idle, Press, when=lambda self, signal: self.enabled, to=pressed)
    async def press(self, signal):
        await self.next_state(self.pressed)
```

- It is checked when the signal's turn comes, not when it is sent
- Handlers for the same state and signal are tried in the order they are defined. The one without a condition comes last, whatever its place, and serves as the "otherwise"
- If none applies, the signal goes on to a handler for the star state or star signal, in the usual order of priority
- **If no star handler takes it either, the signal waits**, as with enabling conditions in the SDL standard. The conditions are checked again each time the process has handled another signal, and when its state changes. Signals that can then be handled go before those still in the queue, in the order they arrived
- Other changes are not noticed by themselves, such as another process setting an attribute, or time passing. Send the process a signal to have it check
- If the state changes to one with no handler for the signal, it is dropped with a warning, like any other
- Handlers of a subclass are tried before those it inherits. One without a condition replaces all of the inherited ones for that state and signal
- A condition should not change anything, and cannot be `async`. If it raises, that is reported like an error in the handler
- `_event(state, signal, handler, when=condition)` does the same. There the condition only gets the signal

In the example, a press while the button is disabled takes effect as soon as it is enabled. To drop the signal instead, add a handler without a condition that does nothing:

```python
    @on(idle, Press)
    async def ignore(self, signal):
        pass                                   # not enabled
```

If the only handler for `SdlStoppingSignal` has a condition, the process does not stop until it holds.

#### Target States

`@on(state, signal, to=target)` declares the state the handler changes to, or several: `to=(won, lost)`. It is only used for [`state_diagram()`](#state_diagram). The handler still has to call `next_state()`, and nothing checks that the two agree.

---

### Protected Methods (For Subclasses)

#### `_init_state_machine() -> None`

Override this to define the FSM, unless all handlers are declared with [`@on`](#onstate-signal). Transitions added here replace `@on` transitions for the same state and signal.

**Example:**
```python
def _init_state_machine(self):
    self._event(start, SdlStartSignal, self.start_handler)
    self._event(self.state_run, MySignal, self.run_handler)
    self._done()
```

---

#### `_event(state: SdlState, signal: Type[SdlSignal], handler: Callable) -> SdlProcess`

Register a state transition handler.

**Parameters:**
- `state`: State in which this handler is active
- `signal`: Signal type that triggers the handler
- `handler`: Async function to call
- `when`: Condition that gets the signal (optional, by keyword). See [Conditions](#conditions)

**Returns:**
- Self (for method chaining)

**Raises:**
- `ValidationError`: If the handler is not defined with `async def`

**Example:**
```python
self._event(start, SdlStartSignal, self.start_handler)
```

---

#### `_done() -> None`

Finalize state machine definition.

**Example:**
```python
def _init_state_machine(self):
    # ... register events ...
    self._done()
```

---

## SdlSingletonProcess

Base class for singleton processes (only one instance can exist in each system).

### Class Methods

#### `async create(parent_pid: Optional[str], config_data: Optional[Any] = None, *, system: SdlSystem) -> SdlSingletonProcess`

Create or return existing singleton instance.

**Parameters:**
- `parent_pid`: PID of parent process
- `config_data`: Optional configuration data
- `system`: SDL system instance (required, by keyword)

**Returns:**
- The singleton instance

**Behavior:**
- First call for a system: Creates new instance
- Subsequent calls: Returns that system's existing instance
- After the instance is stopped: Creates a new one

**Example:**
```python
class DatabaseManager(SdlSingletonProcess):
    def _init_state_machine(self):
        self._event(start, SdlStartSignal, self.start_handler)
        self._done()

system = SdlSystem()

# First call creates instance
db1 = await DatabaseManager.create(None, None, system=system)

# Second call returns same instance
db2 = await DatabaseManager.create(None, None, system=system)

assert db1.pid() == db2.pid()  # Same instance!
```

---

#### `single_pid() -> str`

Get the PID of the singleton instance.

**Returns:**
- PID in format `ClassName(id.0)`

**Example:**
```python
DatabaseManager.single_pid()  # "DatabaseManager(5.0)"
```

---

## SdlBlock

Base class for blocks. A block is a process that owns everything created inside it: when the block stops, everything inside stops too. Other processes only need to know about the block, not what is in it.

It is a subclass of `SdlProcess`, with states and handlers of its own, and everything on `SdlProcess` works the same way except as described here.

```python
class Dialog(SdlBlock):
    asking = SdlState()

    @on(start, SdlStartSignal)
    async def begin(self, _):
        await self.spawn(Button, "Keep")       # owned by this block
        await self.spawn(Button, "Discard")
        await self.next_state(self.asking)

    @on(asking, Clicked)
    async def clicked(self, signal):
        await self.output(Answer.create(signal.data), self.get_parent())
        self.terminate()                       # both buttons stop too
```

### What a Block Owns

- The processes it creates, the processes those create, and so on
- A block inside a block belongs to the outer one, and owns its own contents
- Ownership is decided by the parent when a process is created. It lasts until the process stops, even if its parent stops first or `set_parent()` is called
- A singleton belongs to the block it was first created in, if any
- `create(None, system=...)` creates a process with no parent, so no block owns it. Use `spawn()` inside a block

Ordinary processes do not own their children, which keep running when their parent stops.

The boundary is a convention. A process that knows the PID of one inside a block can still send signals to it.

### Stopping a Block

| | Contents | Block |
|---|---|---|
| `terminate()` | Terminated immediately, without a `SdlStoppingSignal` | Terminated immediately |
| `await stop()` | Asked to stop with `SdlStoppingSignal`, so that they can clean up | Handles signals as usual until its contents are gone, and then gets its own `SdlStoppingSignal` |

After a block has stopped, `spawn()` raises a `ValidationError` in the block and in the processes that were inside it. It does the same in a process that stopped while its block is still running.

### Class Attributes

#### `stop_timeout: float | None = 5.0`

Seconds that `stop()` gives the contents to stop. Those that are left are then terminated, with a warning in the log. `None` waits for as long as it takes. If blocks are nested, the limit of the one that was stopped covers everything inside it.

```python
class Downloads(SdlBlock):
    stop_timeout = 30
```

---

## SdlSignal

Base class for all signals (messages).

### Constructor

```python
def __init__(self, data: Optional[Any] = None)
```

**Parameters:**
- `data`: Optional data payload

**Note:** Use `Signal.create()` instead of calling `__init__` directly.

---

### Class Methods

#### `id() -> int`

Get the unique signal type ID.

**Returns:**
- Unique integer ID for this signal class

**Example:**
```python
class MySignal(SdlSignal):
    pass

MySignal.id()  # Returns: 10 (example)
```

---

#### `create(data: Optional[Any] = None) -> SdlSignal`

Factory method to create a signal instance.

**Parameters:**
- `data`: Optional data payload

**Returns:**
- Signal instance with ID set

**Example:**
```python
signal = MySignal.create(data={"key": "value"})
```

---

### Instance Methods

#### `name() -> str`

Get the signal name.

**Returns:**
- Signal class name

**Example:**
```python
signal.name()  # "MySignal"
```

---

#### `src() -> Optional[str]`

Get the source PID.

**Returns:**
- Source PID or None if not set

**Example:**
```python
async def handler(self, signal):
    sender = signal.src()  # Who sent this?
```

---

#### `set_src(_src: str) -> None`

Set the source PID.

**Parameters:**
- `_src`: Source PID

**Example:**
```python
signal.set_src("MyProcess(1.2)")
```

---

#### `dst() -> Optional[str]`

Get the destination PID.

**Returns:**
- Destination PID or None if not set

**Example:**
```python
destination = signal.dst()
```

---

#### `set_dst(_dst: str) -> None`

Set the destination PID.

**Parameters:**
- `_dst`: Destination PID

**Example:**
```python
signal.set_dst("MyProcess(1.1)")
```

---

#### `dumpdata() -> Optional[str]`

Get a human-readable representation of the signal data.

**Returns:**
- String representation or None

**Note:** Override in subclasses to customize.

**Example:**
```python
class MySignal(SdlSignal):
    def dumpdata(self):
        return f"MyData: {self.data}"
```

---

## SdlTimer

Timer signal delivered to the process that started it. Start and stop timers with [`SdlProcess.start_timer()`](#start_timertimer-sdltimer--typesdltimer--delay-at---sdltimer) and `SdlProcess.stop_timer()`.

**Inherits from:** `SdlSignal`

### Instance Methods

#### `appcorr() -> int`

Get the application correlation value.

**Returns:**
- Integer correlation value

**Usage:** Distinguish between multiple instances of the same timer type.

**Example:**
```python
timer.set_appcorr(42)
correlation = timer.appcorr()
```

---

#### `set_appcorr(_appcorr: int) -> None`

Set the application correlation value.

**Parameters:**
- `_appcorr`: Correlation value

**Example:**
```python
timer = MyTimer.create()
timer.set_appcorr(user_id)  # Track which user this timer is for
```

---

## SdlState

Represents a state in a finite state machine.

### Constructor

```python
def __init__(self, name: Optional[str] = None)
```

**Parameters:**
- `name`: State name. If left out, the state takes the name of the class attribute it is assigned to

**Example:**
```python
class Door(SdlProcess):
    closed = SdlState()             # Named "closed"
    opened = SdlState("wide open")
```

States created anywhere else, such as in a function or a dictionary, need a name. Using one without raises `ValidationError`.

---

### Instance Methods

#### `name() -> str`

Get the state name.

**Returns:**
- State name

**Example:**
```python
state.name()  # "idle"
```

---

### Pre-defined States

```python
from pysdl.state import start, wait, star

# start: Initial state for all processes
# wait: Generic waiting state
# star: Wildcard state matching any state
```

### Star State (`star`)

**Module**: `pysdl.state`

The `star` wildcard state matches any state. Use it to register handlers that should work regardless of the current state.

**Example:**
```python
from pysdl.state import star

# Handle emergency from any state
self._event(star, EmergencyStopSignal, self.emergency_stop)
```

---

## SdlStateMachine

Finite state machine implementation.

**Note:** Typically used internally by `SdlProcess`. Users rarely interact directly.

### Instance Methods

#### `state(state: SdlState) -> SdlStateMachine`

Set the current state for registration.

**Parameters:**
- `state`: State to register

**Returns:**
- Self (for method chaining)

**Raises:**
- `ValidationError`: If state is not an SdlState instance

---

#### `event(event: Type[SdlSignal]) -> SdlStateMachine`

Set the current event (signal type) for registration.

**Parameters:**
- `event`: Signal class

**Returns:**
- Self (for method chaining)

**Raises:**
- `ValidationError`: If event is not a SdlSignal subclass

---

#### `handler(handle: Callable, *, when: Optional[Callable] = None) -> SdlStateMachine`

Register handler for current state/event.

**Parameters:**
- `handle`: Async handler function
- `when`: Condition that gets the signal. A handler with a condition is added to the others, and tried first

**Returns:**
- Self (for method chaining)

**Raises:**
- `ValidationError`: If handler is not callable, or if state or event not set

---

#### `done() -> bool`

Finalize FSM definition.

**Returns:**
- `True`

---

#### `find(state: SdlState, event: int, signal: Optional[SdlSignal] = None) -> Optional[Callable]`

Find a handler for a state/event combination using priority-based wildcard matching.

**Priority Matching** (highest to lowest):
1. **Exact match**: Specific state + specific signal
2. **Star state**: `star` + specific signal (handle signal from any state)
3. **Star signal**: Specific state + `SdlStarSignal` (handle any signal in state)
4. **Double star**: `star` + `SdlStarSignal` (catch-all)

**Parameters:**
- `state`: The current state to match
- `event`: The signal ID to match
- `signal`: The signal to check conditions with

**Returns:**
- Handler function if found, `None` otherwise

**Raises:**
- `ValidationError`: If state or event is None

**Example:**
```python
# Exact match (Priority 1)
handler = fsm.find(state_running, WorkSignal.id())

# Star state match (Priority 2)
handler = fsm.find(star, EmergencySignal.id())  # If star handler registered

# Star signal match (Priority 3)
handler = fsm.find(state_init, unknown_signal.id())  # If star signal handler registered

# Double star match (Priority 4)
handler = fsm.find(state_any, unknown_signal.id())  # If double star handler registered
```

---

## System Signals

Built-in signals for process lifecycle management.

### SdlStartSignal

Sent to a process immediately after registration.

**Purpose:** Trigger initial behavior

**Example:**
```python
def _init_state_machine(self):
    self._event(start, SdlStartSignal, self.start_handler)
    self._done()

async def start_handler(self, signal):
    # Initialize process
    await self.next_state(self.state_running)
```

---

### SdlStoppingSignal

Sent to a process when `await self.stop()` is called.

**Purpose:** Allow graceful shutdown

**Example:**
```python
def _init_state_machine(self):
    self._event(self.state_running, SdlStoppingSignal, self.stopping_handler)
    self._done()

async def stopping_handler(self, signal):
    # Clean up resources
    self.terminate()
```

---

### SdlStoppedSignal

**Module**: `pysdl.system_signals`

Sent to the parent of a process or block that has stopped. `signal.src()` is the PID of the one that stopped.

- It is sent for `stop()` and `terminate()` alike, and arrives after everything the child sent before it stopped
- Only a parent that handles it by name in at least one state gets it. A catch-all `SdlStarSignal` handler does not count
- Only the parent gets it. A process outside a block hears about the block it created, not about what was inside
- A block that is being stopped with `stop()` does not get it for the contents it asked to stop. It gets its own `SdlStoppingSignal` when they are all gone

**Example:**
```python
class Window(SdlProcess):
    dialog = None

    @on(start, Open)
    async def open(self, signal):
        self.dialog = await self.spawn(Dialog)

    @on(star, SdlStoppedSignal)
    async def child_stopped(self, signal):
        if self.dialog and signal.src() == self.dialog.pid():
            self.dialog = None                 # do not send it anything more
```

---

### SdlWorkFailedSignal

**Module**: `pysdl.system_signals`

Sent to a process when work it started with `start_work()` raises an exception.

- `signal.error`: The exception
- `signal.reply`: The signal class that would have brought the result

If the process does not handle it, the error is treated like one raised by a signal handler: it is logged, and passed to the system's `on_error` hook. A catch-all `SdlStarSignal` handler only gets it if some state handles it by name.

---

### SdlStarSignal

**Module**: `pysdl.system_signals`

The star signal wildcard matches any signal type. Use it to register handlers that should catch all signals in a specific state.

**Example:**
```python
from pysdl.system_signals import SdlStarSignal

# Buffer all signals while initializing
self._event(self.state_init, SdlStarSignal, self.buffer_signal)

# Ultimate catch-all (with star state)
self._event(star, SdlStarSignal, self.log_everything)
```

---

## SdlLogger

Event and debug logging.

### Static Methods

#### `configure(level: Optional[str] = None, categories: Optional[Dict[str, bool]] = None, reset: bool = False) -> None`

Configure the logger with desired settings.

**Parameters:**
- `level`: Log level as string (DEBUG, INFO, WARNING, ERROR, CRITICAL). If None, uses current level or environment variable SDL_LOG_LEVEL
- `categories`: Dictionary mapping category names to enabled status. Category names: "signals", "states", "processes", "timers", "system", "application". If None, all categories remain at current settings
- `reset`: If True, reset to default configuration before applying settings

Only warnings and errors are shown until this is called or an `SDL_LOG_*` environment variable is set. Messages go to the handlers of Python's `logging` module, or to stdout if there are none, so set up application logging first. Arguments take precedence over the environment variables.

**Example:**
```python
# Set log level to INFO and enable only signal and state logging
SdlLogger.configure(
    level="INFO",
    categories={"signals": True, "states": True, "processes": False}
)

# Disable all logging by setting high threshold
SdlLogger.configure(level="CRITICAL")

# Reset to defaults
SdlLogger.configure(reset=True)
```

**Environment Variables:**
- `SDL_LOG_LEVEL`: Set log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
- `SDL_LOG_CATEGORIES`: Comma-separated list of categories to enable (e.g., "signals,states"). If set, unlisted categories are disabled

---

#### `debug(message: str) -> None`

Log a debug message.

**Parameters:**
- `message`: Debug message to log

**Example:**
```python
SdlLogger.debug("Processing signal queue")
```

---

#### `info(message: str) -> None`

Log an informational message.

**Parameters:**
- `message`: Message to log

**Example:**
```python
SdlLogger.info("System starting up")
```

---

#### `warning(message: str) -> None`

Log a warning message.

**Parameters:**
- `message`: Warning message

**Example:**
```python
SdlLogger.warning("No handler found for signal")
```

---

#### `error(message: str, exc: Optional[BaseException] = None) -> None`

Log an error message.

**Parameters:**
- `message`: Error message to log

**Example:**
```python
SdlLogger.error("Failed to process signal")
```

---

#### `app(process: SdlProcess, message: str) -> None`

Log an application-level message for a process.

**Parameters:**
- `process`: The process logging the message
- `message`: Application message to log

**Example:**
```python
SdlLogger.app(self, "Work item processed successfully")
```

---

#### `event(event_type: str, process: SdlProcess, dst: str, src: str) -> None`

Log a process event.

**Parameters:**
- `event_type`: Type of event
- `process`: Process instance
- `dst`: Destination PID
- `src`: Source PID

**Example:**
```python
SdlLogger.event("Created", process, process.pid(), parent_pid)
```

---

#### `signal(event_type: str, signal: SdlSignal, process: SdlProcess) -> None`

Log a signal event.

**Parameters:**
- `event_type`: Event type ("SdlSig", "SdlSig-NA")
- `signal`: Signal instance
- `process`: Target process

**Example:**
```python
SdlLogger.signal("SdlSig", signal, process)
```

---

#### `state(process: SdlProcess, old_state: SdlState, new_state: SdlState) -> None`

Log a state transition.

**Parameters:**
- `process`: Process instance
- `old_state`: Previous state
- `new_state`: New state

**Example:**
```python
SdlLogger.state(self, self._state, new_state)
```

---

#### `create(process: SdlProcess, parent_pid: Optional[str]) -> None`

Log process creation.

**Parameters:**
- `process`: Created process
- `parent_pid`: Parent PID or None

**Example:**
```python
SdlLogger.create(process, parent_pid)
```

---

## SdlChildrenManager

Manage child processes with metadata and filtering.

### Constructor

```python
def __init__(self)
```

**Example:**
```python
class ParentProcess(SdlProcess):
    def __init__(self, parent_pid, config_data=None, *, system):
        super().__init__(parent_pid, config_data, system=system)
        self.children = SdlChildrenManager()
```

---

### Instance Methods

#### `register(child_process: SdlProcess, **kwargs: Any) -> SdlProcess`

Register a child process with optional metadata. The child is added to the end of the list.

**Parameters:**
- `child_process`: Child process instance
- `**kwargs`: Arbitrary key-value metadata

**Returns:**
- The child process (for convenience)

**Example:**
```python
child = await self.spawn(WorkerProcess)
self.children.register(child, role="worker", priority=1)
```

---

#### `add_to_front(child_process: SdlProcess, **kwargs: Any) -> None`

Register a child process at the front of the list with optional metadata.

**Parameters:**
- `child_process`: Child process instance
- `**kwargs`: Arbitrary key-value metadata

**Example:**
```python
child = await self.spawn(WorkerProcess)
self.children.add_to_front(child, role="priority_worker", priority=10)
```

---

#### `get_child_list() -> List[Dict[str, Any]]`

Get all children.

**Returns:**
- List of child dictionaries with keys: `process`, `pid`, `keys`

**Example:**
```python
for child in self.children.get_child_list():
    print(child["pid"], child["keys"])
```

---

#### `get_first_child_with_keys(**kwargs: Any) -> Optional[Dict[str, Any]]`

Find first child matching all specified key-value pairs.

**Parameters:**
- `**kwargs`: Key-value pairs to match

**Returns:**
- Child dictionary or None

**Example:**
```python
child = self.children.get_first_child_with_keys(role="worker")
if child:
    await self.output(signal, child["pid"])
```

---

#### `get_child_list_with_keys(**kwargs: Any) -> List[Dict[str, Any]]`

Find all children matching specified key-value pairs.

**Parameters:**
- `**kwargs`: Key-value pairs to match

**Returns:**
- List of matching child dictionaries

**Example:**
```python
workers = self.children.get_child_list_with_keys(role="worker")
for worker in workers:
    await self.output(WorkSignal.create(), worker["pid"])
```

---

#### `get_by_pid(pid: str) -> Optional[Dict[str, Any]]`

Find child by PID.

**Parameters:**
- `pid`: Process ID

**Returns:**
- Child dictionary or None

**Example:**
```python
child = self.children.get_by_pid("WorkerProcess(2.1)")
```

---

#### `set_keys_by_pid(pid: str, **kwargs: Any) -> bool`

Update metadata for a child.

**Parameters:**
- `pid`: Process ID
- `**kwargs`: Key-value pairs to update

**Returns:**
- `True` if child found and updated, `False` otherwise

**Example:**
```python
self.children.set_keys_by_pid(child_pid, status="busy")
```

---

#### `get_keys_by_pid(pid: str) -> Optional[Dict[str, Any]]`

Get metadata for a child by PID.

**Parameters:**
- `pid`: Process ID

**Returns:**
- Dictionary of metadata key-value pairs, or None if child not found

**Example:**
```python
keys = self.children.get_keys_by_pid(child_pid)
if keys and keys.get("status") == "idle":
    # Assign work to idle child
    pass
```

---

#### `unregister_by_keys(**kwargs: Any) -> None`

Remove first child matching keys.

**Parameters:**
- `**kwargs`: Key-value pairs to match

**Example:**
```python
self.children.unregister_by_keys(status="completed")
```

---

#### `get_count() -> int`

Get number of children.

**Returns:**
- Child count

**Example:**
```python
if self.children.get_count() < 10:
    # Spawn more children
    pass
```

---

## Utilities

### SdlIdGenerator

Generates unique integer IDs.

#### `next() -> int`

Get the next unique ID.

**Returns:**
- Unique integer

**Example:**
```python
from pysdl.id_generator import SdlIdGenerator

unique_id = SdlIdGenerator.next()
```

---

### SdlRegistry

Looks up values, usually PIDs, by name. Each system has its own registry: `system.registry`, or `self.system.registry` inside a process.

```python
# Register a service
self.system.registry.add("database", self.pid())

# Look it up from another process
db_pid = self.system.registry.get("database")
if db_pid is not None:
    await self.output(query, db_pid)
```

#### `add(key: str, value: Any) -> None`

Add a value under a name, replacing any existing one.

#### `get(key: str) -> Any | None`

Look up a name. Returns `None` if it is not registered.

#### `remove(key: str) -> bool`

Remove a name. Returns `True` if it was registered.

When a process stops, every name for its PID is removed. A service that is created again must add its name again, usually in its start handler.

---

## Complete Example

Here's a complete example demonstrating the API:

```python
import asyncio
from pysdl import (
    SdlProcess, SdlSignal, SdlState, SdlTimer,
    SdlSystem, SdlStartSignal, SdlStoppingSignal,
    star, start, SdlLogger
)


class WorkRequest(SdlSignal):
    """Request to perform work."""
    def dumpdata(self):
        return f"Work: {self.data}"


class WorkResponse(SdlSignal):
    """Response after work completed."""
    pass


class WorkerProcess(SdlProcess):
    """Worker process that handles work requests."""

    class WorkTimer(SdlTimer):
        """Simulates the time that work takes."""
        pass

    class TimeoutTimer(SdlTimer):
        """Timeout for work completion."""
        pass

    state_idle = SdlState("idle")
    state_working = SdlState("working")

    async def start_handler(self, signal):
        """Initialize worker."""
        SdlLogger.info(f"Worker {self.pid()} ready")
        await self.next_state(self.state_idle)

    async def idle_work_request(self, signal):
        """Handle work request."""
        SdlLogger.info(f"Worker {self.pid()} processing work")

        self.requester = signal.src()

        # Start the work, and a timeout in case it takes too long
        self.start_timer(self.WorkTimer, delay=1)
        self.timeout = self.start_timer(self.TimeoutTimer, delay=5)
        await self.next_state(self.state_working)

    async def working_done(self, signal):
        """Work is finished, send response."""
        self.stop_timer(self.timeout)
        await self.output(WorkResponse.create(), self.requester)
        await self.next_state(self.state_idle)

    async def working_timeout(self, signal):
        """Handle timeout."""
        SdlLogger.warning(f"Worker {self.pid()} timed out")
        await self.next_state(self.state_idle)

    async def stopping_handler(self, signal):
        """Handle shutdown."""
        SdlLogger.info(f"Worker {self.pid()} stopping")
        self.terminate()

    def _init_state_machine(self):
        """Define state machine."""
        self._event(start, SdlStartSignal, self.start_handler)
        self._event(self.state_idle, WorkRequest, self.idle_work_request)
        self._event(self.state_working, self.WorkTimer, self.working_done)
        self._event(self.state_working, self.TimeoutTimer, self.working_timeout)
        self._event(star, SdlStoppingSignal, self.stopping_handler)
        self._done()


class ManagerProcess(SdlProcess):
    """Manager that creates workers and assigns work."""

    async def start_handler(self, signal):
        """Create workers."""
        self.worker1 = await self.spawn(WorkerProcess)
        self.worker2 = await self.spawn(WorkerProcess)

        # Send work request
        work = WorkRequest.create(data="Build widget")
        await self.output(work, self.worker1.pid())

    async def work_response(self, signal):
        """Stop the workers, and then this process."""
        SdlLogger.info(f"Work completed by {signal.src()}")
        await self.worker1.stop()
        await self.worker2.stop()
        await self.stop()

    async def stopping_handler(self, signal):
        """Stop the system. The workers have stopped by now."""
        self.terminate()
        self.system.stop()

    def _init_state_machine(self):
        """Define state machine."""
        self._event(start, SdlStartSignal, self.start_handler)
        self._event(start, WorkResponse, self.work_response)
        self._event(start, SdlStoppingSignal, self.stopping_handler)
        self._done()


async def main():
    """Entry point."""
    SdlLogger.configure()  # Show PySDL's log output

    # Create system instance
    system = SdlSystem()

    # Create manager process
    await ManagerProcess.create(None, system=system)

    # Run the system
    await system.run()


if __name__ == "__main__":
    asyncio.run(main())
```

---

## Summary

This API reference covers all public classes and methods in PySDL. For more information:

- **Architecture**: See [architecture.md](architecture.md)
- **Tutorial**: See [getting_started.md](getting_started.md)
- **Examples**: See [examples.md](examples.md)
- **Troubleshooting**: See [troubleshooting.md](troubleshooting.md)
