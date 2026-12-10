"""``install_agent`` and ``uninstall_agent`` against the real ``launchctl`` (macOS only).

The agent is a throwaway (``com.claudechestra.test-<random>`` running ``/usr/bin/true``,
plist in a temp folder), never the daemon's ``com.claudechestra.core``.
"""

import os
import shutil
import sys
import time
import uuid
from pathlib import Path

import pytest

from claudechestra.process import SubprocessRunner
from claudechestra.service import AgentSpec, install_agent, uninstall_agent

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "darwin", reason="launchd is macOS only"),
    pytest.mark.skipif(shutil.which("launchctl") is None, reason="launchctl not found"),
]


def test_install_and_uninstall_a_throwaway_agent(tmp_path: Path) -> None:
    label = f"com.claudechestra.test-{uuid.uuid4().hex[:8]}"
    spec = AgentSpec(
        label=label, program_arguments=["/usr/bin/true"], log_path=tmp_path / "logs/launchd.log"
    )
    agents = tmp_path / "agents"
    uid = os.getuid()
    runner = SubprocessRunner(timeout_s=60)

    def loaded() -> bool:
        return runner.run(["launchctl", "print", f"gui/{uid}/{label}"]).exit_code == 0

    def gone(timeout_s: float = 5) -> bool:
        """launchd can take a moment to drop a job after ``bootout`` returns (seen once)."""
        deadline = time.monotonic() + timeout_s
        while loaded():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.1)
        return True

    try:
        first = install_agent(spec, agents, uid, runner)
        assert first.error is None
        assert first.action == "installed"
        assert loaded()

        again = install_agent(spec, agents, uid, runner)
        assert (again.action, again.error) == ("unchanged", None)

        changed = spec.model_copy(update={"program_arguments": ["/usr/bin/true", "changed"]})
        updated = install_agent(changed, agents, uid, runner)
        assert (updated.action, updated.error) == ("updated", None)
        assert loaded()

        removed = uninstall_agent(label, agents, uid, runner)
        assert (removed.action, removed.error) == ("removed", None)
        assert gone()
        assert not (agents / f"{label}.plist").exists()
    finally:
        runner.run(["launchctl", "bootout", f"gui/{uid}/{label}"])
