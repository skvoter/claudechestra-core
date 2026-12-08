"""The real Claude API for task naming. Opt-in: `uv run pytest -m llm`; needs the Keychain key."""

import pytest

from claudechestra.config import DEFAULT_NAMER_MODEL
from claudechestra.ids import slugify
from claudechestra.naming import make_claude_namer
from claudechestra.secrets import ANTHROPIC_API_KEY, KeyringSecretStore

pytestmark = pytest.mark.llm


def test_real_api_suggests_a_usable_slug() -> None:
    secrets = KeyringSecretStore()
    try:
        key = secrets.get(ANTHROPIC_API_KEY)
    except Exception as e:  # no usable keyring backend
        pytest.skip(f"Keychain unavailable: {type(e).__name__}")
    if not key:
        pytest.skip(f"no {ANTHROPIC_API_KEY} in the Keychain")

    reply = make_claude_namer(secrets, DEFAULT_NAMER_MODEL).suggest_slug(
        "init", "Master beat_042 for Bandcamp: -14 LUFS, 24-bit WAV and 320 MP3."
    )

    assert slugify(reply), reply
