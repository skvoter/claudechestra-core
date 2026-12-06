"""The ``SkillContext`` a step gets: KB writes scoped to the module, no commands yet."""

import logging
from pathlib import Path

import pytest

from claudechestra.interfaces import KnowledgeBase, SkillContext
from claudechestra.runner.context import NoCommands, ScopedKnowledgeBase, StepContext
from claudechestra.runner.jail import JailedFiles, PathJail
from claudechestra.vault.kb import KBPathError, MarkdownKnowledgeBase
from tests.fakes import FakeModuleSettings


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


def test_no_commands_until_task_011() -> None:
    with pytest.raises(NotImplementedError, match="011"):
        NoCommands().run("echo", ["hi"])


def test_step_context_exposes_only_the_skill_api(tmp_path: Path, kb: MarkdownKnowledgeBase) -> None:
    out = tmp_path / "out"
    out.mkdir()
    files = JailedFiles(PathJail([], out))
    log = logging.Logger("test")
    settings = FakeModuleSettings()
    scoped = ScopedKnowledgeBase(kb, "fake")
    ctx: SkillContext = StepContext(
        settings=settings, files=files, kb=scoped, log=log, commands=NoCommands()
    )
    assert ctx.settings is settings
    assert ctx.files is files
    assert ctx.kb is scoped
    assert ctx.log is log
    assert isinstance(ctx.commands, NoCommands)
    assert {f for f in vars(ctx)} == {"settings", "files", "kb", "log", "commands"}
