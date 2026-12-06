"""Run id generation."""

import secrets
from collections.abc import Callable
from datetime import datetime


def new_run_id(now: datetime, rand: Callable[[], str]) -> str:
    """Return a run id like ``20261205-2110-a3f9`` from a timestamp and a random suffix."""
    return f"{now:%Y%m%d-%H%M}-{rand()}"


def random_suffix() -> str:
    """Return four random hex characters, the default run id suffix."""
    return secrets.token_hex(2)
