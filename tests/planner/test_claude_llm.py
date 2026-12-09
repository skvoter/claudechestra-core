"""The real Claude API. Opt-in: `uv run pytest -m llm`; needs the key in the Keychain."""

from datetime import datetime
from pathlib import Path

import pytest

from claudechestra.config import DEFAULT_PLANNER_MODEL
from claudechestra.models import Task, TaskStatus
from claudechestra.notes.skills import EditNote, EditNoteInputs, FindNotes, WriteNote, apply_edit
from claudechestra.planner import make_claude_planner
from claudechestra.secrets import ANTHROPIC_API_KEY, KeyringSecretStore
from claudechestra.vault.kb import MarkdownKnowledgeBase
from tests.fake_module.skills import Echo

pytestmark = pytest.mark.llm


@pytest.fixture
def secrets() -> KeyringSecretStore:
    store = KeyringSecretStore()
    try:
        key = store.get(ANTHROPIC_API_KEY)
    except Exception as e:  # no usable keyring backend
        pytest.skip(f"Keychain unavailable: {type(e).__name__}")
    if not key:
        pytest.skip(f"no {ANTHROPIC_API_KEY} in the Keychain")
    return store


def test_real_api_plans_an_echo_step(tmp_path: Path, secrets: KeyringSecretStore) -> None:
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


def test_real_api_looks_up_a_note_and_plans_an_exact_edit(
    tmp_path: Path, secrets: KeyringSecretStore
) -> None:
    vault = tmp_path / "vault"
    note = vault / "KB" / "notes" / "Groceries for the week.md"
    note.parent.mkdir(parents=True)
    note.write_text("---\ntags: [shopping]\n---\n# Groceries\n\n- milk\n- bread\n- eggs\n")
    reader = MarkdownKnowledgeBase(vault)
    planner = make_claude_planner(secrets, DEFAULT_PLANNER_MODEL, tmp_path / "out", kb=reader)
    task = Task(
        id="Agent/Tasks/edit.md",
        title="Shopping list",
        body="In my note tagged shopping, change bread to rye bread.",
        status=TaskStatus.NEW,
        created=datetime(2026, 12, 9, 12, 0),
    )

    plan = planner.plan(task, [WriteNote(), FindNotes(), EditNote()], "20261209-1200-llm1")

    [step] = plan.steps
    assert step.skill == "notes.edit_note"
    inputs = EditNoteInputs.model_validate(step.inputs)
    assert inputs.path == "notes/Groceries for the week.md"
    edited = note.read_text()
    for edit in inputs.edits:
        edited = apply_edit(edited, edit)
    assert "- rye bread\n" in edited
    assert "- milk\n" in edited
    assert "- eggs\n" in edited
