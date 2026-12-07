# 020 — Make the timeout child-kill test deterministic

## Context

`make check` on `develop` (after PR #20) failed once in a full run:

```
FAILED tests/runner/test_commands.py::test_timeout_kills_the_tools_own_children
FileNotFoundError: .../test_timeout_kills_the_tools_o0/out/pid
```

The same test passed 5 times out of 5 when run on its own. The test (`tests/runner/test_commands.py`, around line 247) runs a wrapper script `sleep 300 & echo $! > "$1"; wait` through `CommandHelper` with `budget_s=1` and then reads the pid file the wrapper wrote. Under full-suite load the 1 s budget can expire before `sh` has started and written the pid file. The helper then kills the process group as designed, and `pid_file.read_text()` fails. The test's real claim, that a timeout kills the tool's own children too (`../claudechestra-develop/specs/safety.md`, Runner limits), is not checked in that case.

The deadline is also computed in `helper()` as `time.monotonic() + budget_s`, before the run starts, so setup time eats into the budget too.

This is a test bug, not a runner bug: nothing suggests the process-group kill is broken. CI runs `make check` on every push, so a flaky test makes CI fail at random and hides real failures. Fix it before the Phase 1b work.

## Reasoning

Options considered:
- **Raise the budget** (e.g. 5 s): makes the race rarer but keeps it, and slows the test. Rejected as the only fix.
- **Make the test wait for the child to exist before the budget can matter**: the wrapper writes the pid and then blocks. The test does not rely on wall-clock ordering between "pid written" and "deadline hit". Chosen.

Concrete approach (the executing agent may choose another one with the same property):
- The wrapper writes the child's pid, then blocks on `wait`. The test starts the run in a thread with a budget that is generous for starting (e.g. 5 s) and waits for the pid file to appear (polling with its own bound, e.g. 10 s). Once the file exists it does not need to cut the budget: the helper's timeout fires on its own. Then it asserts `timed_out` and that the child is gone.
- Or hand the helper a deadline taken from an injected clock if `CommandHelper` already takes one. Do not add a clock parameter to production code just for this test unless it is a simple constructor argument.

Also grep the suite for the same pattern (a short `budget_s`/timeout plus a file or side effect the test then reads) and fix any others the same way. `test_timeout_*` tests that only assert `timed_out` are fine.

## Implementation

### Files

```
tests/runner/test_commands.py
```

No production code change expected. If the investigation shows a real runner bug (e.g. children surviving the kill), stop and update the plan for review.

### Tests

- The rewritten `test_timeout_kills_the_tools_own_children` still fails if the process-group kill is removed. Check this by temporarily breaking the kill locally (do not commit that) and note it in the PR.
- Stress check: run the test under load, e.g. `uv run pytest -q tests/runner/test_commands.py -k timeout_kills --count 50` if `pytest-repeat` is already available, or a shell loop of 50 runs alongside a full `make test`. Do not add a new dev dependency just for this; the loop is fine. Report the numbers in the PR.

## Acceptance criteria

- The test no longer depends on `sh` starting within a fixed wall-clock budget.
- It still fails when children are not killed (checked by hand).
- 50 stressed runs pass; `make check` passes three times in a row.
- PR into `develop`.

## Out of scope

- Changing runner timeout semantics.
- Adding `pytest-repeat`, `pytest-xdist` or other test tooling.

## Open questions

None.
