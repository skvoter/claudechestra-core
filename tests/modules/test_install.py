"""``module add`` sources: parsing, the ``uv`` command line and the subprocess runner."""

import subprocess
import sys
from pathlib import Path

import pytest

from claudechestra.modules.install import (
    InstallSource,
    SubprocessRunner,
    install_argv,
    parse_source,
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "claudechestra-x"
    path.mkdir()
    (path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    return path


@pytest.mark.parametrize(
    ("spec", "target"),
    [
        (
            "github:skvoter/claudechestra-audio-mastering",
            "git+https://github.com/skvoter/claudechestra-audio-mastering",
        ),
        ("github:a.b/c_d-e@v0.1.0", "git+https://github.com/a.b/c_d-e@v0.1.0"),
        ("github:a/b@main", "git+https://github.com/a/b@main"),
    ],
)
def test_github_source(tmp_path: Path, spec: str, target: str) -> None:
    assert parse_source(spec, tmp_path) == InstallSource(kind="github", target=target, label=spec)


def test_path_source_is_resolved_against_cwd(tmp_path: Path, project: Path) -> None:
    source = parse_source("path:claudechestra-x", tmp_path)
    assert source == InstallSource(kind="path", target=str(project), label="path:claudechestra-x")
    assert parse_source(f"path:{project}/", tmp_path / "elsewhere").target == str(project)


@pytest.mark.parametrize(
    ("spec", "why"),
    [
        ("github:a", "github:<owner>/<repo>"),
        ("github:a/b/c", "github:<owner>/<repo>"),
        ("github:-a/b", "github:<owner>/<repo>"),
        ("github:a/b@-x", "ref"),
        ("github:a/b@x y", "ref"),
        ("github:a/b@", "ref"),
        ("http://github.com/a/b", "github:<owner>/<repo> or path:<dir>"),
        ("a/b", "github:<owner>/<repo> or path:<dir>"),
        ("path:missing", "not a folder"),
        ("path:", "not a folder"),
    ],
)
def test_bad_sources(tmp_path: Path, spec: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_source(spec, tmp_path)


def test_path_without_pyproject_is_refused(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    with pytest.raises(ValueError, match=r"no pyproject\.toml"):
        parse_source("path:plain", tmp_path)


def test_install_argv(tmp_path: Path, project: Path) -> None:
    github = parse_source("github:a/b@v1", tmp_path)
    assert install_argv(github, "/py") == [
        "uv",
        "pip",
        "install",
        "--python",
        "/py",
        "git+https://github.com/a/b@v1",
    ]
    local = parse_source("path:claudechestra-x", tmp_path)
    assert install_argv(local, "/py") == [
        "uv",
        "pip",
        "install",
        "--python",
        "/py",
        "-e",
        str(project),
    ]


def test_subprocess_runner_returns_exit_code_and_output_tail() -> None:
    runner = SubprocessRunner()
    ok = runner.run(
        [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"]
    )
    assert ok.exit_code == 0
    assert "out" in ok.output
    assert "err" in ok.output
    failed = runner.run(
        [sys.executable, "-c", "print('\\n'.join(map(str, range(80)))); raise SystemExit(3)"]
    )
    assert failed.exit_code == 3
    assert failed.output.splitlines() == [str(i) for i in range(30, 80)]


def test_subprocess_runner_missing_tool() -> None:
    result = SubprocessRunner().run(["claudechestra-no-such-tool-xyz"])
    assert result.exit_code == 127
    assert "not found" in result.output


def test_python_dash_m_runs_the_cli() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "claudechestra", "--version"], capture_output=True, text=True
    )
    assert proc.returncode == 0
    assert proc.stdout.startswith("claudechestra ")


def test_subprocess_runner_times_out() -> None:
    result = SubprocessRunner(timeout_s=0.2).run(
        [sys.executable, "-c", "import time; time.sleep(5)"]
    )
    assert result.exit_code == 124
    assert "timed out" in result.output
