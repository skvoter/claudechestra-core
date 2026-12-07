"""What ships (sdist, wheel, GitHub's release archives) never contains `.development/`.

`.development/` (task and plan files) stays in git but is excluded from the sdist by
`[tool.hatch.build.targets.sdist]` and from `git archive` (which GitHub uses for release
archives) by `.development export-ignore` in `.gitattributes`.
"""

import io
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
UV = shutil.which("uv")
GIT = shutil.which("git")

pytestmark = pytest.mark.integration


def _development(names: list[str]) -> list[str]:
    return [n for n in names if ".development/" in n or n.endswith(".development")]


@pytest.mark.skipif(UV is None, reason="uv not installed")
def test_sdist_and_wheel_have_no_development_dir(tmp_path: Path) -> None:
    assert UV is not None
    subprocess.run(
        [UV, "build", "--out-dir", str(tmp_path)], cwd=ROOT, check=True, capture_output=True
    )
    [sdist] = tmp_path.glob("*.tar.gz")
    [wheel] = tmp_path.glob("*.whl")
    with tarfile.open(sdist) as tar:
        sdist_names = tar.getnames()
    with zipfile.ZipFile(wheel) as whl:
        wheel_names = whl.namelist()

    assert _development(sdist_names) == []
    assert _development(wheel_names) == []
    assert "claudechestra/models.py" in wheel_names
    assert any(n.endswith("/src/claudechestra/models.py") for n in sdist_names)
    assert any(n.endswith("/pyproject.toml") for n in sdist_names)


@pytest.mark.skipif(GIT is None, reason="git not installed")
def test_git_archive_has_no_development_dir() -> None:
    assert GIT is not None
    archive = subprocess.run(
        [GIT, "archive", "--format=tar", "--worktree-attributes", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        names = tar.getnames()

    assert _development(names) == []
    assert "src/claudechestra/models.py" in names
