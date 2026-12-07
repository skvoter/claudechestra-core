# 021 — Event log (`events.jsonl`) for monitoring

## Context

Phase 1b (`../claudechestra-develop/specs/roadmap.md`) needs the core to write two local files that `claudechestra-monitoring` reads: an event log and a status heartbeat (task 022). This task is the event log. Spec: `../claudechestra-develop/specs/monitoring.md` (Data sources, "What the core must provide") and `../claudechestra-develop/specs/core.md` (Monitoring hooks).

What exists today:
- `models.py` has `EventKind` (all kinds from the spec) and `Event` (`ts`, `kind`, `task_id`, `run_id`, `message`).
- Events are already emitted, but only to the `Notifier` (`LogNotifier`, which just logs):
  - `Orchestrator._emit` (`orchestrator.py`): picked up, planned, approved, run started/done/failed, plan-hash mismatch, invalid transition, planner error.
  - `Poller` (`poller.py`): `sync_conflict`/`sync_error` on a failed pull, `paused`/`resumed`.
  - `AgentCommitter.commit` (`poller.py`): `sync_error` on a failed commit.
  - `_report_modules` in `daemon.py`: `module_disabled` at startup.
- `CoreConfig.state_dir` exists (default `~/.local/state/claudechestra`, [Guess]) but nothing writes there yet.

## Reasoning

**One place sends every event to the log.** All emitters already go through one `Notifier` instance built in `build_daemon`. Options:
- *Add an `EventSink` parameter to `Orchestrator`, `Poller`, `AgentCommitter` and `_report_modules`*: four constructor changes and four places that each have to remember to call both. Rejected.
- *A `Notifier` wrapper that records each event, then forwards it*: `RecordingNotifier(sink, inner)`. The composition root always wraps the real notifier with it, so every event that reaches the owner is also logged. A future module `Notifier` (Telegram) is wrapped too and cannot turn the log off. Chosen. It matches the spec's "the orchestrator always emits to the event sink, alongside the `Notifier`".

`EventSink` is a small `Protocol` in `interfaces.py` (`record(event) -> None`). It has a real second implementation in tests (an in-memory fake), and modules or monitoring may want it later.

**Recording must never break a cycle.** A full disk or a bad permission on the state dir must not stop task processing: `RecordingNotifier` logs the sink error and still forwards. Likewise an exception from the inner notifier must not lose the event: record first, then forward.

**File layout: one file per day** [Guess, changes the spec's single `events.jsonl` with daily rotation]. Write `state_dir/events/events-YYYY-MM-DD.jsonl`, the date taken from the event's local `ts`. Reasons:
- No rename-on-rotate step, so a reader never races a rotation.
- Pruning is just deleting files whose date is older than 30 days. Do it when a new day's file is first opened (cheap, no timer).
- Monitoring reads a time range by picking files by name.

Update the spec in the same PR. If review prefers the single-file name, the change is a small one in the writer alone.

**Line format**: `Event.model_dump_json()` plus `\n`, written with one `write` call to a file opened in append mode (`O_APPEND`), then flushed. Lines stay well under `PIPE_BUF`, so a concurrent reader sees whole lines or none. Readers must still skip a broken last line (monitoring's job, but document it in the writer's docstring). Use the event's own `ts` (timezone-aware, from the injected clock), never `datetime.now()` in the writer.

**Secrets**: events carry free-text messages that already go to the daemon log. No new data is exposed. Add a test that the writer writes only `Event` fields.

## Implementation

### Files

```
src/claudechestra/interfaces.py      # EventSink Protocol
src/claudechestra/events.py          # JsonlEventLog (EventSink), RecordingNotifier
src/claudechestra/daemon.py          # build_daemon wraps the notifier; state dir created
tests/test_events.py
tests/fakes.py                       # FakeEventSink (list of events), if not already there
tests/test_daemon.py                 # wiring test
```

### `EventSink` (interfaces.py)

```python
class EventSink(Protocol):
    """Keeps a record of events for monitoring; never raises on behalf of the caller."""

    def record(self, event: Event) -> None: ...
```

### `JsonlEventLog(dir: Path, *, keep_days: int = 30)` (events.py)

- `record(event)`: append one JSON line to `dir/events-<event.ts local date>.jsonl`, creating `dir` if missing. On the first write to a date not seen before in this process, delete `events-*.jsonl` files whose date is more than `keep_days` days before it. Ignore and log files whose name doesn't parse.
- Module constants for the folder name `events` and the file pattern, so monitoring (task in that repo) imports them rather than repeating them. Also add a small pure function `event_files(dir, since: date | None) -> list[Path]` (sorted by date) that monitoring can reuse.

### `RecordingNotifier(sink: EventSink, inner: Notifier)` (events.py)

- `notify(event)`: `sink.record(event)` inside `try/except Exception` (log at ERROR), then `inner.notify(event)`.
- `ask_approval(task, plan)`: forwards only. The `task_planned` event already records the plan.

### Wiring (daemon.py)

`build_daemon` builds `notifier = RecordingNotifier(JsonlEventLog(config.state_dir / EVENTS_DIR), LogNotifier())` and passes it everywhere it passes the notifier today, including `_report_modules`. Nothing else changes.

### Tests to write first

`tests/test_events.py` (real files in `tmp_path`, no mocks):
- One event → one line in `events-<date>.jsonl`; it parses back to an equal `Event`.
- Events on two dates go to two files; the date comes from `ts` in its own offset, not UTC (use a `+04:00` timestamp just after local midnight).
- Retention: files for 31 and 30 days ago exist; writing today's first event deletes only the 31-day one. A file named `events-garbage.jsonl` is left alone.
- Appending keeps earlier lines; each line ends with `\n`.
- `event_files(dir, since)` returns files from `since` on, sorted.
- `RecordingNotifier`: records then forwards. A sink that raises still lets the inner notifier get the event. An inner notifier that raises still leaves the event recorded (and the exception propagates as today).
- The state dir not existing yet is fine; an unwritable dir (chmod 0o500 in `tmp_path`) logs an error and does not raise from `notify`.

`tests/test_daemon.py`:
- After one cycle built by `build_daemon` with the existing e2e-style deps (`tests/rundeps.py`), a task picked up and planned produces `task_picked_up` and `task_planned` lines in the state dir. A module that cannot load produces `module_disabled`.

## Acceptance criteria

- Every event the notifier gets is in the day's JSONL file, from all four emitters.
- Recording failures never stop a cycle (named test).
- `make check` passes; coverage of `events.py` is 100%.
- Specs updated in the same PR: `../claudechestra-develop/specs/monitoring.md` and `core.md` (file layout `events/events-YYYY-MM-DD.jsonl`, retention, `RecordingNotifier` wiring).
- PR into `develop`.

## Out of scope

- `status.json` and the current-run state (task 022).
- New event kinds (e.g. `task_held`, task 025 adds it).
- Reading the log (monitoring repo).

## Open questions

- Should the log also record `ask_approval` as its own kind? Recommend no; `task_planned` covers it.
