"""The real Claude API. Opt-in: `uv run pytest -m llm`; needs the key in the Keychain."""

from datetime import datetime
from pathlib import Path

import pytest

from claudechestra.config import DEFAULT_PLANNER_MODEL
from claudechestra.models import Task, TaskStatus
from claudechestra.planner import make_claude_planner
from claudechestra.secrets import ANTHROPIC_API_KEY, KeyringSecretStore
from tests.fake_module.skills import Echo

pytestmark = pytest.mark.llm


def test_real_api_plans_an_echo_step(tmp_path: Path) -> None:
    secrets = KeyringSecretStore()
    try:
        key = secrets.get(ANTHROPIC_API_KEY)
    except Exception as e:  # no usable keyring backend
        pytest.skip(f"Keychain unavailable: {type(e).__name__}")
    if not key:
        pytest.skip(f"no {ANTHROPIC_API_KEY} in the Keychain")

    planner = make_claude_planner(secrets, DEFAULT_PLANNER_MODEL, tmp_path)
    task = Task(
        id="Agent/Tasks/hello.md",
        title="Say hello",
        body="Write the text 'hello world' to a file.",
        status=TaskStatus.NEW,
        created=datetime(2026, 12, 6, 12, 0),
    )

    plan = planner.plan(task, [Echo()], "20261206-1200-llm0")

    assert plan.steps
    assert all(step.skill == "fake.echo" for step in plan.steps)
    assert plan.steps[0].risk == "write"
