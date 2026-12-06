"""Reusable in-memory fakes for core Protocols."""


class FakeSecretStore:
    """Dict-backed `SecretStore`."""

    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        self._secrets = dict(secrets or {})

    def get(self, name: str) -> str | None:
        return self._secrets.get(name)
