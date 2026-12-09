"""A real KB under ``tmp_path`` with the ``notes`` module's scoped view, for skill tests."""

import logging
import time
from pathlib import Path

from claudechestra.interfaces import RunContext, SkillContext
from claudechestra.modules.loader import RawSettings
from claudechestra.runner.commands import CommandHelper
from claudechestra.runner.context import ScopedKnowledgeBase, StepContext
from claudechestra.runner.jail import JailedFiles, PathJail
from claudechestra.vault.kb import MarkdownKnowledgeBase
from tests.fakes import FakeRunLog


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.kb = MarkdownKnowledgeBase(tmp_path / "vault")
        self.kb_root = tmp_path / "vault" / "KB"
        self.kb_root.mkdir(parents=True)
        jail = PathJail([], self.out)
        run = RunContext(run_id="r", task_id="Agent/Tasks/t.md", output_dir=self.out)
        self.ctx: SkillContext = StepContext(
            settings=RawSettings(),
            files=JailedFiles(jail),
            kb=ScopedKnowledgeBase(self.kb, "notes"),
            log=logging.Logger("test"),
            commands=CommandHelper(jail, FakeRunLog(run), time.monotonic() + 60),
        )
