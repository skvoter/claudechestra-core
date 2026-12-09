# 036: Make the stop signal handler signal-safe

## Context

On 2026-12-09 the daemon was stopped with `pkill -f "claudechestra run"`. The pattern matches both the `uv run` wrapper and the Python daemon. `uv` passes the SIGTERM on to the daemon, so the daemon got two SIGTERMs almost at once. `core.log` then held a `--- Logging error ---` traceback:

```
File ".../daemon.py", line 163, in run_forever
    stop.wait(self._interval)
File ".../daemon.py", line 302, in handler
    log.info("received %s, stopping after the current cycle", ...)
  ... logging/__init__.py, in flush
    self.stream.flush()
File ".../daemon.py", line 302, in handler          <- second SIGTERM, inside the first handler's log call
    log.info("received %s, stopping after the current cycle", ...)
  ... logging/handlers.py, in shouldRollover
    pos = self.stream.tell()
RuntimeError: reentrant call inside <_io.BufferedWriter name='.../core.log'>
```

The daemon still stopped cleanly (`daemon stopped` followed), and nothing was lost. The traceback is noise, but it comes from a real design flaw.

Relevant code: `daemon.py::install_stop_handlers`. Its handler does two unsafe things:

```python
def handler(signum: int, frame: FrameType | None) -> None:
    log.info("received %s, stopping after the current cycle", signal.Signals(signum).name)
    stop.set()
```

Python runs signal handlers in the main thread, between any two bytecodes. Whatever the main thread was in the middle of stays half-done until the handler returns. That makes two calls unsafe here:

- **`log.info`.** If the signal lands while the main thread is inside a log call (the case above, or any of the per-cycle log lines from task 031), the handler re-enters the same file handler. The `logging` docs say logging from signal handlers is unsupported, for this reason.
- **`stop.set()`.** `threading.Event` guards its flag with `Condition(Lock())`, a non-reentrant lock. `Event.wait` holds that lock for a few bytecodes before and after it blocks. A signal that lands in that window runs `stop.set()`, which waits forever for a lock its own thread holds. The daemon would hang on SIGTERM, and launchd would have to SIGKILL it mid-cycle. Nobody has seen this happen, but `run_forever` calls `stop.wait` every cycle.

Where the handler is used:
- `cli.py::run` calls `install_stop_handlers`, then `run_forever`, and restores the handlers in `finally`.
- `status.py::Heartbeat` waits on the same event.
- `runner/local.py::_kill_tools_on_sigterm` is the run child's handler. It doesn't log or touch an Event, so it is not affected.

Tests: `tests/test_daemon.py::test_stop_handlers_set_the_event_and_restore` and `tests/test_cli.py::test_run_loops_until_sigterm_then_exits_zero`.

Spec: `specs/core.md` (the `run` row) says the daemon runs "until SIGTERM/SIGINT (the current cycle finishes)". That behaviour does not change.

## Reasoning

Options considered:

- **Ignore repeated signals** (`if stop.is_set(): return`). This fixes the double-pkill case only. A first signal landing during a log call or inside `Event.wait` still breaks. Rejected.
- **Move the log line to after the loop** (the handler records the signal, and `run_forever` or `cli` logs it). This doesn't fix `stop.set()`. It also delays the line until the current cycle ends, which can be minutes during a task run. In that time `pkill` has returned and the log says nothing. Rejected.
- **Route all logging through `QueueHandler`/`QueueListener`.** This changes the whole logging setup to fix one handler. The run child is a separate process with no listener thread, and the queue must be flushed at exit. Too large a change. Rejected.
- **The handler only queues the signal; a watcher thread acts on it.** Chosen. The handler calls only `queue.SimpleQueue.put`, which is reentrant by design (C implementation, documented safe to interrupt). A small watcher thread started by `install_stop_handlers` blocks on the queue. On the first signal it logs `received SIGTERM, stopping after the current cycle` and then sets `stop`, both from an ordinary thread, where locks behave normally. The line still appears right away, and always before `daemon stopped`, because it is logged before `stop` is set. Later signals are queued and ignored. `restore()` puts a `None` sentinel so the watcher exits even when no signal came, then joins it.

A second Ctrl-C keeps doing nothing extra; it does not force an exit (see Out of scope).

## Implementation

Tests first, in `tests/test_daemon.py`. Use real signals or call the installed handler directly (`signal.getsignal(signal.SIGTERM)` gives the real function). No mocks.

1. **Reproduce the bug.**
   - Attach a small test `logging.Handler` to the `claudechestra` logger. It tracks how deeply `emit` is nested. The first time it emits, it calls the installed SIGTERM handler directly, as a second signal would.
   - Trigger the first SIGTERM, wait for `stop`, then call `restore()`.
   - Assert that `emit` was never re-entered and that exactly one `received SIGTERM` record was logged.
   - This fails today: the handler logs, the log call re-enters the handler, and the handler logs again inside the first `emit`.
2. **The handler never sets `stop` from the main thread.**
   - Pass a `threading.Event` subclass whose `set()` records whether it ran in the main thread.
   - Call the installed handler directly from the main thread, wait for the event, and assert `set()` did not run in the main thread.
   - This fails today. It checks the deadlock-free property without using CPython internals.
3. **Two real SIGTERMs** (`os.kill` twice, the pkill case). `stop` is set and exactly one `received SIGTERM` line is logged.
4. **`restore()` with no signal** returns promptly, puts back the old handlers, logs nothing and leaves `stop` unset. The watcher thread is gone (`not watcher.is_alive()`, or no thread with its name is left).
5. Keep `test_stop_handlers_set_the_event_and_restore` as it is.

In `tests/test_cli.py::test_run_loops_until_sigterm_then_exits_zero`:

6. The log file contains `received SIGTERM` exactly once, before `daemon stopped`.

Code, all in `daemon.py::install_stop_handlers`. The signature and return type stay the same, and `cli.py` doesn't change:

```python
signals: queue.SimpleQueue[signal.Signals | None] = queue.SimpleQueue()


def handler(signum: int, frame: FrameType | None) -> None:
    signals.put(signal.Signals(signum))  # nothing else: see the docstring


def watch() -> None:
    received = signals.get()
    if received is not None:
        log.info("received %s, stopping after the current cycle", received.name)
        stop.set()


watcher = threading.Thread(target=watch, name="claudechestra-stop", daemon=True)
watcher.start()
old = {s: signal.signal(s, handler) for s in (signal.SIGTERM, signal.SIGINT)}


def restore() -> None:
    for s, previous in old.items():
        signal.signal(s, previous)
    signals.put(None)
    watcher.join()
```

The docstring explains why the handler only queues: the main thread may be inside a log call, or holding the event's lock.

Risk for the plan: a test that sends a real signal must let the main thread handle it before `restore()` puts back the default SIGTERM action. Otherwise the default action kills pytest. Sending with `os.kill` from the main thread handles it at once. Calling the handler directly avoids the issue.

## Acceptance criteria

- Tests 1–6 pass. Tests 1 and 2 fail against the current code, and the plan records that they did.
- `make check` passes, and the changed lines in `daemon.py` are 100% covered.
- The log message text is unchanged. It appears once per stop, before `daemon stopped`, however many signals arrive.
- `install_stop_handlers`' signature and `cli.py` are unchanged.
- Live check: run the daemon under `uv run`, stop it with `pkill -f "claudechestra run"`, and confirm `core.log` has one `received SIGTERM` line and no `Logging error`.

## Out of scope

- A second Ctrl-C forcing an immediate exit. With `pkill` and `uv` forwarding, two signals are normal, so a force-exit would kill the daemon mid-cycle on an ordinary stop.
- Changing how the services are started or stopped (`uv run` wrapper, launchd plist, the `pkill` pattern).
- Other logging changes, and the run child's SIGTERM handler.
- The spec. Its behaviour (stop after the current cycle) is unchanged.

## Open questions

- None.
