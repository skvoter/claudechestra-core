"""Small skills for planner tests, next to the fake module's `Echo`."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from claudechestra.interfaces import SkillContext
from claudechestra.models import Risk, SkillResult, StepPreview


class WipeInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    keep_hidden: bool = True


class Wipe:
    """A destructive skill whose module id has a dash; its inputs forbid extra fields."""

    name = "audio-tools.wipe_dir"
    description = "Delete the files in a directory."
    risk: Risk = "destructive"
    inputs: type[BaseModel] = WipeInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        assert isinstance(inputs, WipeInputs)
        return StepPreview(outputs=[], commands=[f"rm -r {inputs.path}"])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        raise NotImplementedError


class BrokenPreview:
    """A skill whose preview fails."""

    name = "fake.broken"
    description = "Always fails to preview."
    risk: Risk = "read"
    inputs: type[BaseModel] = WipeInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        raise RuntimeError("preview exploded")

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        raise NotImplementedError


class Named:
    """A skill that only has a name, for tool-name tests."""

    description = "Does nothing."
    risk: Risk = "read"
    inputs: type[BaseModel] = WipeInputs

    def __init__(self, name: str) -> None:
        self.name = name

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        raise NotImplementedError
