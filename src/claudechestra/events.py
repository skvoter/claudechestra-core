"""The event log for monitoring: every event the core emits, one JSON line each.

``RecordingNotifier`` wraps the real ``Notifier`` in the composition root, so every event that
reaches the owner is also recorded, and a module ``Notifier`` cannot turn the log off.
``JsonlEventLog`` writes ``events-YYYY-MM-DD.jsonl`` (the event's local date) in the state dir's
``events/`` folder and keeps ``keep_days`` days. Each event is one ``write`` of one line in append
mode; a reader may still see a torn last line while a write is in progress and must skip it.
"""

import logging
from datetime import date, timedelta
from pathlib import Path

from claudechestra.interfaces import EventSink, Notifier
from claudechestra.models import Event, Plan, Task

EVENTS_DIR = "events"
"""Folder in the state dir that holds the event files."""
EVENT_FILE_PREFIX = "events-"
EVENT_FILE_SUFFIX = ".jsonl"
KEEP_DAYS = 30

log = logging.getLogger(__name__)


def event_file_name(day: date) -> str:
    return f"{EVENT_FILE_PREFIX}{day.isoformat()}{EVENT_FILE_SUFFIX}"


def event_file_date(path: Path) -> date | None:
    """The date in an event file's name, or ``None`` if it is not an event file."""
    name = path.name
    if not (name.startswith(EVENT_FILE_PREFIX) and name.endswith(EVENT_FILE_SUFFIX)):
        return None
    try:
        return date.fromisoformat(name[len(EVENT_FILE_PREFIX) : -len(EVENT_FILE_SUFFIX)])
    except ValueError:
        return None


def event_files(folder: Path, since: date | None = None) -> list[Path]:
    """Event files in ``folder`` dated ``since`` or later (all if ``None``), oldest first."""
    if not folder.is_dir():
        return []
    dated = [(d, p) for p in folder.iterdir() if (d := event_file_date(p)) is not None]
    return [p for d, p in sorted(dated) if since is None or d >= since]


class JsonlEventLog:
    """``EventSink`` writing one JSON line per event into a file per local day."""

    def __init__(self, folder: Path, *, keep_days: int = KEEP_DAYS) -> None:
        self._folder = folder
        self._keep_days = keep_days
        self._seen: set[date] = set()

    def record(self, event: Event) -> None:
        """Append the event; ``OSError`` propagates (``RecordingNotifier`` contains it)."""
        day = event.ts.date()
        self._folder.mkdir(parents=True, exist_ok=True)
        if day not in self._seen:
            self._seen.add(day)
            self._prune(day)
        with (self._folder / event_file_name(day)).open("a", encoding="utf-8") as f:
            f.write(event.model_dump_json() + "\n")

    def _prune(self, today: date) -> None:
        cutoff = today - timedelta(days=self._keep_days)
        for path in event_files(self._folder):
            file_date = event_file_date(path)
            if file_date is not None and file_date < cutoff:
                try:
                    path.unlink()
                except OSError as e:
                    log.warning("could not delete old event file %s: %s", path, e)


class RecordingNotifier:
    """``Notifier`` that records each event in ``sink``, then forwards it to ``inner``.

    A failing sink is logged and never stops the event from reaching the owner or the cycle
    from going on. If ``inner`` fails, the event is already recorded.
    """

    def __init__(self, sink: EventSink, inner: Notifier) -> None:
        self._sink = sink
        self._inner = inner

    def notify(self, event: Event) -> None:
        try:
            self._sink.record(event)
        except Exception:
            log.exception("could not write %s to the event log", event.kind.value)
        self._inner.notify(event)

    def ask_approval(self, task: Task, plan: Plan) -> None:
        self._inner.ask_approval(task, plan)
