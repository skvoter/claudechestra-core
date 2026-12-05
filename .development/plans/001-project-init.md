# Plan 001 — Project initialization

## Summary

Wire up an empty but complete `claudechestra-core` project: uv + hatchling (`src/` layout), strict mypy, ruff, pytest with `integration`/`llm` markers, a Makefile with the common targets plus `test-integration`, macOS CI running `make check`, MIT licence, README. The only behaviour is `claudechestra.__version__` and `claudechestra --version`. No domain code.

## Steps

1. **Scaffold config, no code yet**: `.gitignore`, `.python-version` (3.12), `LICENSE` (MIT, `Copyright (c) 2026 skvoter`, from `git config user.name`), `pyproject.toml`, `Makefile`.
2. *(dropped — `.development/` is now committed by rule; owner decision 2026-12-06)*
3. **Tests first**: write `tests/__init__.py`, `tests/test_version.py`, `tests/test_cli.py`. Create `src/claudechestra/` with only `py.typed` so `uv sync` can build the package. Run `make install && make test` and confirm they fail for the right reason (`ImportError` / missing `__version__` / missing `claudechestra.cli`).
4. **Implement**: `src/claudechestra/__init__.py` (`__version__ = importlib.metadata.version("claudechestra-core")`), `src/claudechestra/cli.py` (typer app, eager `--version` callback, `no_args_is_help=True`). Run `make test` until green.
5. **Docs/CI**: `README.md`, `.github/workflows/ci.yml`.
6. **Verify**: `make check`, coverage run, `make test-integration` (expect 0 selected, exit 0), `make help` / bare `make`, `make clean` keeps `.venv/` and `.development/`, `uv run claudechestra --version`.
7. **Commit** in small commits (tooling, tests, implementation, docs/CI), push, `gh pr create --base develop`, watch CI to green.

## Files touched

New:
- `.gitignore`, `.python-version`, `LICENSE`, `pyproject.toml`, `uv.lock`, `Makefile`, `README.md`, `.github/workflows/ci.yml`
- `src/claudechestra/__init__.py` — `__version__: str`
- `src/claudechestra/py.typed`
- `src/claudechestra/cli.py` — `app: typer.Typer`; a `main` callback with `--version` option
- `tests/__init__.py`, `tests/test_version.py`, `tests/test_cli.py`

Committed: `.development/plans/001-project-init.md` and the updated task file (gitignore criterion removed).

Key config details:
- `pyproject.toml`: `name = "claudechestra-core"`, `version = "0.1.0.dev0"`, `requires-python = ">=3.12"`, `license = "MIT"`, `license-files = ["LICENSE"]`, deps `typer`; `[dependency-groups] dev = [pytest, pytest-cov, ruff, mypy]`; `[project.scripts] claudechestra = "claudechestra.cli:app"`; `[build-system]` hatchling with `[tool.hatch.build.targets.wheel] packages = ["src/claudechestra"]`; ruff `py312`, line 100, `select = E,F,W,I,UP,B,SIM,RUF,N,PT`; mypy `strict = true`, `files = ["src", "tests"]`; pytest `testpaths`, `addopts = "-ra --strict-markers -m 'not integration and not llm'"`, markers registered.
- `make test-integration`: `uv run pytest -m integration` — the later `-m` overrides the one in `addopts`; exit code 5 (no tests collected) is mapped to 0 in the recipe.
- `Makefile` `help`: greps `^target: ... ## description` lines and prints them; `.DEFAULT_GOAL := help`; all targets `.PHONY`.
- `make clean`: `rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov dist build` + `find . -name '*.egg-info' / '__pycache__'` with `-not -path './.venv/*'`. Never touches `.venv` or `.development`.
- CI: `on: push / pull_request` to `develop` and `main`; `macos-latest`; `actions/checkout`, `astral-sh/setup-uv` with `python-version: "3.12"`; `make install`, `make check`.

## Tests first

- `test_version.py::test_version_matches_metadata` — `claudechestra.__version__ == importlib.metadata.version("claudechestra-core")`, `isinstance(str)` and non-empty.
- `test_cli.py::test_version_flag` — `CliRunner().invoke(app, ["--version"])`: exit 0, output `claudechestra <__version__>`.
- `test_cli.py::test_no_args_shows_help` — `invoke(app, [])`: exit 0, output contains `Usage`.

Real app, no mocks, no fakes needed. No marked tests in this task.

## Spec updates

None needed. (`specs/roadmap.md` Phase 0 says "MIT; owner [Open]" — decisions.md already records MIT as decided; the GitHub owner is now `skvoter`. Leaving specs alone unless you want me to update Open question 1 — the specs are outside this repo anyway.)

## Risks and [Guess]es

1. *Resolved:* `.development/` is committed (owner removed the gitignore rule from CLAUDE.md, the skill and the task).
2. *Resolved:* `uv` installed via Homebrew (0.13.13).
3. [Guess] Hatchling build backend (from the task).
4. [Guess] Pytest exit-5 handling via a shell wrapper in the recipe (`uv run pytest -m integration || [ $$? -eq 5 ]`) rather than a plugin like `pytest-custom-exit-code` (KISS, no extra dep).
5. [Guess] Versions are left unpinned in `pyproject.toml` (lower bounds only from what `uv add` writes); `uv.lock` pins them.
6. Typer with a single callback and no subcommands: using `@app.callback(invoke_without_command=True)` plus `no_args_is_help=True` on the `Typer()`; verified by the tests. Typer's `rich` dependency adds colored help — fine for now.
7. Licence holder: `skvoter` (git `user.name`), as the task instructs.

## Open questions for the reviewer

None — both resolved by the owner.
