from pathlib import Path

from pydantic import BaseModel

from claudechestra.interfaces import SkillContext
from claudechestra.models import Risk, SkillResult, StepPreview


class EchoInputs(BaseModel):
    text: str


class Echo:
    """Writes the given text to ``echo.txt`` in the run's output dir."""

    name = "fake.echo"
    description = "Write the given text to echo.txt in the output dir."
    risk: Risk = "write"
    inputs: type[BaseModel] = EchoInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[str(output_dir / "echo.txt")], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, EchoInputs)
        path = ctx.files.write_new(ctx.files.output_path("echo.txt"), inputs.text)
        return SkillResult(outputs=[str(path)], message=inputs.text)
