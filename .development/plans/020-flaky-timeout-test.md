# Plan 020 — Make the timeout tests deterministic

## Summary

`test_timeout_kills_the_tools_own_children` failed once under full-suite load: its 1 s budget ran out before `sh` had started the wrapper and written the child's pid file, so the test crashed on a missing file and never checked its real claim. The investigation found **two more tests with the same race** in `tests/runner/test_local.py`. Both have a short runner timeout, and the runner starts the run in a `multiprocessing` "spawn" child (a fresh Python interpreter), which can take more than 1–3 s under load:

| Test | Budget | What breaks if start-up is slow |
|---|---|---|
| `test_commands.py::test_timeout_kills_the_tools_own_children` | helper 1 s | the pid file is never written → `FileNotFoundError` |
| `test_local.py::test_safety_timeout_kills_child_and_fails` | runner 1 s | the timeout fires before `StepStarted`, so the error lacks `"during step 1 (fake.sleep)"` → assertion fails |
| `test_local.py::test_command_helper_shares_the_run_deadline` | runner 3 s | the runner kills the child before the helper's own timeout fires → `status == "failed"`, not `"done"` |

`test_command_past_deadline_is_killed_and_logged` (0.5 s) only asserts `timed_out` and the log line, so it holds whatever the start-up time. It stays as is.

No production code changes: the runner and helper behave correctly. The tests assume that start-up fits in a fixed wall-clock budget.

## Approach: grow the budget until the precondition held

`proc.wait(timeout)` is a real-time wait, so an injected clock cannot replace it (the helper's `clock` parameter only decides whether to start at all). Instead, each of the three tests runs its scenario with **growing budgets** (`1, 2, 4, 8` s; `3, 6, 12` s for the third) and uses the first attempt in which the **precondition** held:
- the pid file exists (the child was started before the kill);
- a step was reported started (`"during step 1"` present, or the `StepStarted`-driven log entry exists);
- the helper's timeout fired (a `"… timed out"` command entry in the log).

Then it makes the test's real assertions on that attempt. If no attempt meets the precondition, the test fails with a clear message ("wrapper never started within 8 s"), not a crash.

This is deterministic in the sense that matters. When the code is correct, some attempt always meets the precondition and the assertions pass. When the code is broken (children survive, wrong message, wrong status), the assertions fail on that attempt. Normal runs use the first, short budget, so the suite does not get slower. Only a loaded machine retries.

A shared helper `retry_with_budgets(budgets, attempt) -> T` would be used by two files. Per the rule of three it stays as a small local loop in each test, or one tiny function in `tests/runner/__init__`-adjacent `tests/runner/timing.py` if it reads better. [Guess] a local loop; decide while writing.

Each attempt runs in a fresh output dir, because the runner refuses an existing output dir (`test_local.py`: "output dir already exists").

## Steps

1. **Prove the race**. Run each of the three tests 30 times in a loop while `make test` runs in parallel, and record the failure counts (before numbers for the PR).
2. **Prove each test still catches the bug it is for** (done by hand, not committed):
   - comment out the final `_kill_group(proc, SIGKILL)` and the SIGTERM group kill in `CommandHelper._execute` (use a plain `proc.kill()`): the child survives → test 1 must fail;
   - break `_with_step` to drop the step label → test 2 must fail;
   - make the helper ignore the deadline → test 3 must fail.
   Note the results in the PR.
3. Rewrite the three tests with the growing-budget loop.
4. Stress again (the same loop as step 1): 50 runs of each under load, all pass. `make check` three times in a row.

## Files touched

| File | Change |
|---|---|
| `tests/runner/test_commands.py` | `test_timeout_kills_the_tools_own_children` uses growing budgets and a fresh pid file per attempt |
| `tests/runner/test_local.py` | `test_safety_timeout_kills_child_and_fails` and `test_command_helper_shares_the_run_deadline` use growing timeouts, each attempt with its own `make_env` (fresh output dir) |

No production code, interface, dependency or spec changes.

## Tests first

This task *is* tests. "Fails for the right reason" is shown by step 2 (each rewritten test fails against a deliberately broken implementation) instead of a new failing test.

## Spec updates

None.

## Risks and [Guess]es

- [Guess] Budgets `1, 2, 4, 8` s and `3, 6, 12` s. The worst case on a very slow machine is about 15–21 s for one test, paid only under load.
- `_gone(pid)` already polls for 5 s, which is enough.
- Retrying hides a real slowdown in start-up time. That is acceptable: start-up speed isn't what these tests are about.

## Open questions for the reviewer

None.
