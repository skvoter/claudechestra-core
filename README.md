# claudechestra-core

The public core of Claudechestra: a Python library plus a daemon and CLI that runs a
plan → approve → execute loop over markdown task notes. You write a task as a note, the core
proposes a plan, you approve it, and the core runs the approved steps through installed modules
with safety limits it enforces itself. Early development: only the project tooling and
`claudechestra --version` exist so far.

The design specs are not in this repository; for now they live in the owner's workspace.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

```sh
make install   # create .venv and install deps
make check     # lint + typecheck + test
```

| Target | Does |
|---|---|
| `make help` | List targets (default) |
| `make install` | Create `.venv` and install deps (`uv sync`) |
| `make test` | Unit tests |
| `make test-integration` | Tests marked `integration` (need system tools) |
| `make lint` | `ruff check` + `ruff format --check` |
| `make format` | `ruff format` + `ruff check --fix` |
| `make typecheck` | `mypy` (strict) |
| `make check` | `lint` + `typecheck` + `test` |
| `make clean` | Remove caches and build artifacts |

## Licence

MIT, see [LICENSE](LICENSE).
