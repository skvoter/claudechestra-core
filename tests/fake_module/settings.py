from pydantic import BaseModel, ConfigDict


class FakeSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    greeting: str
    repeat: int = 1
