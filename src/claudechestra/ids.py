"""Run ids and task note names."""

import re
import secrets
import unicodedata
from collections.abc import Callable, Iterable
from datetime import datetime

_WORD = re.compile(r"[a-z0-9]+")
_NUMBER = re.compile(r"^(\d+)-")


def new_run_id(now: datetime, rand: Callable[[], str]) -> str:
    """Return a run id like ``20261205-2110-a3f9`` from a timestamp and a random suffix."""
    return f"{now:%Y%m%d-%H%M}-{rand()}"


def random_suffix() -> str:
    """Return four random hex characters, the default run id suffix."""
    return secrets.token_hex(2)


def slugify(text: str, *, max_words: int = 5, max_len: int = 40) -> str:
    """``[a-z0-9]`` words of ``text`` joined by ``-``; ``""`` if none. Safe as a file name part.

    At most ``max_words`` words; cut at a word boundary to fit ``max_len`` (a single longer
    word is cut hard).
    """
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = ""
    for word in _WORD.findall(ascii_text.lower())[:max_words]:
        candidate = f"{slug}-{word}" if slug else word
        if len(candidate) > max_len:
            return slug or word[:max_len]
        slug = candidate
    return slug


def task_note_name(number: int, created: datetime, slug: str) -> str:
    """``0007-20261209-1210-<slug>.md``: number, creation time (to the minute), slug."""
    return f"{number:04d}-{created:%Y%m%d-%H%M}-{slug}.md"


def next_task_number(names: Iterable[str]) -> int:
    """One more than the highest leading ``<digits>-`` number among ``names``, or 1."""
    numbers = [int(m.group(1)) for name in names if (m := _NUMBER.match(name))]
    return max(numbers, default=0) + 1
