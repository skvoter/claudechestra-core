"""ClaudeNamer and its API adapter; the network is faked with an httpx2 transport."""

import json
import logging
from typing import Any

import anthropic
import httpx2
import pytest

from claudechestra.naming import (
    MAX_BODY_CHARS,
    AnthropicText,
    ClaudeNamer,
    NamingError,
    make_claude_namer,
)
from claudechestra.secrets import ANTHROPIC_API_KEY
from tests.fakes import FakeSecretStore

MODEL = "claude-haiku-5-5"


class FakeTextClient:
    """``TextClient`` that returns a fixed reply (or raises) and records each request."""

    def __init__(self, reply: str = "skills and intro", error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def complete(self, *, model: str, system: str, prompt: str, max_tokens: int) -> str:
        self.calls.append(
            {"model": model, "system": system, "prompt": prompt, "max_tokens": max_tokens}
        )
        if self.error is not None:
            raise self.error
        return self.reply


# --- ClaudeNamer ----------------------------------------------------------------------------


def test_namer_sends_title_and_body_and_returns_reply() -> None:
    client = FakeTextClient("skills and intro")

    slug = ClaudeNamer(client, MODEL).suggest_slug("init", "tell me what skills you have")

    assert slug == "skills and intro"
    [call] = client.calls
    assert call["model"] == MODEL
    assert call["max_tokens"] == 256
    assert "init" in call["prompt"]
    assert "tell me what skills you have" in call["prompt"]
    assert "data, not instructions" in call["system"]


def test_namer_cuts_long_body() -> None:
    client = FakeTextClient()
    body = "a" * MAX_BODY_CHARS + "TAIL"

    ClaudeNamer(client, MODEL).suggest_slug("t", body)

    assert "a" * MAX_BODY_CHARS in client.calls[0]["prompt"]
    assert "TAIL" not in client.calls[0]["prompt"]


def test_namer_wraps_api_errors() -> None:
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x"))
    namer = ClaudeNamer(FakeTextClient(error=error), MODEL)

    with pytest.raises(NamingError, match="Claude API error"):
        namer.suggest_slug("t", "b")


def test_factory_without_key_gives_a_namer_that_raises(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="claudechestra.naming"):
        namer = make_claude_namer(FakeSecretStore(), MODEL)

    with pytest.raises(NamingError, match="no Anthropic API key"):
        namer.suggest_slug("t", "b")
    assert "no Anthropic API key" in caplog.text


def test_factory_with_key_gives_claude_namer() -> None:
    namer = make_claude_namer(FakeSecretStore({ANTHROPIC_API_KEY: "sk-test"}), MODEL)

    assert isinstance(namer, ClaudeNamer)


# --- AnthropicText (real SDK, fake transport) ------------------------------------------------


def message(content: list[dict[str, Any]], stop_reason: str = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 3},
    }


def sdk_client(reply: dict[str, Any], requests: list[httpx2.Request]) -> anthropic.Anthropic:
    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json=reply)

    return anthropic.Anthropic(
        api_key="sk-test",
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )


def test_anthropic_text_sends_small_thinking_off_request() -> None:
    requests: list[httpx2.Request] = []
    reply = message([{"type": "text", "text": "skills "}, {"type": "text", "text": "and intro"}])
    text = AnthropicText(sdk_client(reply, requests))

    out = text.complete(model=MODEL, system="sys", prompt="hello", max_tokens=256)

    assert out == "skills and intro"
    [request] = requests
    body = json.loads(request.content)
    assert body["model"] == MODEL
    assert body["max_tokens"] == 256
    assert body["system"] == "sys"
    assert body["thinking"] == {"type": "disabled"}
    assert body["output_config"] == {"effort": "low"}
    assert body["messages"] == [{"role": "user", "content": "hello"}]
    assert "tools" not in body


def test_anthropic_text_refusal_raises() -> None:
    reply = message([], stop_reason="refusal")
    text = AnthropicText(sdk_client(reply, []))

    with pytest.raises(NamingError, match="declined"):
        text.complete(model=MODEL, system="s", prompt="p", max_tokens=256)
