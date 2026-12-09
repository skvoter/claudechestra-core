# Plan 039 — `claudechestra module add`, `module list` and KB seeding

## Summary

Phase 2 core support for external modules:
- `claudechestra module add github:<owner>/<repo>[@ref] | path:<dir>` installs a module into core's venv with `uv pip install`, after a confirmation.
- `claudechestra module list [--json]` shows every discovered module and its state.
- The daemon copies each enabled module's `kb_seed/` starter notes into `KB/<id>/` once, committing them as the agent. A ledger in the state dir records what was seeded, so a note the owner deleted is never recreated.

Work happens in the worktree `../claudechestra-core-039`, because the real-vault daemon runs from the main checkout.

## How it fits the code (findings)

- **Vault writes and commits.** All vault writes and commits go through the poll cycle. `AgentCommitter.commit` stages `kb_paths` from `TouchedPaths` sources (today only the runner). `VaultSync.commit` accepts KB paths only as `KB/<module id>/…md`. A seeder that is just another `TouchedPaths` source fits without touching git code.
- **Seed after the pull, not at `startup()`.** `Daemon.startup()` runs before the first pull. A new untracked file there could block `git pull --rebase` if the remote already has the same path, for example a seed note the owner edited on another machine. So seeding runs inside the first cycle, right after a successful pull (and only if not paused).
- **The package name.** `ModuleReport` doesn't carry the module's package, which seeding needs to find `kb_seed/`. Add `package: str | None`, filled by the loader from `ModuleRef.package`.
- **Discovery after install.** Entry points of a package installed after start (especially an editable `path:` install, which works through a `.pth` file) are invisible to the running process. So `module add` checks the result in a fresh process: `python -m claudechestra module list --json`. That needs a new `claudechestra/__main__.py`.
- **Monitoring and the new event kind.** Monitoring reads events with `Event.model_validate_json` and **skips** lines it can't parse. A new `EventKind.MODULE_SEEDED` therefore doesn't break a monitoring build that hasn't upgraded core yet.

## Steps

1. **`ModuleReport.package`** (`modules/loader.py`): set from the `ModuleRef` for valid modules; `None` when invalid.
2. **Install sources** (`modules/install.py`, pure plus an injected runner):
   - `InstallSource` (frozen dataclass: `kind: Literal["github", "path"]`, `target: str`, `label: str`).
   - `parse_source(spec, cwd) -> InstallSource`:
     - `github:<owner>/<repo>[@ref]` becomes `git+https://github.com/<owner>/<repo>[@ref]`. Owner and repo must match `[A-Za-z0-9_.-]+`; the ref must contain no whitespace and must not start with `-`.
     - `path:<dir>` is resolved against `cwd` and must be a directory containing `pyproject.toml`.
     - Anything else raises `ValueError`.
   - `install_argv(source, python) -> list[str]`: `["uv", "pip", "install", "--python", python, target]`, or `[..., "-e", dir]` for `path:`.
   - `CommandRunner` Protocol: `run(argv: Sequence[str]) -> CommandOutput(exit_code, output)`.
   - `SubprocessRunner` implements it: no shell, a 600 s timeout, output captured and cut to the last 50 lines.
3. **`python -m claudechestra`** (`__main__.py`): calls `cli.app()`.
4. **CLI `module` group** (`cli.py`, `typer.Typer()` added as `module`):
   - `ModuleDeps` (frozen dataclass: `runner`, `python`, `cwd`, `run_deps: RunDeps`), with a `from_environment()`. Tests pass it through `ctx.obj`, as `doctor` and `run` do.
   - `module list [--json] [--config PATH]`: `load_modules(run_deps.entry_points, …)` with the config.
     - Text: one line per module, `id version state` plus problems; missing enabled modules come from `report.problems`.
     - `--json`: `[{"id", "version", "state", "problems"}]`, the same shape as `ModuleStatus`, reused.
     - Exit 1 if the config can't load.
   - `module add SOURCE [--yes] [--config PATH]`:
     - parse the source;
     - print the trust warning and confirm (`--yes` skips it);
     - run `install_argv` (exit 1 with the output tail if `uv` fails);
     - run `python -m claudechestra module list --json` through the runner and diff it against the module ids known before, to name the new or updated modules (exit 1 if one is invalid);
     - print the next steps: `enabled_modules = [..., "<id>"]`, `claudechestra doctor`, restart the daemon.
5. **Seed sources and planning** (`modules/seed.py`, pure parts):
   - `seed_files(package) -> dict[str, bytes]`: every non-hidden `.md` under `<package>/kb_seed/`, recursive, read with `importlib.resources.files`. Other files are skipped with a warning, because `KB/` only takes `.md`. No `kb_seed/` gives `{}`.
   - `plan_seed(module_id, files, exists, seeded) -> list[str]`: the `<module_id>/<rel>` KB paths that are neither on disk (`exists(kb_path)`) nor in `seeded`.
   - `SeedLedger(path)`:
     - `seeded(module_id) -> set[str]`;
     - `add(paths: Iterable[str])`, where the module id is the first path part, written atomically (temp file plus replace) as `{"<id>": ["<rel kb path>", …]}`;
     - a corrupt or unreadable file is logged at WARNING and read as empty.
6. **`KbSeeder`** (`modules/seed.py`, service). Constructor: `modules` (the enabled `ModuleReport`s with a package), `kb: MarkdownKnowledgeBase`, `ledger`, `notifier`, `clock`.
   - `seed() -> list[str]`: for each module, write the planned files through `kb.write` (paths built from the module id, so they are always under `KB/<id>/`). It emits one `MODULE_SEEDED` event per module that wrote anything, and returns a change line per module for the commit message (`seeded KB/audio/ (2 notes)`).
     - A failure (bad package, write error) is logged at ERROR. It never raises, and that module is skipped this time.
   - `touched_paths()` / `reset_touched()` make it a `TouchedPaths` source for `AgentCommitter(kb=[runner, seeder])`. `reset_touched()` runs only after a **successful** commit, and that is when the written paths go into the ledger. If a commit fails, nothing is recorded and the next start seeds again.
7. **Wiring**:
   - `Poller` gets an optional `seeder: Seeder | None` (a small Protocol: `seed() -> list[str]`). On the first cycle with a successful pull that isn't paused, it calls `seed()` once, before polling tasks, and puts the returned lines at the front of the cycle's `changes`. The commit message then reads `agent: seeded KB/audio/ (2 notes); planned …`.
   - `build_daemon` builds the seeder from `report.modules` that are enabled and have a package. The ledger is `config.state_dir / "seeded.json"`. The seeder is added to the committer's `kb` sources.
   - `EventKind.MODULE_SEEDED = "module_seeded"`.
8. **Specs (companion PR in `claudechestra-develop`, branch `core-039-module-add-and-kb-seed`)**:
   - `module-contract.md`: `kb_seed/` inside the package; `.md` only; seeding by the daemon after the first pull, with the ledger; `path:` sources; `module add` doesn't enable.
   - `core.md`: the CLI rows (`module add` with `--yes`, `module list` with `--json`, `python -m claudechestra`), seeding in the cycle, the `module_seeded` event.
   - `decisions.md`: the guesses.

## Files touched

- New:
  - `src/claudechestra/modules/install.py`
  - `src/claudechestra/modules/seed.py`
  - `src/claudechestra/__main__.py`
  - `tests/modules/test_install.py`, `tests/modules/test_seed.py`
  - `tests/fixtures/seedmod/` (a test package with a `claudechestra.toml`, one skill and a nested `kb_seed/`), or reuse `tests/fake_module` by adding `kb_seed/` to it, whichever keeps existing fake-module tests unchanged.
- Changed:
  - `modules/loader.py` (`ModuleReport.package`)
  - `cli.py` (the `module` group, `ModuleDeps`)
  - `poller.py` (`Seeder` Protocol, the seeding hook)
  - `daemon.py` (wiring)
  - `models.py` (`EventKind.MODULE_SEEDED`)
  - `tests/test_cli.py`, `tests/test_daemon.py` and/or `tests/e2e/test_lifecycle.py`, `tests/modules/test_loader.py`, `tests/test_poller.py` (if it exists; otherwise the poller tests' current home)

## Tests first

- **loader**: a valid module's report has `package == "tests.fake_module"`; an invalid one has `None`.
- **install**:
  - `parse_source`: `github:a/b`, `github:a/b@v0.1.0`, `github:a/b@main`, `path:../x` (resolved; it needs a `pyproject.toml`, so use `tmp_path`).
  - Rejected: `github:a`, `github:a/b/c`, `github:-a/b`, `github:a/b@-x`, `github:a/b@x y`, `http://…`, `path:` to a missing directory or one without `pyproject.toml`.
  - `install_argv` for both kinds.
  - `SubprocessRunner` with a real harmless command (`python -c "print(1)"`, plus a non-zero exit): output tail and exit code.
- **CLI** (`CliRunner`, `ModuleDeps` with a `FakeCommandRunner` that records argv and returns scripted outputs, plus `RunDeps` with `tests.fake_module` entry points):
  - `module list` text and `--json` with the test config (the fake module enabled, another disabled).
  - A missing enabled module is listed as a problem.
  - `module add github:a/b` answered "n" aborts with no runner call.
  - `--yes` runs `uv pip install --python <python> git+https://github.com/a/b`, then the list subprocess. It prints the new id and the `enabled_modules` hint, and exits 0.
  - `uv` failing exits 1 and shows the tail.
  - The new module reported invalid exits 1 with its problems.
  - A bad source exits 2 (usage error).
- **`__main__`**: `subprocess.run([sys.executable, "-m", "claudechestra", "--version"])` prints the version. This is the one real-subprocess test, and it's fast.
- **seed (pure)**:
  - `seed_files` reads nested `.md`, skips hidden files and non-`.md`; no `kb_seed/` gives `{}`.
  - `plan_seed` skips existing and recorded files.
  - Ledger: round-trip, atomic write leaves no temp file, corrupt JSON reads as empty, ids are kept apart.
- **KbSeeder** (real `MarkdownKnowledgeBase` on `tmp_path`, `FakeNotifier` from `tests/fakes.py`, a ledger in `tmp_path`):
  - Writes the planned files, reports `touched_paths`, emits `MODULE_SEEDED`, returns the change line.
  - `reset_touched` records the ledger; without it (failed commit) nothing is recorded.
  - A second `seed()` after reset writes nothing.
  - An owner-edited existing note is untouched.
  - A deleted, recorded note is not recreated.
  - A module whose package can't be read is logged and skipped while the others still seed.
- **Poller**: a fake `Seeder` is called once, after a successful pull, not when paused, not when the pull fails (then on the next good cycle), and not again later. Its lines start the commit message.
- **Daemon / e2e** (temp vault with bare remote, as in `tests/e2e`; the fake module with `kb_seed/` enabled):
  - The first cycle commits `KB/fake/…` in an agent commit and pushes.
  - A second daemon (a restart) commits nothing more.
  - The phone deletes a seeded note, then a restart doesn't bring it back.
  - The phone edits a seeded note, and it is never overwritten.
  - A disabled module seeds nothing.
  - `assert_agent_commits_clean` still holds.

## Risks and [Guess]es

- [Guess] Seeding happens in the first poll cycle after a good pull, in that cycle's commit (`agent: seeded KB/<id>/ (n notes); …`). It is not a separate commit at startup, as the task's wording suggested; the reason is the pull conflict described above.
- [Guess] The ledger records paths, not versions. A module upgrade that adds a new seed file seeds only that file.
- [Guess] Only `.md` seed files are copied; other files are skipped with a warning.
- [Guess] `path:` sources (editable installs) are for local module development; the spec had git URLs only.
- [Guess] `module add` installs into the interpreter running `claudechestra` (`sys.executable`). It is lost on `make install`/`uv sync` (task open question 1, accepted). `doctor` and the new `module list` show a missing enabled module.
- [Guess] `module add` checks the result with the module ids before and after: an id that is new, or whose version changed, is "the installed module". If none changed (reinstalling the same version), it reports all modules matching the repo name, or just the list.
- Risk: `uv` must be on `PATH` for `module add`. If it's missing, the command exits 1 with a hint (`brew install uv`); `doctor` is unchanged.
- Risk: `KbSeeder` writes through its own `MarkdownKnowledgeBase`, so its touched paths never mix with the runner's.

## Open questions for the reviewer

1. Is it fine that seeding lands in the first cycle's commit, rather than in a dedicated commit at startup? Recommended: yes (see Risks).
2. Task open question 2 (installing into monitoring's venv as well): not needed. Monitoring takes module state from `status.json`, and this plan doesn't change that.
