from pathlib import Path

from pydantic import BaseModel

from claudechestra.interfaces import SkillContext
from claudechestra.models import Risk, SkillResult, StepPreview


class NoInputs(BaseModel):
    pass


class _NetSkill:
    description = "Reaches the network (fake)."
    risk: Risk = "read"
    inputs: type[BaseModel] = NoInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        return SkillResult(outputs=[], message="done")


class Peek(_NetSkill):
    name = "net.peek"


class Fetch(_NetSkill):
    name = "net.fetch"
