"""The ``SkillContext`` a step gets: KB writes scoped to the module, the command helper."""

import logging
import time
from pathlib import Path

import pytest

from claudechestra.interfaces import KnowledgeBase, RunContext, SkillContext
from claudechestra.runner.commands import CommandHelper
from claudechestra.runner.context import ScopedKnowledgeBase, StepContext
from claudechestra.runner.jail import JailedFiles, PathJail
from claudechestra.vault.kb import KBPathError, MarkdownKnowledgeBase
from tests.fakes import FakeModuleSettings, FakeRunLog


def ctx_for(out: Path) -> RunContext:
    return RunContext(run_id="r", task_id="Agent/Tasks/t.md", output_dir=out)


@pytest.fixture
def kb(tmp_path: Path) -> MarkdownKnowledgeBase:
    vault = tmp_path / "vault"
    (vault / "KB" / "other").mkdir(parents=True)
    (vault / "KB" / "other" / "mixing.md").write_text("# Mixing\nGain staging.\n")
    return MarkdownKnowledgeBase(vault)


def test_scoped_kb_writes_under_module_folder(kb: MarkdownKnowledgeBase) -> None:
    scoped = ScopedKnowledgeBase(kb, "fake")
    scoped.write("fake/notes/x.md", "# X\n")
    assert kb.read("fake/notes/x.md") == "# X\n"
    assert kb.touched_paths() == ["KB/fake/notes/x.md"]


@pytest.mark.parametrize(
    "path",
    [
        "other/x.md",
        "x.md",
        "fake",
        "fake/../other/x.md",
        "../fake/x.md",
        "/fake/x.md",
        "fakeish/x.md",
        "",
    ],
)
def test_scoped_kb_refuses_writes_outside_module_folder(
    kb: MarkdownKnowledgeBase, path: str
) -> None:
    scoped = ScopedKnowledgeBase(kb, "fake")
    with pytest.raises(KBPathError, match=r"KB/fake/"):
        scoped.write(path, "# X\n")
    assert kb.touched_paths() == []


def test_scoped_kb_reads_and_searches_all_of_kb(kb: MarkdownKnowledgeBase) -> None:
    scoped: KnowledgeBase = ScopedKnowledgeBase(kb, "fake")
    assert scoped.read("other/mixing.md").startswith("# Mixing")
    assert [n.path for n in scoped.search("gain")] == ["other/mixing.md"]
    assert [n.path for n in scoped.search("gain", scope="other")] == ["other/mixing.md"]


def test_step_context_exposes_only_the_skill_api(tmp_path: Path, kb: MarkdownKnowledgeBase) -> None:
    out = tmp_path / "out"
    out.mkdir()
    jail = PathJail([], out)
    files = JailedFiles(jail)
    log = logging.Logger("test")
    commands = CommandHelper(jail, FakeRunLog(ctx_for(out)), time.monotonic() + 60)
    settings = FakeModuleSettings()
    scoped = ScopedKnowledgeBase(kb, "fake")
    ctx: SkillContext = StepContext(
        settings=settings, files=files, kb=scoped, log=log, commands=commands
    )
    assert ctx.settings is settings
    assert ctx.files is files
    assert ctx.kb is scoped
    assert ctx.log is log
    assert ctx.commands is commands
    assert {f for f in vars(ctx)} == {"settings", "files", "kb", "log", "commands"}


def test_scoped_kb_search_passes_tags(kb: MarkdownKnowledgeBase, tmp_path: Path) -> None:
    (tmp_path / "vault" / "KB" / "other" / "tagged.md").write_text("# T\n\n#mix gain\n")
    scoped = ScopedKnowledgeBase(kb, "fake")
    assert [n.path for n in scoped.search("gain", tags=["mix"])] == ["other/tagged.md"]


def test_scoped_kb_lists_all_of_kb(kb: MarkdownKnowledgeBase) -> None:
    scoped: KnowledgeBase = ScopedKnowledgeBase(kb, "fake")
    assert [n.path for n in scoped.list_notes()] == ["other/mixing.md"]
    assert [n.path for n in scoped.list_notes("other")] == ["other/mixing.md"]
