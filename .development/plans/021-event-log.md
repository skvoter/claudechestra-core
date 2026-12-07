# Plan 021 — Event log (`events/events-YYYY-MM-DD.jsonl`)

## Summary

Every event the core emits today goes only to `LogNotifier`. This task records each one as a JSON line in the state dir for `claudechestra-monitoring`. A `RecordingNotifier(sink, inner)` wraps the notifier in `build_daemon`, so all four emitters are covered with no constructor changes: the orchestrator, the poller (pull failures, pause/resume), `AgentCommitter` (commit failures) and `_report_modules` (`module_disabled`). The `JsonlEventLog` sink writes one file per local day and prunes files older than 30 days. Recording failures are logged and never break a cycle.

## Steps

1. **`EventSink` Protocol** in `interfaces.py`. Test: `FakeEventSink` and `JsonlEventLog` satisfy it (in the style of `tests/test_interfaces.py`).
2. **`JsonlEventLog`, write path**: tests (below), see them fail on import, implement `record`.
3. **Retention**: tests, then the prune on the first write of a day not seen before in this process.
4. **`event_files(dir, since)`**: tests, then implement (pure filename parsing plus sorting; it does no reading).
5. **`RecordingNotifier`**: tests for the order of record and forward, and for failure isolation in both directions, then implement.
6. **Wiring** in `build_daemon`, plus a fix to the test config's `state_dir` (see Risks). Daemon tests, then wiring.
7. Specs, `make check`, coverage of `events.py` (100%).

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/interfaces.py` | `EventSink(Protocol)`: `record(event: Event) -> None` |
| `src/claudechestra/events.py` (new) | `EVENTS_DIR = "events"`, `EVENT_FILE_PREFIX = "events-"`, `EVENT_FILE_SUFFIX = ".jsonl"`, `JsonlEventLog(dir, *, keep_days=30)`, `event_files(dir, since: date \| None = None) -> list[Path]`, `RecordingNotifier(sink, inner)` |
| `src/claudechestra/daemon.py` | `build_daemon`: `notifier = RecordingNotifier(JsonlEventLog(config.state_dir / EVENTS_DIR), LogNotifier())`; nothing else changes |
| `tests/fakes.py` | `FakeEventSink` (an `events` list; optional `fail=True` to raise) |
| `tests/test_events.py` (new) | Unit tests below |
| `tests/test_daemon.py` | Wiring tests |
| `tests/rundeps.py` | `make_config` sets `state_dir=tmp_path / "state"` (see Risks) |

### Details

- File for an event: `dir / f"events-{event.ts.date().isoformat()}.jsonl"`. `ts` is aware and carries the local offset from the injected clock, so `.date()` is the local date. A naive `ts` is used as is (the `Event` model does not forbid it; the clock is always aware in core).
- Write: `dir.mkdir(parents=True, exist_ok=True)`, `open(path, "a", encoding="utf-8")`, one `write(event.model_dump_json() + "\n")`, close. One `write` per event keeps lines whole for readers. No fsync per event (it's monitoring data, not the audit log). [Guess]
- Prune: kept as `self._seen_dates`. On a new date, delete `events-YYYY-MM-DD.jsonl` files whose date is earlier than `date - keep_days` (so 30 days back is kept and 31 is deleted). Names that don't parse are skipped and logged at DEBUG. Deletion errors are logged and ignored.
- `JsonlEventLog.record` lets `OSError` propagate, so the sink stays honest. `RecordingNotifier` is the place that catches (any `Exception`), logs at ERROR and still forwards. If `inner.notify` raises, the event is already recorded and the exception propagates, as today.
- `ask_approval` forwards only (`task_planned` already covers it).
- The writer docstring says readers must skip a torn last line.

## Tests first

`tests/test_events.py`, real files in `tmp_path`, no mocks:
- `test_one_event_one_line`: one event → one line in `events-2026-12-07.jsonl`; `Event.model_validate_json(line) == event`.
- `test_date_comes_from_local_ts`: `ts = 2026-12-08T00:30+04:00` goes to `events-2026-12-08.jsonl` (in UTC it would be the 7th).
- `test_two_dates_two_files` and `test_appends_keep_earlier_lines` (each line ends with `\n`).
- `test_only_event_fields_are_written`: the JSON keys equal `Event.model_fields`.
- `test_retention_deletes_only_older_than_keep_days`: 31-day and 30-day files exist; today's first write deletes only the 31-day one; `events-garbage.jsonl` and `notes.txt` are left alone.
- `test_retention_runs_once_per_new_date`: a 31-day file created after the first write of the day survives the second write that day.
- `test_missing_dir_is_created`.
- `test_event_files_since_sorted`: picks `since` onwards, sorted by date, ignores unparseable names; `since=None` → all.
- `test_recording_notifier_records_then_forwards`: `FakeEventSink` + a list-backed inner notifier; both got the event.
- `test_sink_failure_still_forwards`: a raising sink → the inner notifier still gets the event, ERROR logged (caplog).
- `test_inner_failure_still_recorded`: a raising inner → the event is in the sink, and the exception propagates.
- `test_unwritable_dir_does_not_raise_from_notify`: a real `JsonlEventLog` on a `chmod 0o500` dir under `RecordingNotifier` → no raise, ERROR logged. Skipped when running as root.
- `test_ask_approval_only_forwards`.

`tests/test_daemon.py`:
- `test_cycle_events_are_recorded` (needs git): phone pushes a `new` note; one `run_cycle()` → the state dir's events file has `task_picked_up` and `task_planned` with the task id.
- `test_module_disabled_is_recorded`: an enabled `ghost` module → a `module_disabled` line after `build_daemon`.
- `test_pull_failure_is_recorded`: via the existing no-remote or broken-sync setup, if one exists in `test_daemon.py`/`test_poller.py`. Otherwise covered by the unit tests, since the poller already notifies.

## Spec updates

- `specs/monitoring.md` ("What the core must provide"): `events.jsonl` becomes `events/events-YYYY-MM-DD.jsonl` (one file per local day, 30 days kept, pruned on the first write of a day, readers skip torn last lines), and the `RecordingNotifier` wiring. The `[Guess]` on rotation is updated.
- `specs/core.md` (Monitoring hooks): the same file layout; `EventSink` in the interfaces list; "every event passes through `RecordingNotifier`".
- Re-read each spec file right before editing it (021, 023 and 024 edit specs at the same time), and make small edits only.

## Risks and [Guess]es

- **Test config writes to a literal `~` folder**: `tests/rundeps.make_config` validates `CoreConfig` without a home context, so `state_dir` stays `Path("~/.local/state/claudechestra")`, a *relative* path. Once `build_daemon` writes events, the tests would create `./~/.local/state/...` inside the repo. Fix: `make_config` sets `state_dir = tmp_path / "state"`. Other `make_config`-style builders (`tests/test_doctor.py::config_for`, e2e conftest) get the same treatment if they build a daemon. Add an assertion in one daemon test that no `~` folder appears in the cwd.
- [Guess] One file per local day rather than the spec's single `events.jsonl` with rotation (the task chose this; review can revert it easily).
- [Guess] No fsync per event.
- 022 will later also edit `build_daemon`; this task keeps its change to one line so the 022 rebase is trivial.

## Open questions for the reviewer

None.
