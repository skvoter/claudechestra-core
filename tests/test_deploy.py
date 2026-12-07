"""The launchd plist template (deploy/) is a valid plist with the agreed keys."""

import plistlib
from pathlib import Path
from typing import Any

PLIST = Path(__file__).resolve().parents[1] / "deploy" / "com.claudechestra.core.plist"
SYSTEM_PATH = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def load(text: str | None = None) -> dict[str, Any]:
    data = plistlib.loads((text or PLIST.read_text()).encode())
    assert isinstance(data, dict)
    return data


def test_plist_keys() -> None:
    data = load()

    assert data["Label"] == "com.claudechestra.core"
    assert data["ProgramArguments"][-1] == "run"
    assert data["RunAtLoad"] is True
    assert data["KeepAlive"] == {"SuccessfulExit": False}
    assert data["ProcessType"] == "Background"
    assert data["ThrottleInterval"] == 60
    assert "ExitTimeOut" not in data


def test_plist_path_finds_homebrew_tools() -> None:
    path = load()["EnvironmentVariables"]["PATH"].split(":")

    assert path == SYSTEM_PATH


def test_rendered_plist_has_absolute_paths_only(tmp_path: Path) -> None:
    text = PLIST.read_text()
    rendered = text.replace("__HOME__", "/Users/me").replace("__CORE__", "/Users/me/core")

    data = load(rendered)

    assert "__" not in rendered
    assert data["ProgramArguments"][0] == "/Users/me/core/.venv/bin/claudechestra"
    for key in ("StandardOutPath", "StandardErrorPath"):
        assert data[key] == "/Users/me/Library/Logs/claudechestra/launchd.log"
