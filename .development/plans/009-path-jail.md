# Plan 009 — Path jail

## Summary

Add the core path-jail policy (`PathJail`) and the jailed file API (`JailedFiles`, implementing the `Files` protocol from `interfaces.py`). Skills read only inside the read roots or the run's `output_dir`. They write only **new** files, either into `output_dir` or beside inputs in the read roots. They never overwrite, delete or chmod. They move files only into folders this run created. Every rule in `specs/safety.md` "Path jail" gets a named test. This task does not touch config, the runner or the command helper; 010 and 011 consume `PathJail`/`JailedFiles`.

Work happens in a separate worktree branched from `origin/develop` (`/private/tmp/claude-501/s/651349712021/scratchpad/core-009`, branch `009-path-jail`), because tasks 007, 008, 012 and 013 run in parallel from the main checkout.

## Steps

1. **Package skeleton**: `src/claudechestra/runner/__init__.py` and `tests/runner/__init__.py` (both empty). Task 010 adds the same empty files, so the merge is trivial.
2. **Read checks, tests first**: write `check_read` tests (inside ok; outside, `..`, symlink, relative/`~`, output_dir readable), see them fail, then implement `PathJail.__init__`, `_resolve` and `_inside` plus `check_read`.
3. **New-file checks, tests first**: write `check_new_file` tests, then implement.
4. **Created dirs and move checks, tests first**: `record_created_dir` and `check_move` tests, then implement.
5. **Case-insensitive filesystem, tests first**: `~/music` vs `~/Music` style tests (skipped on case-sensitive filesystems), then the inode fallback in `_inside`.
6. **`JailedFiles`, tests first**: one test per method, covering both the allowed case and the refused case. Add a structural check that `JailedFiles` satisfies `Files` (assign it to a `Files`-typed variable; mypy verifies). Then implement.
7. **Safety-rule mapping test names** (see "Rule → test map" below). Then `make check`, coverage (`uv run pytest --cov=claudechestra.runner --cov-report=term-missing`), commits, push, PR into `develop`.

## Files touched

New:
- `src/claudechestra/runner/__init__.py` (empty)
- `src/claudechestra/runner/jail.py`
  - `class JailPolicyError(PermissionError)`: the message names the rule broken, e.g. `"read refused: /x/y is outside the read roots"`. It subclasses `PermissionError` so generic callers treat it as an access denial.
  - `class PathJail`:
    - `__init__(self, read_roots: Sequence[Path], output_dir: Path)`: stores resolved roots, plus an empty `set[Path]` of created dirs.
    - `check_read(path) -> Path`: returns the resolved path if it is inside a read root or `output_dir`.
    - `check_new_file(path) -> Path`: the resolved path must not exist (`lexists`, so a dangling symlink also counts as existing). Its parent must be `output_dir` or inside it, inside a read root, or a dir this run created. The parent must already exist (no implicit mkdir). The check alone is not trusted for races: the write uses `O_CREAT | O_EXCL | O_NOFOLLOW`.
    - `check_new_dir(path) -> Path`: same placement rule as `check_new_file`, and the path must not exist.
    - `record_created_dir(path) -> None`: called by `JailedFiles.make_dir` after a successful `mkdir`.
    - `check_move(src, dst_dir) -> Path`: `src` passes `check_read` and is a regular file (not a dir or symlink after resolving). `dst_dir` (resolved) must be in the created-dirs set. Returns the destination file path `dst_dir / src.name`, which must not exist.
    - Private `_resolve(path)`: refuses a non-absolute path (this covers `~/x`, which is never expanded) and empty strings, then returns `Path(path).resolve(strict=False)`.
    - Private `_inside(path, root)`: `path.is_relative_to(root)` on resolved paths. If that fails, it falls back to identity: walk from `path` up to its nearest existing ancestor and test each existing ancestor with `os.path.samefile(ancestor, root)`. This lets a case-variant spelling on APFS (`~/music/x` when the root is `~/Music`) be recognised as inside. It can only widen the check to paths that really are the same directory on disk.
  - `class JailedFiles` (implements `Files`); `__init__(self, jail: PathJail)`:
    - `read_bytes`, `read_text` (UTF-8), `open_read(path) -> BinaryIO`: these call `check_read` and then open the **resolved** path, so a symlink swapped in after the check is not followed to a new place. `open_read` uses `O_NOFOLLOW` on the resolved path.
    - `write_new(path, data) -> Path`: calls `check_new_file`, then `os.open(resolved, O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, 0o644)` and writes. `str` data is UTF-8 encoded. If a racing file appeared, the result is a `JailPolicyError` ("exists").
    - `output_path(name) -> Path`: `output_dir / name`. The name must be relative with no `..` part, and the result must stay inside `output_dir`. It does not create anything.
    - `make_dir(path) -> Path`: calls `check_new_dir`, then `mkdir(exist_ok=False)` without parents, then `record_created_dir`.
    - `move(src, dst_dir) -> Path`: calls `check_move`, then `os.link(src, dst)` followed by `os.unlink(src)`. Linking fails if `dst` exists, so the move can never overwrite. Unlike `os.rename`, which silently replaces on POSIX, it has no race. On `EXDEV` (cross-volume) it raises `JailPolicyError("move across volumes not supported")` and does not copy+delete in the MVP (see [Guess]).
    - `exists(path) -> bool`: calls `check_read`, then `exists()`. A path outside the jail raises; it does not return `False`.
    - `list_dir(path) -> list[Path]`: calls `check_read` and returns sorted entries.
    - No delete, overwrite, chmod or rename-in-place method exists.
- `tests/runner/__init__.py` (empty)
- `tests/runner/test_jail.py`

Changed: none outside these files. No new dependencies. `tests/fakes.py` is untouched; tests use real files under `tmp_path`.

## Tests first (`tests/runner/test_jail.py`)

Fixture `jail_env(tmp_path)`: it builds `roots/Music/`, `roots/Downloads/`, `outside/`, `out/run-1/`, and some files (`Music/song.wav`, `outside/secret.txt`). It returns a `PathJail([Music, Downloads], out/run-1)` and a `JailedFiles` built on it. No mocks.

Read (safety: "skills read only from an allowlist"):
- `test_read_inside_root_ok`, `test_read_output_dir_ok`
- `test_read_outside_refused`
- `test_read_dotdot_escape_refused` (`Music/../outside/secret.txt`)
- `test_read_symlink_escape_refused` (`Music/link -> outside/secret.txt`, plus a symlinked dir)
- `test_read_symlink_inside_root_ok` (link to another file in a root)
- `test_relative_and_tilde_paths_refused` (`"~/Music/song.wav"`, `"song.wav"`, `""`)
- `test_prefix_sibling_refused` (root `Music`, path `Music2/x`; checks that the test is not a string prefix test)
- `test_error_names_rule` (the message contains "read" and the path)

New files (safety: "write only to output dir or as new files beside the input; never overwrite originals"):
- `test_write_new_in_output_dir_ok`, `test_output_path_inside_output_dir`, `test_output_path_dotdot_refused`
- `test_write_new_existing_in_output_dir_refused`, `test_write_new_over_original_refused` (content unchanged afterwards)
- `test_write_new_beside_allowed_input_ok`, `test_write_new_beside_non_allowed_file_refused`
- `test_write_new_through_dangling_symlink_refused` (`out/run-1/x -> outside/new.txt`: nothing is created outside)
- `test_write_new_missing_parent_refused`
- `test_check_new_file_does_not_create` (the 011 helper relies on check-only)

Dirs and moves (safety: "moves only into newly created folders"):
- `test_make_dir_records_created`, `test_make_dir_existing_refused`, `test_make_dir_outside_refused`
- `test_move_into_created_dir_ok` (the source is gone and the destination has its bytes)
- `test_move_into_preexisting_dir_refused` (also when the dir is inside a root)
- `test_move_from_outside_refused`
- `test_move_onto_existing_name_refused` (a created dir already holding a same-named file: the original is intact)
- `test_move_created_dir_via_symlink_alias_refused_or_resolved` (a symlink to a created dir resolves to the same entry, so it is accepted; a symlink to a pre-existing dir is refused)

No delete / overwrite (safety: "No deletes"):
- `test_files_api_has_no_destructive_methods` (`JailedFiles` has no `delete`, `remove`, `unlink`, `chmod`, `write`, `overwrite` attribute)
- `test_jailed_files_satisfies_files_protocol` (typed assignment; mypy enforces)

Case-insensitive FS (`pytest.mark.skipif` when a probe in `tmp_path` shows a case-sensitive FS; CI is `macos-latest`, so it runs there):
- `test_case_variant_path_inside_root_ok` (`roots/music/song.wav` with root `roots/Music`)
- `test_case_variant_created_dir_move_ok` (`make_dir("…/New")`, `move(…, "…/new")`)
- `test_case_variant_does_not_escape` (`roots/MUSIC2/…` is still refused)

Other: `test_exists_and_list_dir_inside_roots`, `test_exists_outside_refused`, `test_move_cross_device_refused` (it simulates `EXDEV` through an injected `link` callable. This is the one seam, and it is only used if a real second volume is impractical. Alternatively the test is dropped and the branch is marked uncovered with a reason).

## Rule → test map (acceptance criterion)

| safety.md rule | Tests |
|---|---|
| Read only from allowlist | `test_read_*`, `test_relative_and_tilde_paths_refused`, `test_prefix_sibling_refused` |
| Write only to output dir | `test_write_new_in_output_dir_ok`, `test_output_path_*` |
| …or new files beside the input | `test_write_new_beside_allowed_input_ok`, `test_write_new_beside_non_allowed_file_refused` |
| Never overwrite originals | `test_write_new_over_original_refused`, `test_write_new_existing_in_output_dir_refused`, `test_move_onto_existing_name_refused` |
| No deletes | `test_files_api_has_no_destructive_methods` |
| Moves only into newly created folders | `test_move_into_created_dir_ok`, `test_move_into_preexisting_dir_refused` |

The table also goes into the PR description.

## Spec updates

- `specs/safety.md`, Path jail bullet: add one sentence on how the jail decides. Paths must be absolute and are resolved, so `..` and symlinks can't escape. "Beside the input" means a new file in a folder inside a read root. Moves use link+unlink and never overwrite. This is only needed if the reviewer accepts the [Guess]es below; otherwise the spec is left as is.

## Risks and [Guess]es

- **[Guess] "beside the input" = any not-yet-existing file whose parent folder is inside a read root** (or `output_dir`, or a dir created this run). It is not limited to the folders of files this run actually read. The stricter alternative is to track the parents of files read through `JailedFiles` and allow new files only there. That alternative breaks 011, which calls `check_new_file` for command outputs without a prior `read_bytes`. See open question 1.
- **[Guess] Relative paths and `~` are refused**, not resolved against cwd or expanded. Skills use `output_path(name)` for relative output names.
- **[Guess] Moves are files only**, with no cross-volume moves in the MVP (no copy+delete fallback, because a half-done copy+delete risks loss). This matters if `~/Music` bounces live on an external drive.
- **[Guess] `make_dir` creates one level** (no `parents=True`), so every created dir is recorded explicitly.
- **[Guess] Inode fallback for case-insensitivity.** `Path.resolve()` on macOS does **not** normalise case, despite the task's assumption ("handled by resolving"). Without the fallback, `~/music/x` would be wrongly refused. The fallback only accepts paths that `samefile` proves are the same directory, so it cannot widen the jail beyond the real roots. Risk: a little extra complexity in the most sensitive function; it gets dedicated tests.
- **Risk: TOCTOU.** Check-then-use races on symlinks are reduced by operating on the resolved path with `O_NOFOLLOW` and `O_EXCL`. A full defence (openat-relative walking) is out of scope; `safety.md` already states that the jail protects against mistakes, not a malicious module.
- **Risk: the merge with 010**, which also creates `runner/__init__.py` and `tests/runner/__init__.py`. Both are empty files, so the merge is trivial.

## Open questions for the reviewer

1. Is the broad meaning of "beside the input" ([Guess] above) OK, or should new files be limited to folders of files actually read in this run? The narrow version complicates 011.
2. Should the vault be a read root? `safety.md` lists "the vault" in the default allowlist, but `CoreConfig.allowed_inputs` does not include it, and `core.md` says a skill never receives the vault path (it uses `kb`). The jail takes whatever roots the caller (010's `jail_factory`) passes, so this task does not decide. Recommendation: exclude the vault, because the KB API covers it and new-file-beside-input in the vault would put files where git sync doesn't commit them. If you agree, the spec gets a one-line update.
3. Is refusing cross-volume moves acceptable for the MVP?
