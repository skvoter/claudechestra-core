"""Task-note fixtures shared by the store and reader tests."""

import os
from datetime import datetime, timedelta
from pathlib import Path

NOW = datetime(2026, 12, 20, 12, 0)


def note_text(status: str, title: str = "A task") -> str:
    return (
        f"---\nstatus: {status}\ncreated: 2026-12-05T21:10\nrun_id:\nplan_sha:\n---\n"
        f"# {title}\n\nDo something.\n\n## Plan\n\n## Result\n"
    )


def put(vault: Path, rel: str, text: str) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


def read(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as f:
        return f.read()


def age(path: Path, days: float, now: datetime = NOW) -> None:
    ts = (now - timedelta(days=days)).timestamp()
    os.utime(path, (ts, ts))
