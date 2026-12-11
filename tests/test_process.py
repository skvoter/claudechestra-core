"""``SubprocessRunner``: no shell, exit code and output tail, missing tool, timeout."""

import sys

from claudechestra.process import SubprocessRunner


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


def test_subprocess_runner_times_out() -> None:
    result = SubprocessRunner(timeout_s=0.2).run(
        [sys.executable, "-c", "import time; time.sleep(5)"]
    )
    assert result.exit_code == 124
    assert "timed out" in result.output
