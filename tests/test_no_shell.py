"""No shell anywhere in core (specs/safety.md: allowlist, not shell)."""

import ast
from pathlib import Path

import pytest

import claudechestra

SRC = Path(claudechestra.__file__).parent
_FORBIDDEN_OS_CALLS = ("system", "popen", "exec", "spawn")


def shell_uses(source: str) -> list[str]:
    """Lines that pass ``shell=`` other than ``False`` or call ``os.system``/``popen``/``exec*``."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            is_false = isinstance(kw.value, ast.Constant) and kw.value.value is False
            if kw.arg == "shell" and not is_false:
                found.append(f"{node.lineno}: shell=")
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "os"
            and func.attr.startswith(_FORBIDDEN_OS_CALLS)
        ):
            found.append(f"{node.lineno}: os.{func.attr}")
    return found


@pytest.mark.parametrize(
    "snippet",
    [
        "subprocess.run('ls', shell=True)",
        "subprocess.Popen(cmd, shell=flag)",
        "os.system('ls')",
        "os.popen('ls')",
        "os.execvp('ls', ['ls'])",
        "os.spawnl(os.P_WAIT, '/bin/ls')",
    ],
)
def test_detector_finds_shell_use(snippet: str) -> None:
    assert shell_uses(snippet)


def test_detector_allows_shell_false() -> None:
    assert shell_uses("subprocess.Popen(['ls'], shell=False)") == []


def test_no_shell_anywhere_in_src() -> None:
    files = sorted(SRC.rglob("*.py"))
    assert files
    found = {
        str(f.relative_to(SRC)): uses
        for f in files
        if (uses := shell_uses(f.read_text(encoding="utf-8")))
    }
    assert found == {}
