from pathlib import Path

from pydantic import BaseModel

from claudechestra.interfaces import SkillContext
from claudechestra.models import Risk, SkillResult, StepPreview


class NoopInputs(BaseModel):
    pass


class Noop:
    name = "seed.noop"
    description = "Does nothing."
    risk: Risk = "read"
    inputs: type[BaseModel] = NoopInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        return SkillResult(outputs=[], message="")
