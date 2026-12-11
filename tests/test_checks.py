"""``check`` support: the context a skill's ``check`` gets, and how a check is run."""

from pathlib import Path

import pytest

from claudechestra import CheckContext, CheckedSkill
from claudechestra.checks import NO_NOTES, ReadOnlyKnowledge, StepCheckContext, run_check
from tests.fakes import (
    BrokenCheckSkill,
    CheckedInputs,
    CheckedPathSkill,
    FakeKnowledgeReader,
    FakeModuleSettings,
    NameTextInputs,
    WriteFileSkill,
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "Bounces"
    (root / "EP").mkdir(parents=True)
    (root / "song.wav").write_bytes(b"RIFF")
    return root


def context(root: Path, kb: FakeKnowledgeReader | None = None) -> StepCheckContext:
    return StepCheckContext(
        settings=FakeModuleSettings(allowed=str(root)),
        kb=ReadOnlyKnowledge(kb or FakeKnowledgeReader({"fake/profiles/default.md": "x"})),
        read_roots=(root,),
    )


# --- exists -----------------------------------------------------------------------------------


def test_exists_true_for_a_file_and_a_folder_in_a_read_root(root: Path) -> None:
    ctx = context(root)
    assert ctx.exists(root / "song.wav")
    assert ctx.exists(str(root / "EP"))


def test_exists_false_for_a_missing_file(root: Path) -> None:
    assert not context(root).exists(root / "gone.wav")


def test_exists_false_outside_every_read_root(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("s")
    assert not context(root).exists(outside)


def test_exists_false_for_a_dotdot_escape(root: Path, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("s")
    assert not context(root).exists(f"{root}/../secret.txt")


def test_exists_false_for_a_symlink_out(root: Path, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("s")
    (root / "link.txt").symlink_to(tmp_path / "secret.txt")
    assert not context(root).exists(root / "link.txt")


@pytest.mark.parametrize("path", ["song.wav", "~/song.wav", ""])
def test_exists_false_for_relative_and_tilde_paths(root: Path, path: str) -> None:
    assert not context(root).exists(path)


def test_context_satisfies_the_protocol(root: Path) -> None:
    ctx: CheckContext = context(root)
    assert ctx.settings == FakeModuleSettings(allowed=str(root))


# --- read-only KB -----------------------------------------------------------------------------


def test_read_only_knowledge_forwards_reads_and_has_no_write() -> None:
    reader = FakeKnowledgeReader({"fake/profiles/warm.md": "#warm"})
    kb = ReadOnlyKnowledge(reader)
    assert kb.read("fake/profiles/warm.md") == "#warm"
    assert [n.path for n in kb.list_notes("fake")] == ["fake/profiles/warm.md"]
    assert [n.path for n in kb.search("warm")] == ["fake/profiles/warm.md"]
    assert not hasattr(kb, "write")


# --- run_check --------------------------------------------------------------------------------


def test_checked_skill_protocol_is_runtime_checkable() -> None:
    assert isinstance(CheckedPathSkill(), CheckedSkill)
    assert not isinstance(WriteFileSkill(), CheckedSkill)


def test_run_check_passes_a_skill_without_check(root: Path) -> None:
    inputs = NameTextInputs(name="a.txt")
    assert run_check(WriteFileSkill(), inputs, context(root)) is None


def test_run_check_passes_a_valid_step(root: Path) -> None:
    inputs = CheckedInputs(path=str(root / "song.wav"))
    assert run_check(CheckedPathSkill(), inputs, context(root)) is None


def test_run_check_returns_the_refusal_message(root: Path) -> None:
    inputs = CheckedInputs(path=str(root / "song.wav"), profile="warm")
    message = run_check(CheckedPathSkill(), inputs, context(root))
    assert message == "no profile 'warm'; profiles: default"


def test_run_check_reports_other_exceptions(root: Path) -> None:
    message = run_check(BrokenCheckSkill(), CheckedInputs(path="/x"), context(root))
    assert message == "check failed: RuntimeError: check exploded"


def test_no_notes_is_an_empty_reader() -> None:
    assert NO_NOTES.search("x") == []
    assert NO_NOTES.list_notes() == []
    with pytest.raises(FileNotFoundError):
        NO_NOTES.read("a.md")
