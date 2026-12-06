from pathlib import Path

from pydantic import BaseModel

from claudechestra.interfaces import SkillContext
from claudechestra.models import Risk, SkillResult, StepPreview


class SayInputs(BaseModel):
    text: str


class NoInputs(BaseModel):
    pass


class Say:
    """Runs ``echo <text>`` through the command helper, so the run log records a command."""

    name = "ops.say"
    description = "Run echo with the given text."
    risk: Risk = "read"
    inputs: type[BaseModel] = SayInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        assert isinstance(inputs, SayInputs)
        return StepPreview(outputs=[], commands=[f"echo {inputs.text}"])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, SayInputs)
        result = ctx.commands.run("echo", [inputs.text])
        return SkillResult(outputs=[], message=f"echo exit {result.exit_code}")


class Wipe:
    """Declared ``destructive``: the runner must refuse it before anything runs."""

    name = "ops.wipe"
    description = "Pretend to delete things."
    risk: Risk = "destructive"
    inputs: type[BaseModel] = NoInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:  # pragma: no cover
        raise AssertionError("a destructive skill must never run")
