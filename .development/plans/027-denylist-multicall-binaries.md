# Plan 027 — Refuse multi-call binaries in the command helper

## Summary

`CommandHelper` refuses tools by their requested name and by their real path's name. Multi-call binaries (`coreutils`, `busybox`, `toybox`) run any utility given as their first argument, so `coreutils rm <file>` passes the check. Homebrew's GNU `grm`/`gmv`/`gdd` are standalone copies of denylisted tools under other names. The fix adds both groups to `DENYLIST`.

## Steps

1. **Tests first** (`tests/runner/test_commands.py`, no mocks: `which` lambdas and small scripts in `tmp_path`):
   - `test_denylist_covers_multicall_and_gnu_names`: `{"coreutils", "busybox", "toybox", "grm", "gmv", "gdd"} <= DENYLIST`. This is the failing test. Once the names are added, the existing `test_denylisted_tools_refused` (parametrized over `sorted(DENYLIST)`) covers the refusal and the log line for each new name automatically.
   - `test_multicall_launcher_called_as_launcher_refused`: `run("coreutils", ["rm", "x"])` with `which` → `/usr/bin/coreutils`. Refused with `'coreutils' is not allowed`, and nothing runs (the log has only the refusal line).
   - `test_symlink_to_multicall_launcher_refused`: the case from Ubuntu 26.04. `tmp_path/bin/coreutils` is a script; `tmp_path/harmless` is a symlink to it; `run("harmless", [])` is refused by the real-path name.
   - `test_multicall_names_case_insensitive`: `BusyBox` is refused.

   Run them and see them fail.
2. **`DENYLIST`** (`src/claudechestra/runner/commands.py`):
   - add `grm gmv gdd` to the first group, next to `rm mv dd` (comment: GNU coreutils from Homebrew);
   - add a new group `coreutils busybox toybox` with the comment "multi-call binaries: `coreutils rm x` is `rm x`".

   The tests now pass.
3. **Spec:** `../claudechestra-develop/specs/safety.md`, "Audit" bullet. Add the new names to the refused list and give the reason in one clause. Committed directly in `claudechestra-develop`, as with earlier spec changes.
4. **Finish:** `make check` with `commands.py` coverage at 100%, then a PR into `develop`.

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/runner/commands.py` | `DENYLIST` gets 6 names in two groups |
| `tests/runner/test_commands.py` | 4 tests |
| `claudechestra-develop/specs/safety.md` | refused list |

## Risks and [Guess]es

- [Guess] Only `grm`, `gmv` and `gdd` from the g-prefixed set. They mirror the denylisted `rm`, `mv` and `dd`; others (`gsudo` isn't GNU) aren't needed.
- No existing module or test fixture calls these tools, so nothing should break.

## Open questions for the reviewer

None. The task's open question (a per-module tool allowlist in Phase 2) stays open and is not part of this change.
