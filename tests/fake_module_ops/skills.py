import time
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


class Wait:
    """Writes ``started`` to its output dir, then waits (up to 30 s) for a ``release`` file there.

    The run happens in a spawned child process, so a test can only pause it through files.
    """

    name = "ops.wait"
    description = "Wait until released."
    risk: Risk = "write"
    inputs: type[BaseModel] = NoInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[str(output_dir / "started")], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        started = ctx.files.write_new(ctx.files.output_path("started"), "")
        release = ctx.files.output_path("release")
        deadline = time.monotonic() + 30
        while not release.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        return SkillResult(outputs=[str(started)], message="released")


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
