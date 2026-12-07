# 009 — Path jail

## Context

Core safety rule (`../specs/safety.md`): skills read only from allowlisted folders and write only into the run's output folder or as **new** files beside the input; never overwrite originals; moves only into newly created folders. No module may weaken this. This task is the pure policy plus the jailed file API that `SkillContext.files` exposes.

## Reasoning

- Path checks are the most security-sensitive code in core; isolate them in one small module with exhaustive tests.
- Resolve paths (`Path.resolve(strict=False)`) before checking, so `..` and symlinks can't escape.
- Skills never get raw paths to arbitrary places; they get a `JailedFiles` object whose every method checks first.

## Implementation

### Files

```
src/claudechestra/runner/__init__.py
src/claudechestra/runner/jail.py
tests/runner/test_jail.py
```

### `PathJail(read_roots, output_dir)`

- `check_read(path) -> Path`: resolved path must be inside a read root (or `output_dir`).
- `check_new_file(path) -> Path`: inside `output_dir`, or in the same folder as an allowed input; must not exist yet (`O_EXCL` at write time to avoid races).
- `check_move(src, dst_dir) -> Path`: `src` readable; `dst_dir` must be created by this run (the jail tracks folders it created) and inside a read root or `output_dir`.
- `JailPolicyError` with a clear message naming the rule.

### `JailedFiles` (implements the `SkillContext.files` protocol from task 002)

- `read_bytes / read_text / open_read(path)`
- `write_new(path, data)` (exclusive create), `output_path(name)` helper for `output_dir / name`
- `make_dir(path)` (records as created by this run), `move(src, dst_dir)`
- `exists(path)`, `list_dir(path)` (read roots only)
- No delete, no overwrite, no chmod.

### Tests to write first

- Read inside root ok; outside, `..` escape, symlink escape and `~` tricks refused.
- `write_new` over an existing file refused (even inside `output_dir`).
- New file beside an allowed input ok; beside a non-allowed file refused.
- Move into a folder the run created ok; into a pre-existing folder refused.
- Case-insensitive macOS filesystem: `~/music` vs `~/Music` handled by resolving.

## Acceptance criteria

- Every rule in `safety.md` "Which files it can touch" maps to at least one named test.
- `make check` passes; PR into `develop`.

## Out of scope

- Running skills, timeouts (task 010). Commands run by external tools (task 011 jails their file arguments using this policy).

## Open questions

- Exact default read roots (decisions.md #7); taken from config (task 004).
