"""Builds throwaway module packages in ``tmp_path`` for loader tests."""

import json
import textwrap
from collections.abc import Sequence
from importlib.metadata import EntryPoint
from itertools import count
from pathlib import Path

import pytest

from claudechestra.modules.loader import ENTRY_POINT_GROUP

_ids = count()

INIT = """\
from claudechestra import ModuleRef

module = ModuleRef(package="{pkg}")
"""

SKILLS = """\
from pathlib import Path

from pydantic import BaseModel

from claudechestra.models import SkillResult, StepPreview


class Inputs(BaseModel):
    text: str


class Download:
    name = "mod.download"
    description = "Download."
    risk = "read"
    inputs = Inputs

    def preview(self, inputs, output_dir):
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx, inputs):
        return SkillResult(outputs=[], message="")


class Echo:
    name = {skill_name!r}
    description = "Echo."
    risk = {skill_risk!r}
    inputs = {inputs}

    def preview(self, inputs, output_dir):
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx, inputs):
        return SkillResult(outputs=[], message="")
"""


def manifest(
    module_id: str,
    pkg: str,
    *,
    core: str = ">=0.1,<0.3",
    risk: str = "write",
    system: Sequence[str] = (),
    settings: str = "",
    extra: str = "",
) -> str:
    """A manifest with one ``echo`` skill; ``extra`` is appended (e.g. more ``[[skills]]``)."""
    return textwrap.dedent(f"""\
        [module]
        id = "{module_id}"
        name = "claudechestra-{module_id}"
        version = "1.2.3"
        core = "{core}"
        description = "Test module"

        [requirements]
        system = {json.dumps(list(system))}

        [settings]
        {settings}

        [[skills]]
        name = "echo"
        entry = "{pkg}.skills:Echo"
        risk = "{risk}"
        """) + textwrap.dedent(extra.format(pkg=pkg))


class ModuleFactory:
    """Writes a uniquely named module package and returns its entry point."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def __call__(
        self,
        module_id: str = "mod",
        *,
        ep_name: str | None = None,
        core: str = ">=0.1,<0.3",
        risk: str = "write",
        system: Sequence[str] = (),
        settings: str = "",
        extra: str = "",
        skill_name: str | None = None,
        skill_risk: str | None = None,
        inputs: str = "Inputs",
        init: str | None = INIT,
        skills: str | None = SKILLS,
        manifest_text: str | None = None,
        write_manifest: bool = True,
    ) -> EntryPoint:
        pkg = f"cc_testmod_{next(_ids)}"
        pkg_dir = self.root / pkg
        pkg_dir.mkdir()
        (pkg_dir / "__init__.py").write_text((init or "").format(pkg=pkg))
        if skills is not None:
            (pkg_dir / "skills.py").write_text(
                skills.format(
                    skill_name=skill_name or f"{module_id}.echo",
                    skill_risk=skill_risk or risk,
                    inputs=inputs,
                )
            )
        if write_manifest:
            text = manifest_text or manifest(
                module_id, pkg, core=core, risk=risk, system=system, settings=settings, extra=extra
            )
            (pkg_dir / "claudechestra.toml").write_text(text)
        return EntryPoint(name=ep_name or module_id, value=f"{pkg}:module", group=ENTRY_POINT_GROUP)


@pytest.fixture
def make_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleFactory:
    monkeypatch.syspath_prepend(str(tmp_path))
    return ModuleFactory(tmp_path)
