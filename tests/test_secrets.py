from collections.abc import Iterator

import keyring
import pytest
from keyring.backend import KeyringBackend

from claudechestra.secrets import ANTHROPIC_API_KEY, KeyringSecretStore, SecretStore
from tests.fakes import FakeSecretStore


class MemoryKeyring(KeyringBackend):
    """A real keyring backend that keeps passwords in a dict."""

    priority = 1

    def __init__(self) -> None:
        self.set_properties_from_env()  # what the untyped base __init__ does
        self._store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        del self._store[(service, username)]


@pytest.fixture
def memory_keyring() -> Iterator[MemoryKeyring]:
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    try:
        yield backend
    finally:
        keyring.set_keyring(previous)


def test_keyring_store_returns_stored_secret(memory_keyring: MemoryKeyring) -> None:
    memory_keyring.set_password("claudechestra", ANTHROPIC_API_KEY, "sk-test")

    assert KeyringSecretStore().get(ANTHROPIC_API_KEY) == "sk-test"


def test_keyring_store_returns_none_for_missing_secret(memory_keyring: MemoryKeyring) -> None:
    assert KeyringSecretStore().get(ANTHROPIC_API_KEY) is None


def test_keyring_store_only_sees_its_own_service(memory_keyring: MemoryKeyring) -> None:
    memory_keyring.set_password("claudechestra", "name", "core")
    memory_keyring.set_password("other", "name", "other")

    assert KeyringSecretStore(service="other").get("name") == "other"
    assert KeyringSecretStore().get("name") == "core"


def test_fake_and_adapter_conform_to_protocol() -> None:
    stores: list[SecretStore] = [FakeSecretStore({"a": "1"}), KeyringSecretStore()]

    assert stores[0].get("a") == "1"
    assert stores[0].get("b") is None
