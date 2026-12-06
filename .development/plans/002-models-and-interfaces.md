# Plan 002 — Domain models and core interfaces

## Summary

Add the typed vocabulary for Phase 1: pydantic models (`models.py`), `typing.Protocol` interfaces (`interfaces.py`) and `run_id` generation (`ids.py`). No behaviour except pydantic validation and `new_run_id`. Settle three decisions: the `TaskStore.update` signature, the `Skill.preview` addition, and when `run_id` is assigned. Record them in `specs/core.md` and `specs/task-lifecycle.md`.

## Steps

1. `uv add pydantic` (runtime dependency).
2. **ids, tests first**: `tests/test_ids.py` → see `ImportError` → `src/claudechestra/ids.py`.
3. **models, tests first**: `tests/test_models.py` → see it fail → `src/claudechestra/models.py`.
4. **interfaces, tests first**: `tests/test_interfaces.py` (fake `Skill`, `Planner`, `SkillContext` written in the test, typed against the protocols so mypy checks conformance) → see it fail → `src/claudechestra/interfaces.py`.
5. Spec updates (see below).
6. `make check` and the coverage run, then commit (deps / ids / models / interfaces / plan), push, PR into `develop`.

## Files touched

New:
- `src/claudechestra/ids.py`
  - `new_run_id(now: datetime, rand: Callable[[], str]) -> str` → `f"{now:%Y%m%d-%H%M}-{rand()}"`, e.g. `20261205-2110-a3f9`.
  - `random_suffix() -> str`: `secrets.token_hex(2)` (4 hex chars). This is the default `rand` the orchestrator passes in. It is a single line, so no extra abstraction.
- `src/claudechestra/models.py` (all `BaseModel`s use `ConfigDict(frozen=True, extra="forbid")`)
  - `TaskStatus(StrEnum)`: `new, planned, approved, running, done, failed, rejected`
  - `Risk = Literal["read", "write", "destructive"]`
  - `Task`: `id: str`, `title: str`, `body: str`, `status: TaskStatus`, `created: datetime`, `skill_hint: str | None = None`, `inputs: list[str] = []`, `run_id: str | None = None`, `plan_sha: str | None = None`, `owner_comment: str | None = None`
  - `StepPreview`: `outputs: list[str]`, `commands: list[str]`
  - `Step`: `skill: str`, `inputs: dict[str, Any]`, `outputs: list[str]`, `commands: list[str]`, `risk: Risk`
  - `Plan`: `steps: list[Step]`, `summary: str`, `run_id: str`
  - `RunResult`: `status: Literal["done", "failed"]`, `outputs: list[str]`, `errors: list[str]`, `log_path: str`
  - `SkillResult`: `outputs: list[str]`, `message: str`
  - `CommandResult`: `exit_code: int`, `output_tail: str`, `timed_out: bool`. This is the return type of the command-helper protocol. The task file doesn't list it, but the protocol needs a return type (see `[Guess]`es).
  - `NoteRef`: `path: str`, `title: str`
  - `EventKind(StrEnum)`: the 14 kinds from `monitoring.md`
  - `Event`: `ts: datetime`, `kind: EventKind`, `task_id: str | None = None`, `run_id: str | None = None`, `message: str`
- `src/claudechestra/interfaces.py`
  - `RunContext` (frozen pydantic model): `run_id: str`, `task_id: str`, `output_dir: Path`
  - `TaskSource.poll() -> list[Task]`
  - `TaskStore.get(task_id) -> Task`; `update(task_id, *, status: TaskStatus | None = None, run_id: str | None = None, plan_sha: str | None = None) -> None` (`None` means unchanged); `append_section(task_id, section, text) -> None`
  - `Planner.plan(task, skills: Sequence[Skill], run_id: str) -> Plan`
  - `Runner.run(plan, ctx: RunContext) -> RunResult`
  - `KnowledgeBase.search(query, scope=None) -> list[NoteRef]`, `read(path) -> str`, `write(path, text) -> None`
  - `Notifier.notify(event) -> None`, `ask_approval(task, plan) -> None`
  - `Files` (path-jailed file API; implemented in task 009): `read_bytes(path) -> bytes`, `read_text(path) -> str`, `open_read(path) -> BinaryIO`, `write_new(path, data: bytes | str) -> Path`, `output_path(name) -> Path`, `make_dir(path) -> Path`, `move(src, dst_dir) -> Path`, `exists(path) -> bool`, `list_dir(path) -> list[Path]`. Paths are typed `str | Path`.
  - `Commands` (implemented in task 011): `run(tool: str, args: Sequence[str | Path], *, reads: Sequence[str | Path] = (), writes: Sequence[str | Path] = ()) -> CommandResult`
  - `SkillContext`: read-only properties `settings: BaseModel`, `files: Files`, `kb: KnowledgeBase`, `log: logging.Logger`, `commands: Commands`. It has nothing for the vault path, secrets or a shell.
  - `Skill`: `name: str`, `description: str`, `risk: Risk`, `inputs: type[BaseModel]`, `preview(inputs: BaseModel, output_dir: Path) -> StepPreview`, `run(ctx: SkillContext, inputs: BaseModel) -> SkillResult`
- `tests/test_ids.py`, `tests/test_models.py`, `tests/test_interfaces.py`

Changed: `pyproject.toml`, `uv.lock` (pydantic).

## Tests first

`tests/test_ids.py`:
- `new_run_id(datetime(2026,12,5,21,10), lambda: "a3f9") == "20261205-2110-a3f9"`.
- With the same clock, the suffixes `"a3f9"` and `"b001"` give different ids.
- `random_suffix()` matches `^[0-9a-f]{4}$`.

`tests/test_models.py`:
- A valid `Task` built from frontmatter-like data (`status: "planned"`, `created: "2026-12-05T21:10"`) parses, and `status is TaskStatus.PLANNED`.
- `TaskStatus` round-trip, parametrised over every status: `TaskStatus(s) == s` and `str(TaskStatus(s)) == s`.
- These are rejected with `ValidationError`: an unknown status (`"pending"`), a missing title, an unknown field (`extra="forbid"`), a `Step` with `risk="dangerous"`, and a `RunResult` with `status="running"`.
- Models are frozen: assigning to an attribute raises `ValidationError`.
- `Event` accepts every `EventKind`, and `EventKind("sync_conflict")` parses.
- `Plan` with steps validates nested `Step`s.

`tests/test_interfaces.py` (plain fakes, no mocks):
- `EchoSkill` (with a pydantic `EchoInputs`), `OneStepPlanner` (uses `skill.preview` to fill `Step.outputs/commands`), and `FakeSkillContext` (minimal `Files`/`Commands`/`KnowledgeBase` fakes that raise `NotImplementedError` where they aren't used). They are bound to protocol-typed variables (`skill: Skill = EchoSkill()`), so mypy fails if they drift.
- The planner's plan carries the given `run_id`, and the step's outputs sit under `output_dir`.
- `EchoSkill().run(ctx, inputs)` returns a `SkillResult`.
- `RunContext` validates, and is frozen.

The fakes stay in the test file. Task 012 moves the shared ones to `tests/fakes.py` once a second test needs them (rule of three).

## Spec updates

`specs/` is outside the `claudechestra-core` git repo (the workspace root isn't a git repo), so the spec edits can't be in the PR. I'll edit the files in place and list the changes in the PR description.
- `specs/core.md`: an interfaces sketch with the `update` keyword-only signature, `Planner.plan(task, skills, run_id)`, `Skill.preview`, and the `SkillContext` members (`files`, `commands`). In the Models list: `Plan` = steps, summary, run_id (rendering and hashing in `plan_render`, not a field); `Task` gains `owner_comment`; `Step` gains `commands`; add `StepPreview`, `CommandResult`; `Manifest` moves to task 003.
- `specs/task-lifecycle.md`, Ids: `run_id` is allocated by the orchestrator when it plans (a re-plan gets a new one), because the preview outputs under `~/AgentOutput/<run_id>/` are part of the hashed plan text.

## Risks and `[Guess]`es

- `[Guess]` `TaskStore.update` uses keyword-only optional args, where `None` means "leave unchanged". There is no way to clear a field, and none is needed (a re-plan replaces `run_id` and `plan_sha`). This is simpler than a `TaskUpdate` model.
- `[Guess]` `Planner.plan` gets an explicit `run_id: str` parameter, so it can compute preview `output_dir` and fill `Plan.run_id`. The other option is to read `task.run_id`, set by the orchestrator, which needs a `None` check everywhere. This changes the core.md sketch.
- `[Guess]` `Skill.preview(inputs, output_dir) -> StepPreview`, as the task proposed.
- `[Guess]` `run_id` is assigned at planning time by the orchestrator, as the task proposed.
- `[Guess]` `CommandResult` (`exit_code`, `output_tail`, `timed_out`) is defined now because the `Commands` protocol needs it. Task 011 may extend it.
- `[Guess]` `Files` protocol method set taken from task 009's list.
- `[Guess]` Models use `extra="forbid"`, so they reject unknown keys. The markdown store (task 007) must map frontmatter to `Task` explicitly instead of passing it through.
- `[Guess]` `Task.created` is a naive `datetime`, because the frontmatter has no offset.
- Risk: pydantic's handling of `2026-12-05T21:10` (no seconds). A test covers it.

## Review decisions (2026-12-06)

- `specs/` stays outside git. Spec edits are made in place and listed in the PR.
- Explicit `Planner.plan(task, skills, run_id)` approved.
