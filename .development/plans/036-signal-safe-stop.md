# Plan 036: Make the stop signal handler signal-safe

## Summary

`install_stop_handlers` logs and calls `stop.set()` inside the signal handler. A second signal landing during the first handler's log call produced a `Logging error` traceback (seen 2026-12-09 on a `pkill` stop). A signal landing while the main thread is inside `Event.wait`'s non-reentrant lock could hang the daemon. Fix: the handler only puts the signal on a `queue.SimpleQueue`. A watcher thread started by `install_stop_handlers` takes the first signal, logs `received <SIG>, stopping after the current cycle`, then sets `stop`. `restore()` puts back the old handlers, wakes the watcher with a `None` sentinel and joins it. The signature and `cli.py` stay the same.

## Steps

1. Tests 1–4 in `tests/test_daemon.py` (below). Run them; 1 and 2 must fail against the current code for the stated reason (3 and 4 may already pass in part; recorded either way).
2. Test 6 in `tests/test_cli.py`: one `received SIGTERM` line, before `daemon stopped`. Run it; record whether it fails today (likely passes, since today's single-signal case logs once and in order; it guards the ordering the new design promises).
3. Rewrite `install_stop_handlers` in `daemon.py` as in the task (queue, watcher thread `claudechestra-stop`, sentinel in `restore()`), with a docstring explaining why the handler only queues. Add `import queue`.
4. Run the new tests and the existing `test_stop_handlers_set_the_event_and_restore` and `test_run_loops_until_sigterm_then_exits_zero` until green.
5. `make check`, coverage for `daemon.py`.
6. Live check: run the daemon from this worktree under `uv run` against `claudechestra-vault-test` (a test config, never the real vault), stop it with `pkill -f` matching both processes, and confirm one `received SIGTERM` line and no `Logging error`. Then PR.

## Files touched

- `src/claudechestra/daemon.py`: `install_stop_handlers(stop: threading.Event) -> Callable[[], None]`, with the same signature and new internals. Adds an `import queue`.
- `tests/test_daemon.py`: four new tests and a small test-local `logging.Handler` subclass.
- `tests/test_cli.py`: one more assertion in `test_run_loops_until_sigterm_then_exits_zero`.
- No spec change, since the behaviour (stop after the current cycle) is the same.

## Tests first

All in the "logging and signals" section of `tests/test_daemon.py`. They reuse `_wait_for` and the `clean_logging` fixture, which restores the logger level and removes the handlers it is given. No mocks.

1. `test_a_signal_during_a_log_call_does_not_reenter_logging`
   - Setup: set the `claudechestra` logger to INFO and add a `ReentryProbe(logging.Handler)`. It tracks the current `emit` depth and the maximum depth reached. On its first `emit` it calls the installed SIGTERM handler (`signal.getsignal(signal.SIGTERM)`) directly, as a second signal arriving mid-write would.
   - Run: call `install_stop_handlers`, send the first signal with `os.kill(os.getpid(), signal.SIGTERM)`, wait for `stop`, then call `restore()`.
   - Assert: the maximum depth is 1, and exactly one `received SIGTERM` record was emitted.
   - Expected failure today: the depth reaches 2 and there are two records.
2. `test_the_signal_handler_does_not_set_the_event_itself`
   - Setup: pass a `threading.Event` subclass whose `set()` records `threading.current_thread() is threading.main_thread()`.
   - Run: call the installed handler directly from the main thread, then wait for the event.
   - Assert: `set()` was not called from the main thread.
   - Expected failure today: it is called from the main thread, inside the handler.
3. `test_two_signals_log_one_line`: send `os.kill` with SIGTERM twice from the main thread. `stop` gets set, and `caplog` holds exactly one `received SIGTERM` record.
4. `test_restore_without_a_signal_stops_the_watcher`
   - Run: call `install_stop_handlers`, then `restore()` straight away.
   - Assert: the old SIGTERM and SIGINT handlers are back, `stop` is not set, nothing is logged, and no live thread named `claudechestra-stop` remains.
5. The existing `test_stop_handlers_set_the_event_and_restore` stays as it is.
6. `tests/test_cli.py::test_run_loops_until_sigterm_then_exits_zero`: the log file text has `received SIGTERM` exactly once, and before `daemon stopped`.

No markers; everything is offline and fast.

## Spec updates

None. The `specs/core.md` `run` row ("until SIGTERM/SIGINT (the current cycle finishes)") still holds.

## Risks and [Guess]es

- Real signals in tests: the default SIGTERM action kills pytest. If `restore()` puts it back before a pending signal has been handled, pytest dies. Tests send signals with `os.kill` from the main thread, which CPython handles before the next bytecode, or they call the handler directly. Test 1's nested "signal" is a direct call, not `os.kill` from the watcher thread, so there is never a signal pending at `restore()`.
- `logging` level in tests: the `claudechestra` logger may be NOTSET (effective WARNING) under pytest, so tests 1 and 3 set INFO explicitly. `clean_logging` restores it. For `caplog`, use `caplog.at_level(logging.INFO, logger="claudechestra")`.
- The watcher is a daemon thread. If the process exits without calling `restore()`, for example on an exception path that skips the `finally`, it simply dies with the process. `cli.run` always calls `restore()` in `finally`.
- No [Guess]es.

## Open questions

- None.
