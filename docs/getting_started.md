# Getting Started with PySDL

This tutorial will teach you PySDL step-by-step by building progressively complex examples.

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Installation](#installation)
3. [Your First Process](#your-first-process)
4. [Sending Signals](#sending-signals)
5. [State Transitions](#state-transitions)
6. [Using Timers](#using-timers)
7. [Process Hierarchies](#process-hierarchies)
8. [More Control](#more-control)
9. [Star Wildcard Matching](#star-wildcard-matching)
10. [Common Patterns](#common-patterns)
11. [Troubleshooting Tips](#troubleshooting-tips)
12. [Next Steps](#next-steps)

---

## Prerequisites

Before you begin with PySDL, ensure you have:

- **Python 3.9 or higher**: PySDL requires Python 3.9+ for modern type hinting and async features
- **Virtual environment**: Recommended to isolate dependencies
  ```bash
  python3 -m venv venv
  source venv/bin/activate  # On Windows: venv\Scripts\activate
  ```
- **Basic async/await knowledge**: Familiarity with Python's asyncio is helpful but not required

---

## Installation

### Option 1: From Source (Recommended for Development)

```bash
# Clone the repository
git clone https://github.com/shenning00/async_sdl_python.git
cd async_sdl_python

# Install in editable mode
pip install -e .

# Or set PYTHONPATH
export PYTHONPATH=/path/to/async_sdl_python:$PYTHONPATH
```

### Option 2: Using pip

```bash
pip install git+https://github.com/shenning00/async_sdl_python.git
```

This project is not on PyPI. The package named `pysdl` there is unrelated.

### Verify Installation

```bash
python3 -c "import pysdl; print('PySDL installed successfully!')"
```

---

## Your First Process

Let's create the simplest possible PySDL program: a process that starts and immediately stops.

Save this as `hello.py`:

```python
import pysdl
from pysdl import SdlLogger, SdlProcess, SdlStartSignal, on, start


class HelloProcess(SdlProcess):
    """Our first process."""

    @on(start, SdlStartSignal)
    async def begin(self, signal):
        """Called when the process starts."""
        SdlLogger.info("Hello from PySDL!")
        self.system.stop()


if __name__ == "__main__":
    SdlLogger.configure()  # Show PySDL's log output
    pysdl.run(HelloProcess)
```

Run it:

```bash
python hello.py
```

The output includes `Hello from PySDL!`, along with PySDL's own log of processes, states, and signals.

**Key Concepts:**

- **Process**: A class that inherits from `SdlProcess`
- **`@on(state, signal)`**: Marks the method that handles a signal in a state
- **`start` and `SdlStartSignal`**: Every process begins in the `start` state and receives this signal first
- **`pysdl.run()`**: Creates a system with one root process and runs it until something calls `self.system.stop()`

---

## Sending Signals

Let's make two processes talk to each other. The greeter creates the receiver, greets it, and stops the program when it gets a reply.

```python
import pysdl
from pysdl import SdlLogger, SdlProcess, SdlSignal, SdlStartSignal, on, start


class GreetingSignal(SdlSignal):
    """A greeting signal with a message."""


class ReceiverProcess(SdlProcess):
    """Replies to greetings."""

    @on(start, GreetingSignal)
    async def reply(self, signal):
        SdlLogger.info(f"{self.pid()} received: {signal.data}")
        await self.output(GreetingSignal.create("Hi there!"), signal.src())


class GreeterProcess(SdlProcess):
    """Sends a greeting."""

    @on(start, SdlStartSignal)
    async def begin(self, signal):
        receiver = await self.spawn(ReceiverProcess)
        await self.output(GreetingSignal.create("Hello, friend!"), receiver)

    @on(start, GreetingSignal)
    async def finish(self, signal):
        SdlLogger.info(f"{self.pid()} received: {signal.data}")
        self.system.stop()


if __name__ == "__main__":
    SdlLogger.configure()  # Show PySDL's log output
    pysdl.run(GreeterProcess)
```

**Key Concepts:**

- **Custom Signals**: Subclass `SdlSignal` to create typed messages
- **Signal Data**: Pass a payload to `create()`, and read it from `signal.data`
- **`spawn()`**: Creates a child process in the same system
- **`output()`**: Sends a signal to a process, or to a PID such as `signal.src()`

---

## State Transitions

States define what signals a process can handle. Let's build a traffic light.

```python
import pysdl
from pysdl import SdlLogger, SdlProcess, SdlSignal, SdlStartSignal, SdlState, on, start


class ChangeSignal(SdlSignal):
    """Signal to change light."""


class DoneSignal(SdlSignal):
    """Sent when the light is red again."""


class TrafficLight(SdlProcess):
    """A traffic light with three states."""

    red = SdlState()
    yellow = SdlState()
    green = SdlState()

    @on(start, SdlStartSignal)
    async def begin(self, signal):
        SdlLogger.info("Traffic light initialized: RED")
        await self.next_state(self.red)

    @on(red, ChangeSignal)
    async def red_change(self, signal):
        SdlLogger.info("Changing: RED -> GREEN")
        await self.next_state(self.green)

    @on(green, ChangeSignal)
    async def green_change(self, signal):
        SdlLogger.info("Changing: GREEN -> YELLOW")
        await self.next_state(self.yellow)

    @on(yellow, ChangeSignal)
    async def yellow_change(self, signal):
        SdlLogger.info("Changing: YELLOW -> RED")
        await self.next_state(self.red)
        await self.output(DoneSignal.create(), signal.src())


class Controller(SdlProcess):
    """Controls the traffic light."""

    @on(start, SdlStartSignal)
    async def begin(self, signal):
        light = await self.spawn(TrafficLight)
        for _ in range(3):
            await self.output(ChangeSignal.create(), light)

    @on(start, DoneSignal)
    async def finish(self, signal):
        self.system.stop()


if __name__ == "__main__":
    SdlLogger.configure(level="INFO")  # Hide PySDL's own events
    pysdl.run(Controller)
```

**Output** (timestamps omitted):
```
Traffic light initialized: RED
Changing: RED -> GREEN
Changing: GREEN -> YELLOW
Changing: YELLOW -> RED
```

**Key Concepts:**

- **States**: Create them as class attributes. `red = SdlState()` is named `red`; use `SdlState("name")` for a different name
- **State-Dependent Handlers**: Same signal, different behavior per state
- **State Transitions**: Use `await self.next_state(state)`
- **Logging**: State transitions are logged at DEBUG level

---

## Using Timers

Timers are signals that deliver themselves after a delay.

```python
import pysdl
from pysdl import SdlLogger, SdlProcess, SdlStartSignal, SdlState, SdlTimer, on, start


class CoffeeTimer(SdlTimer):
    """Expires when the coffee is ready."""


class CoffeeMaker(SdlProcess):
    """Coffee maker process."""

    brewing = SdlState()

    @on(start, SdlStartSignal)
    async def begin(self, signal):
        SdlLogger.info("Starting to brew coffee...")
        self.start_timer(CoffeeTimer, delay=5)  # Seconds
        await self.next_state(self.brewing)

    @on(brewing, CoffeeTimer)
    async def ready(self, signal):
        SdlLogger.info("Coffee is ready! ☕")
        self.system.stop()


if __name__ == "__main__":
    SdlLogger.configure()  # Show PySDL's log output
    pysdl.run(CoffeeMaker)
```

**Key Concepts:**

- **Timer Definition**: Subclass `SdlTimer`
- **Starting Timers**: `self.start_timer(CoffeeTimer, delay=seconds)`, or `at=` with a `datetime`
- **Timer Expiry**: Timer delivered as a signal to the process
- **Stopping Timers**: `start_timer()` returns the timer. Pass it to `self.stop_timer()`
- **Multiple Timers**: A process can run timers of several classes at once. Starting a class that is already running restarts it. To run several of one class, create them with `CoffeeTimer.create()` and give each a different `set_appcorr()` value

---

## Process Hierarchies

Let's build a parent-child relationship: a supervisor and workers.

```python
import pysdl
from pysdl import (
    SdlChildrenManager, SdlLogger, SdlProcess, SdlSignal, SdlStartSignal, SdlTimer, on, start
)


class WorkSignal(SdlSignal):
    """Signal to perform work."""


class WorkDoneSignal(SdlSignal):
    """Sent to the supervisor when work is complete."""


class WorkTimer(SdlTimer):
    """Simulates work."""


class WorkerProcess(SdlProcess):
    """Worker process."""

    @on(start, WorkSignal)
    async def work(self, signal):
        SdlLogger.info(f"Worker {self.pid()} working...")
        self.start_timer(WorkTimer, delay=1)

    @on(start, WorkTimer)
    async def work_complete(self, signal):
        SdlLogger.info(f"Worker {self.pid()} done!")
        await self.output(WorkDoneSignal.create(), self.get_parent())


class SupervisorProcess(SdlProcess):
    """Supervisor managing workers."""

    def __init__(self, parent_pid, config_data=None, *, system):
        super().__init__(parent_pid, config_data, system=system)
        self.children = SdlChildrenManager()
        self.work_completed = 0

    @on(start, SdlStartSignal)
    async def begin(self, signal):
        for i in range(3):
            worker = await self.spawn(WorkerProcess)
            self.children.register(worker, worker_id=i)
            await self.output(WorkSignal.create(), worker)

    @on(start, WorkDoneSignal)
    async def work_done(self, signal):
        self.work_completed += 1
        SdlLogger.info(f"Work completed: {self.work_completed}/3")
        if self.work_completed == self.children.get_count():
            self.system.stop()


if __name__ == "__main__":
    SdlLogger.configure()  # Show PySDL's log output
    pysdl.run(SupervisorProcess)
```

**Key Concepts:**

- **Parent-Child**: `spawn()` makes the current process the parent
- **`get_parent()`**: Children can access parent PID
- **SdlChildrenManager**: Track and filter children with metadata
- **Slow work**: A handler that waits keeps every process waiting. Use `start_work()`, which sends the result as a signal. See the [API reference](api_reference.md#start_workwork-awaitable-reply-typesdlsignal---sdlwork)
- **SdlBlock**: Use it instead of `SdlProcess` for a parent whose children should stop when it does. See the [API reference](api_reference.md#sdlblock)
- **Custom `__init__()`**: Accept `system` as a keyword and pass it on

---

## More Control

### Defining Transitions in `_init_state_machine()`

Instead of `@on`, you can define transitions in a method. This is useful when they depend on data that is only known at runtime. Both styles can be combined in one process.

```python
class HelloProcess(SdlProcess):
    async def begin(self, signal):
        self.system.stop()

    def _init_state_machine(self):
        self._event(start, SdlStartSignal, self.begin)
        self._done()
```

### Creating a System Yourself

`pysdl.run()` starts its own asyncio event loop. To run PySDL inside an asyncio program, or to start with several processes, create a system:

```python
async def main():
    system = SdlSystem()
    await FirstProcess.create(None, system=system)
    await SecondProcess.create(None, system=system)
    await system.run()
```

---

## Star Wildcard Matching

PySDL supports wildcard matching in state machines, allowing handlers to match multiple states or signals.

### The Star State

The `star` state matches any state. Use it for handlers that should work regardless of current state:

```python
from pysdl.state import star

class RobustProcess(SdlProcess):
    def _init_state_machine(self):
        # Handle emergency stop from ANY state
        self._event(star, EmergencyStopSignal, self.emergency_stop)

        # Normal state-specific handlers
        self._event(self.state_running, WorkSignal, self.do_work)
        self._done()

    async def emergency_stop(self, signal):
        """Called regardless of current state."""
        await self.cleanup()
        self.system.stop()
```

### The Star Signal

The `SdlStarSignal` matches any signal type. Use it to catch all signals in a specific state:

```python
from pysdl.system_signals import SdlStarSignal

class BufferingProcess(SdlProcess):
    def _init_state_machine(self):
        # Buffer ANY signal while initializing
        self._event(self.state_initializing, SdlStarSignal, self.buffer_signal)

        # Process specific signals when ready
        self._event(self.state_ready, DataSignal, self.process_data)
        self._done()

    async def buffer_signal(self, signal):
        """Buffer any signal received during init."""
        await self.save_signal(signal)
```

### Priority Matching

Handlers are matched in priority order (highest to lowest):

1. **Exact match** - Specific state + specific signal
2. **Star state** - Any state (`star`) + specific signal
3. **Star signal** - Specific state + any signal (`SdlStarSignal`)
4. **Double star** - Any state + any signal (catch-all)

```python
def _init_state_machine(self):
    # Priority 1: Exact match (highest)
    self._event(self.state_active, WorkSignal, self.handle_work)

    # Priority 2: Star state
    self._event(star, EmergencySignal, self.handle_emergency)

    # Priority 3: Star signal
    self._event(self.state_init, SdlStarSignal, self.buffer_all)

    # Priority 4: Double star (lowest - catch-all)
    self._event(star, SdlStarSignal, self.log_unexpected)

    self._done()
```

A handler can also have a condition: `@on(state, Signal, when=...)`. The signal waits until the condition holds, unless another handler applies. See the [API reference](api_reference.md#conditions).

### Common Use Cases

**Global Error Handlers**:
```python
# Handle errors from any state
self._event(star, ErrorSignal, self.handle_error)
```

**Signal Buffering**:
```python
# Buffer all signals while not ready
self._event(self.state_connecting, SdlStarSignal, self.buffer_signal)
```

**Debug Logging**:
```python
# Log any unexpected signal
self._event(star, SdlStarSignal, self.log_unexpected)
```

---

## Common Patterns

### Pattern 1: Request-Response

```python
class RequestSignal(SdlSignal):
    """Request with correlation ID."""
    pass


class ResponseSignal(SdlSignal):
    """Response with correlation ID."""
    pass


class ClientProcess(SdlProcess):
    state_waiting = SdlState("waiting")

    def __init__(self, parent_pid, config_data=None, *, system):
        super().__init__(parent_pid, config_data, system=system)
        self.server_pid = config_data.get("server_pid") if config_data else None

    async def start_handler(self, signal):
        request = RequestSignal.create({"request_id": 123})
        await self.output(request, self.server_pid)
        await self.next_state(self.state_waiting)

    async def waiting_response(self, signal):
        SdlLogger.info(f"Received response: {signal.data}")
```

### Pattern 2: Timeout with Retry

```python
class RetryProcess(SdlProcess):
    def __init__(self, parent_pid, config_data=None, *, system):
        super().__init__(parent_pid, config_data, system=system)
        self.retry_count = 0
        self.max_retries = 3
        self.server_pid = config_data.get("server_pid") if config_data else None

    async def send_with_timeout(self):
        await self.output(RequestSignal.create(), self.server_pid)
        self.start_timer(self.TimeoutTimer.create(), delay=5)

    async def timeout_handler(self, signal):
        self.retry_count += 1
        if self.retry_count < self.max_retries:
            SdlLogger.info(f"Retry {self.retry_count}/{self.max_retries}")
            await self.send_with_timeout()
        else:
            SdlLogger.warning("Max retries exceeded")
```

### Pattern 3: Singleton Service

```python
from pysdl import SdlSingletonProcess


class DatabaseService(SdlSingletonProcess):
    """Only one instance can exist."""

    async def start_handler(self, signal):
        SdlLogger.info("Database service started")
        self.db_connection = self.connect_to_db()

    def _init_state_machine(self):
        self._event(start, SdlStartSignal, self.start_handler)
        self._done()


# Create system instance
system = SdlSystem()

# First call creates instance
db1 = await DatabaseService.create(None, system=system)

# Second call returns same instance
db2 = await DatabaseService.create(None, system=system)

assert db1.pid() == db2.pid()  # True!
```

### Pattern 4: Broadcast to Children

```python
class BroadcastSupervisor(SdlProcess):
    async def broadcast_to_children(self, signal_type):
        """Send signal to all children."""
        for child in self.children.get_child_list():
            await self.output(signal_type.create(), child["pid"])
```

---

## Troubleshooting Tips

### Problem: Handler Not Called

**Symptom:** Signal sent but handler doesn't execute

**Solutions:**

1. **Check state machine registration:**
   ```python
   # Make sure you registered the handler
   self._event(self.state_active, MySignal, self.my_handler)
   self._done()  # Don't forget this!
   ```

2. **Check current state:**
   ```python
   # Handler only called if in correct state
   SdlLogger.info(f"Current state: {self.current_state().name()}")
   ```

3. **Check signal destination:**
   ```python
   # Make sure PID is correct
   await self.output(signal, correct_pid)
   ```

### Problem: Process Never Starts

**Symptom:** No logs, process seems inactive

**Solution:** Use `create()`, not `__init__()`:

```python
# CORRECT
process = await MyProcess.create(parent_pid, system=system)

# INCORRECT - process not registered!
process = MyProcess(parent_pid, system=system)
```

### Problem: Timer Never Fires

**Symptom:** Timer started but handler not called

**Solutions:**

1. **Check handler registration:**
   ```python
   self._event(self.state_waiting, MyTimer, self.timer_handler)
   ```

2. **Check you're in the right state:**
   ```python
   # Timer only delivered to current state
   await self.next_state(self.state_waiting)
   ```

3. **Check that nothing else stops or restarts it:**
   ```python
   # Timers of one class with the same appcorr replace each other
   self.start_timer(MyTimer, delay=5)
   self.start_timer(MyTimer, delay=60)  # Restarts the first one

   # Give each a different appcorr to run several at once
   for number in range(2):
       timer = MyTimer.create()
       timer.set_appcorr(number)
       self.start_timer(timer, delay=5)
   ```

### Problem: AttributeError on signal.src()

**Symptom:** `AttributeError: 'NoneType' object has no attribute...`

**Solution:** Check if src() is None:

```python
async def handler(self, signal):
    src = signal.src()
    if src:  # Check before using
        await self.output(response, src)
```

---

## Next Steps

Congratulations! You've learned the fundamentals of PySDL. Here's what to explore next:

1. **Read the Examples**: See [examples.md](examples.md) for more complex applications

2. **Study the Architecture**: Understand the design in [architecture.md](architecture.md)

3. **Explore the API**: Complete reference in [api_reference.md](api_reference.md)

4. **Build Something**: Start with a small project:
   - Chat server with multiple clients
   - Job queue with workers
   - Game with multiple entities
   - Workflow engine

5. **Contribute**: Add features, fix bugs, improve docs

---

## Quick Reference Card

```python
# Creating a process
class MyProcess(SdlProcess):
    def _init_state_machine(self):
        self._event(state, SignalType, handler)
        self._done()

# Instantiating
system = SdlSystem()
process = await MyProcess.create(parent_pid, config_data, system=system)

# Sending signals
await self.output(signal, destination_pid)

# State transitions
await self.next_state(new_state)

# Starting timers
self.start_timer(timer, delay=1.5)  # Seconds, or a timedelta
self.start_timer(timer, at=some_datetime)

# Stopping timers
self.stop_timer(timer)

# Stopping process
await self.stop()  # Graceful
self.terminate()  # Immediate

# Stopping system
self.system.stop()  # From within a process

# Logging
SdlLogger.configure()  # Needed to see output below WARNING
SdlLogger.info("message")
SdlLogger.warning("message")

# Running system
async def main():
    system = SdlSystem()
    await MyProcess.create(None, system=system)
    await system.run()

asyncio.run(main())
```

---

Happy coding with PySDL!
