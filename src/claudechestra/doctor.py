"""`claudechestra doctor`: check the install and report what to fix.

Each check takes its dependencies as arguments and returns `CheckResult`s; `run_checks`
runs them in order and skips checks whose inputs are missing (no config, no git).
Doctor only reads: it never fixes anything, never contacts the remote and never prints
a secret value.
"""

import json
import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from functools import partial
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Literal

from claudechestra import __version__
from claudechestra.config import ConfigError, CoreConfig, default_config_path, load_config
from claudechestra.modules.loader import LoadReport, ModuleReport, Which, discover, load_modules
from claudechestra.poller import STOP_FILE
from claudechestra.runner.jail import vault_overlaps
from claudechestra.secrets import ANTHROPIC_API_KEY, KeyringSecretStore, SecretStore
from claudechestra.vault.git import GitError, GitRun, VaultSync, run_git

Status = Literal["ok", "warn", "fail"]

AGENT_FOLDERS = ("Agent/Inbox", "Agent/Tasks", "Agent/Logs")
MISSING_TOOL = "missing system tool: "
NOT_ENABLED = "not listed in enabled_modules"
_SYMBOLS: dict[Status, str] = {"ok": "✓", "warn": "!", "fail": "✗"}


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    detail: str
    """What was found. Never contains a secret value."""
    hint: str | None = None
    """What to do about it."""


@dataclass(frozen=True)
class DoctorDeps:
    """Everything doctor reads; tests pass their own through the CLI context."""

    config_path: Path
    home: Path
    secrets: SecretStore
    entry_points: Sequence[EntryPoint]
    env: Mapping[str, str]
    which: Which = shutil.which
    core_version: str = __version__

    @classmethod
    def from_environment(cls) -> "DoctorDeps":
        home = Path.home()
        return cls(
            config_path=default_config_path(home),
            home=home,
            secrets=KeyringSecretStore(),
            entry_points=discover(),
            env=os.environ,
        )


def run_checks(deps: DoctorDeps) -> list[CheckResult]:
    git = check_git(deps.which)
    config_result, config = check_config(deps.config_path, deps.home)
    results = [git, config_result, check_api_key(deps.secrets)]
    if config is None:
        return results
    results += check_vault(config.vault, use_git=git.status == "ok")
    results.append(check_read_roots(config))
    results += check_folders(config)
    report = load_modules(
        deps.entry_points, deps.core_version, config, env=deps.env, which=deps.which
    )
    results += check_modules(report)
    return results


def check_git(which: Which) -> CheckResult:
    path = which("git")
    if path is None:
        return CheckResult(
            "git", "fail", "git not found on PATH", "install it: xcode-select --install"
        )
    return CheckResult("git", "ok", path)


def check_config(path: Path, home: Path) -> tuple[CheckResult, CoreConfig | None]:
    try:
        config = load_config(path, home)
    except ConfigError as e:
        hint = (
            'create it with at least: vault = "~/Vault" (see README, Configuration)'
            if not path.exists()
            else "fix the config (see README, Configuration)"
        )
        return CheckResult("config", "fail", str(e), hint), None
    return CheckResult("config", "ok", str(path)), config


def check_api_key(secrets: SecretStore) -> CheckResult:
    name = "anthropic api key"
    try:
        value = secrets.get(ANTHROPIC_API_KEY)
    except Exception as e:
        return CheckResult(name, "fail", f"cannot read the Keychain: {type(e).__name__}: {e}")
    if not value:
        return CheckResult(
            name,
            "fail",
            f"{ANTHROPIC_API_KEY} not found in Keychain (service claudechestra)",
            f"uv run keyring set claudechestra {ANTHROPIC_API_KEY}  "
            f"(or: security add-generic-password -s claudechestra -a {ANTHROPIC_API_KEY} -w)",
        )
    return CheckResult(name, "ok", f"{ANTHROPIC_API_KEY} found in Keychain")


def check_vault(
    vault: Path, *, use_git: bool = True, run: GitRun | None = None
) -> list[CheckResult]:
    if not vault.is_dir():
        return [
            CheckResult(
                "vault: path", "fail", f"{vault} is not a folder", "clone the vault repo there"
            )
        ]
    results = [CheckResult("vault: path", "ok", str(vault))]
    if use_git:
        git_run = run or partial(run_git, vault)
        try:
            repo = _check_repo(vault, git_run)
            results.append(repo)
            if repo.status == "fail":
                return results
            results.append(_check_remote(git_run))
            results.append(_check_rebase(vault, git_run))
        except (OSError, subprocess.TimeoutExpired, GitError) as e:
            results.append(CheckResult("vault: git", "fail", f"git failed: {e}"))
            return results
    results.append(_check_layout(vault))
    if (vault / STOP_FILE).exists():
        results.append(
            CheckResult(
                "vault: kill switch",
                "warn",
                f"{STOP_FILE} present, poller is paused",
                f"delete {STOP_FILE} to resume",
            )
        )
    else:
        results.append(CheckResult("vault: kill switch", "ok", f"no {STOP_FILE}"))
    return results


def _check_repo(vault: Path, run: GitRun) -> CheckResult:
    proc = run(["rev-parse", "--show-toplevel"])
    top = proc.stdout.strip()
    if proc.returncode != 0 or Path(top).resolve() != vault.resolve():
        found = f" (inside the repo at {top})" if proc.returncode == 0 else ""
        return CheckResult(
            "vault: git repo",
            "fail",
            f"{vault} is not the root of a git repo{found}",
            "point vault at your clone of the vault repo",
        )
    return CheckResult("vault: git repo", "ok", top)


def _check_remote(run: GitRun) -> CheckResult:
    name = "vault: remote"
    if not run(["remote"]).stdout.strip():
        return CheckResult(name, "fail", "no git remote", "git remote add origin <vault repo url>")
    upstream = run(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
    if upstream.returncode != 0:
        return CheckResult(
            name,
            "fail",
            "current branch has no upstream",
            "git push -u origin <branch>, or git branch --set-upstream-to origin/<branch>",
        )
    return CheckResult(name, "ok", upstream.stdout.strip())


def _check_rebase(vault: Path, run: GitRun) -> CheckResult:
    if VaultSync(vault, run=run).rebase_in_progress():
        return CheckResult(
            "vault: rebase",
            "warn",
            "a rebase is in progress",
            f"the daemon aborts stale rebases on startup; to do it now: "
            f"git -C {vault} rebase --abort",
        )
    return CheckResult("vault: rebase", "ok", "no rebase in progress")


def _check_layout(vault: Path) -> CheckResult:
    missing = [f for f in AGENT_FOLDERS if not (vault / f).is_dir()]
    if missing:
        return CheckResult(
            "vault: layout",
            "fail",
            f"missing {', '.join(missing)}",
            f"cd {vault} && mkdir -p {' '.join(missing)}",
        )
    return CheckResult("vault: layout", "ok", ", ".join(AGENT_FOLDERS))


def check_read_roots(config: CoreConfig) -> CheckResult:
    """The vault must never be readable through `allowed_inputs` (skills use `kb`)."""
    overlapping = vault_overlaps(config.allowed_inputs, config.vault)
    if overlapping:
        return CheckResult(
            "read roots",
            "fail",
            f"allowed_inputs overlap the vault: {', '.join(map(str, overlapping))}",
            "remove them from allowed_inputs; the runner refuses to start otherwise",
        )
    return CheckResult("read roots", "ok", "allowed_inputs do not overlap the vault")


def check_folders(config: CoreConfig) -> list[CheckResult]:
    results: list[CheckResult] = []
    for name, path in [
        ("output root", config.output_root),
        *(("allowed input", p) for p in config.allowed_inputs),
    ]:
        if path.is_dir():
            results.append(CheckResult(name, "ok", str(path)))
        else:
            results.append(CheckResult(name, "warn", f"{path} does not exist", f"mkdir -p {path}"))
    return results


def check_modules(report: LoadReport) -> list[CheckResult]:
    results: list[CheckResult] = []
    for m in report.modules:
        name = f"module {m.id}"
        version = m.version or "?"
        problems = "; ".join(m.problems)
        if m.state == "enabled":
            results.append(CheckResult(name, "ok", f"{version} enabled"))
        elif m.state == "invalid":
            results.append(CheckResult(name, "fail", f"{version} invalid: {problems}"))
        elif NOT_ENABLED in m.problems:
            others = [p for p in m.problems if p != NOT_ENABLED]
            extra = f"; {'; '.join(others)}" if others else ""
            results.append(CheckResult(name, "ok", f"{version} (not enabled){extra}"))
        else:
            tools = [p.removeprefix(MISSING_TOOL) for p in m.problems if p.startswith(MISSING_TOOL)]
            hint = f"install {', '.join(tools)} (e.g. brew install {' '.join(tools)})"
            results.append(
                CheckResult(
                    name, "fail", f"{version} disabled: {problems}", hint if tools else None
                )
            )
        results += _skill_results(m)
    results.extend(
        CheckResult("modules", "fail", p, "claudechestra module add github:<owner>/<repo>")
        for p in report.problems
    )
    if not results:
        results.append(CheckResult("modules", "warn", "no modules installed"))
    return results


def _skill_results(m: ModuleReport) -> list[CheckResult]:
    """A warning per unavailable skill; for an enabled module, the hosts its skills reach."""
    results = [
        CheckResult(
            f"skill {u.name} unavailable", "warn", u.reason, f"brew install {' '.join(u.missing)}"
        )
        for u in m.unavailable
    ]
    if m.state == "enabled":
        unavailable = {u.name for u in m.unavailable}
        results += [
            CheckResult(f"skill {name} network", "ok", ", ".join(hosts))
            for name, hosts in m.network.items()
            if name not in unavailable
        ]
    return results


def render_text(results: Sequence[CheckResult]) -> str:
    lines: list[str] = []
    for r in results:
        lines.append(f"{_SYMBOLS[r.status]} {r.name}: {r.detail}")
        if r.hint:
            lines.append(f"    hint: {r.hint}")
    failures = sum(r.status == "fail" for r in results)
    warnings = sum(r.status == "warn" for r in results)
    if failures or warnings:
        lines.append(f"{_count(failures, 'failure')}, {_count(warnings, 'warning')}")
    else:
        lines.append("all checks passed")
    return "\n".join(lines)


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def render_json(results: Sequence[CheckResult]) -> str:
    return json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False)


def exit_code(results: Sequence[CheckResult]) -> int:
    return 1 if any(r.status == "fail" for r in results) else 0
