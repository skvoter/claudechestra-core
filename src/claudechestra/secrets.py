"""Secrets from the macOS Keychain. The only module that imports `keyring`."""

from typing import Protocol

import keyring

ANTHROPIC_API_KEY = "anthropic_api_key"


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...


class KeyringSecretStore:
    """Reads secrets via `keyring`: service is the app, account is the secret name."""

    def __init__(self, service: str = "claudechestra") -> None:
        self._service = service

    def get(self, name: str) -> str | None:
        return keyring.get_password(self._service, name)
