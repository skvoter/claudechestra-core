import json
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from claudechestra.config import CoreConfig
from claudechestra.doctor import (
    CheckResult,
    DoctorDeps,
    check_api_key,
    check_config,
    check_folders,
    check_git,
    check_modules,
    check_read_roots,
    check_vault,
    exit_code,
    render_json,
    render_text,
    run_checks,
)
from claudechestra.modules.loader import LoadReport, ModuleReport, UnavailableSkill
from claudechestra.secrets import ANTHROPIC_API_KEY
from tests.fakes import FakeSecretStore
from tests.gitrepo import GIT, Vaults, git, needs_git, owner_commit
from tests.rundeps import FAKE, which_from, write_config

KEY = "sk-ant-very-secret-value"


class BrokenSecretStore:
    def get(self, name: str) -> str | None:
        raise RuntimeError("no keyring backend")


def statuses(results: list[CheckResult]) -> dict[str, str]:
    return {r.name: r.status for r in results}


def add_layout(vault: Path) -> None:
    for name in ("Inbox", "Tasks", "Logs"):
        (vault / "Agent" / name).mkdir(parents=True, exist_ok=True)


def healthy_deps(tmp_path: Path, vaults: Vaults) -> DoctorDeps:
    add_layout(vaults.mac)
    assert GIT is not None
    return DoctorDeps(
        config_path=write_config(tmp_path, vaults.mac),
        home=tmp_path,
        secrets=FakeSecretStore({ANTHROPIC_API_KEY: KEY}),
        entry_points=[FAKE],
        env={},
        which=which_from({"git": GIT, "fake-tool": "/opt/bin/fake-tool"}),
    )


def config_for(tmp_path: Path, **kw: object) -> CoreConfig:
    return CoreConfig.model_validate({"vault": tmp_path / "vault", **kw})


# --- rendering --------------------------------------------------------------


RESULTS = [
    CheckResult("git", "ok", "/usr/bin/git"),
    CheckResult("vault: kill switch", "warn", "Agent/STOP.md present", "delete it"),
    CheckResult("anthropic api key", "fail", "not found", "keyring set"),
]


def test_render_text_symbols_hints_and_summary() -> None:
    lines = render_text(RESULTS).splitlines()

    assert lines[0] == "✓ git: /usr/bin/git"
    assert lines[1] == "! vault: kill switch: Agent/STOP.md present"
    assert lines[2] == "    hint: delete it"
    assert lines[3] == "✗ anthropic api key: not found"
    assert lines[4] == "    hint: keyring set"
    assert lines[-1] == "1 failure, 1 warning"


def test_render_text_all_ok_summary() -> None:
    assert render_text([RESULTS[0]]).splitlines()[-1] == "all checks passed"


def test_render_json_round_trips() -> None:
    data = json.loads(render_json(RESULTS))

    assert data[2] == {
        "name": "anthropic api key",
        "status": "fail",
        "detail": "not found",
        "hint": "keyring set",
    }
    assert data[0]["hint"] is None


def test_exit_code_fails_only_on_failure() -> None:
    assert exit_code(RESULTS[:2]) == 0
    assert exit_code(RESULTS) == 1


# --- git, config, key -------------------------------------------------------


def test_git_found_and_missing() -> None:
    found = check_git(which_from({"git": "/usr/bin/git"}))
    missing = check_git(which_from({}))

    assert (found.status, found.detail) == ("ok", "/usr/bin/git")
    assert missing.status == "fail"
    assert missing.hint is not None
    assert "xcode-select --install" in missing.hint


def test_config_valid(tmp_path: Path) -> None:
    path = write_config(tmp_path, tmp_path / "vault")

    result, config = check_config(path, tmp_path)

    assert result.status == "ok"
    assert str(path) in result.detail
    assert config is not None
    assert config.vault == tmp_path / "vault"


def test_config_with_monitoring_section_is_valid(tmp_path: Path) -> None:
    path = write_config(tmp_path, tmp_path / "vault")
    with path.open("a", encoding="utf-8") as f:
        f.write('\n[monitoring]\nhost = "127.0.0.1"\nport = 8765\n')

    result, config = check_config(path, tmp_path)

    assert result.status == "ok", result.detail
    assert config is not None
    assert config.monitoring == {"host": "127.0.0.1", "port": 8765}


def test_config_missing(tmp_path: Path) -> None:
    result, config = check_config(tmp_path / "nope.toml", tmp_path)

    assert result.status == "fail"
    assert "nope.toml" in result.detail
    assert config is None


def test_config_with_secret_never_prints_it(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(f'vault = "~/Vault"\napi_key = "{KEY}"\n')

    result, config = check_config(path, tmp_path)

    assert result.status == "fail"
    assert "api_key" in result.detail
    assert KEY not in render_text([result])
    assert config is None


def test_api_key_present_is_never_printed() -> None:
    result = check_api_key(FakeSecretStore({ANTHROPIC_API_KEY: KEY}))

    assert result.status == "ok"
    assert KEY not in render_text([result])
    assert KEY[:6] not in render_text([result])


def test_api_key_missing_hints_keychain_command() -> None:
    result = check_api_key(FakeSecretStore())

    assert result.status == "fail"
    assert result.hint is not None
    assert "keyring set claudechestra anthropic_api_key" in result.hint


def test_api_key_store_error() -> None:
    result = check_api_key(BrokenSecretStore())

    assert result.status == "fail"
    assert "no keyring backend" in result.detail


# --- vault ------------------------------------------------------------------


@needs_git
def test_vault_healthy(vaults: Vaults) -> None:
    add_layout(vaults.mac)

    results = check_vault(vaults.mac)

    assert statuses(results) == {
        "vault: path": "ok",
        "vault: git repo": "ok",
        "vault: remote": "ok",
        "vault: layout": "ok",
        "vault: rebase": "ok",
        "vault: kill switch": "ok",
    }


def test_vault_path_missing_skips_the_rest(tmp_path: Path) -> None:
    results = check_vault(tmp_path / "missing")

    assert statuses(results) == {"vault: path": "fail"}


@needs_git
def test_vault_plain_directory_is_not_a_repo(tmp_path: Path) -> None:
    (tmp_path / "vault").mkdir()

    results = check_vault(tmp_path / "vault")

    assert statuses(results) == {"vault: path": "ok", "vault: git repo": "fail"}


@needs_git
def test_vault_folder_inside_another_repo_is_not_the_repo(vaults: Vaults) -> None:
    results = check_vault(vaults.mac / "Agent")

    assert statuses(results)["vault: git repo"] == "fail"
    assert "vault: remote" not in statuses(results)


@needs_git
def test_vault_without_remote(vaults: Vaults) -> None:
    git(vaults.mac, "remote", "remove", "origin")

    result = statuses(check_vault(vaults.mac))

    assert result["vault: remote"] == "fail"


@needs_git
def test_vault_without_upstream(vaults: Vaults) -> None:
    git(vaults.mac, "checkout", "-q", "-b", "local-only")

    results = check_vault(vaults.mac)

    remote = next(r for r in results if r.name == "vault: remote")
    assert remote.status == "fail"
    assert "upstream" in remote.detail


@needs_git
def test_vault_missing_agent_folders(vaults: Vaults) -> None:
    (vaults.mac / "Agent" / "Inbox").mkdir()

    results = check_vault(vaults.mac)

    layout = next(r for r in results if r.name == "vault: layout")
    assert layout.status == "fail"
    assert "Agent/Logs" in layout.detail
    assert "Agent/Inbox" not in layout.detail


@needs_git
def test_vault_rebase_in_progress_is_a_warning(vaults: Vaults) -> None:
    add_layout(vaults.mac)
    owner_commit(vaults.phone, "Agent/Tasks/t.md", "phone\n")
    git(vaults.phone, "push", "-q")
    owner_commit(vaults.mac, "Agent/Tasks/t.md", "mac\n")
    git(vaults.mac, "pull", "--rebase", "-q", check=False)

    results = check_vault(vaults.mac)

    rebase = next(r for r in results if r.name == "vault: rebase")
    assert rebase.status == "warn"
    assert rebase.hint is not None
    assert "rebase --abort" in rebase.hint
    assert "startup" in rebase.hint


@needs_git
def test_vault_stop_file_is_a_warning(vaults: Vaults) -> None:
    add_layout(vaults.mac)
    (vaults.mac / "Agent" / "STOP.md").write_text("stop\n")

    results = check_vault(vaults.mac)

    assert statuses(results)["vault: kill switch"] == "warn"
    assert exit_code(results) == 0


def test_vault_git_timeout_fails(tmp_path: Path) -> None:
    def timing_out(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(["git", *args], 60)

    results = check_vault(tmp_path, run=timing_out)

    assert statuses(results) == {"vault: path": "ok", "vault: git": "fail"}


# --- read roots and folders --------------------------------------------------


def test_read_roots_apart_from_vault_ok(tmp_path: Path) -> None:
    config = config_for(tmp_path, allowed_inputs=[tmp_path / "Music"])

    assert check_read_roots(config).status == "ok"


def test_read_root_equal_to_vault_fails(tmp_path: Path) -> None:
    config = config_for(tmp_path, allowed_inputs=[tmp_path / "Music", tmp_path / "vault"])

    result = check_read_roots(config)

    assert result.status == "fail"
    assert str(tmp_path / "vault") in result.detail
    assert "Music" not in result.detail


def test_read_root_inside_vault_fails(tmp_path: Path) -> None:
    config = config_for(tmp_path, allowed_inputs=[tmp_path / "vault" / "KB"])

    assert check_read_roots(config).status == "fail"


def test_read_root_containing_vault_fails(tmp_path: Path) -> None:
    config = config_for(tmp_path, allowed_inputs=[tmp_path])

    assert check_read_roots(config).status == "fail"


def test_read_root_reaching_vault_through_symlink_fails(tmp_path: Path) -> None:
    (tmp_path / "vault").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "vault")
    config = config_for(tmp_path, allowed_inputs=[tmp_path / "link"])

    assert check_read_roots(config).status == "fail"


def test_folders_present_and_missing(tmp_path: Path) -> None:
    (tmp_path / "Music").mkdir()
    config = config_for(
        tmp_path,
        output_root=tmp_path / "Out",
        allowed_inputs=[tmp_path / "Music", tmp_path / "Movies"],
    )

    results = check_folders(config)

    assert [(r.status, r.detail) for r in results] == [
        ("warn", f"{tmp_path / 'Out'} does not exist"),
        ("ok", str(tmp_path / "Music")),
        ("warn", f"{tmp_path / 'Movies'} does not exist"),
    ]
    assert all(r.hint == f"mkdir -p {r.detail.split()[0]}" for r in results if r.hint)


# --- modules ----------------------------------------------------------------


def report_of(*modules: ModuleReport, problems: tuple[str, ...] = ()) -> LoadReport:
    return LoadReport(modules, problems)


def test_module_enabled_ok() -> None:
    (result,) = check_modules(report_of(ModuleReport("audio", "1.0", "enabled")))

    assert (result.name, result.status) == ("module audio", "ok")
    assert "1.0" in result.detail


def test_module_not_enabled_is_ok_and_says_so() -> None:
    report = report_of(ModuleReport("audio", "1.0", "disabled", ("not listed in enabled_modules",)))

    (result,) = check_modules(report)

    assert result.status == "ok"
    assert "(not enabled)" in result.detail


def test_module_missing_tool_fails_naming_it() -> None:
    report = report_of(ModuleReport("audio", "1.0", "disabled", ("missing system tool: ffmpeg",)))

    (result,) = check_modules(report)

    assert result.status == "fail"
    assert "disabled" in result.detail
    assert "missing system tool: ffmpeg" in result.detail
    assert result.hint is not None
    assert "ffmpeg" in result.hint


def test_module_invalid_fails_with_problems() -> None:
    report = report_of(
        ModuleReport("audio", "1.0", "invalid", ("requires core >=0.2, running 0.1.0",))
    )

    (result,) = check_modules(report)

    assert result.status == "fail"
    assert "requires core >=0.2, running 0.1.0" in result.detail


def test_enabled_module_not_installed_fails() -> None:
    report = report_of(problems=("enabled module 'audio' is not installed",))

    (result,) = check_modules(report)

    assert result.status == "fail"
    assert "audio" in result.detail
    assert result.hint is not None
    assert "module add" in result.hint


def audio_with_download(state: str) -> ModuleReport:
    problems = () if state == "enabled" else ("not listed in enabled_modules",)
    return ModuleReport(
        "audio_mastering",
        "0.2.0",
        state,  # type: ignore[arg-type]
        problems,
        unavailable=(UnavailableSkill("audio_mastering.download_track", ("yt-dlp",)),),
        network={"audio_mastering.download_track": ("youtube.com", "youtu.be")},
    )


def test_unavailable_skill_warns_with_the_tool() -> None:
    module, skill = check_modules(report_of(audio_with_download("enabled")))

    assert module.status == "ok"
    assert (skill.status, skill.hint) == ("warn", "brew install yt-dlp")
    assert render_text([skill]).splitlines()[0] == (
        "! skill audio_mastering.download_track unavailable: missing system tool yt-dlp"
    )


def test_network_skills_of_enabled_modules_are_listed_with_hosts() -> None:
    report = report_of(
        ModuleReport(
            "audio_mastering",
            "0.2.0",
            "enabled",
            network={"audio_mastering.download_track": ("youtube.com", "youtu.be")},
        )
    )

    _, hosts = check_modules(report)

    assert (hosts.name, hosts.status) == ("skill audio_mastering.download_track network", "ok")
    assert hosts.detail == "youtube.com, youtu.be"
    assert json.loads(render_json([hosts]))[0]["detail"] == "youtube.com, youtu.be"


def test_unavailable_skill_is_not_listed_as_reaching_the_network() -> None:
    names = [r.name for r in check_modules(report_of(audio_with_download("enabled")))]
    assert not any(n.endswith(" network") for n in names)


def test_disabled_module_lists_no_network_skills() -> None:
    results = check_modules(report_of(audio_with_download("disabled")))
    assert [r.name for r in results] == [
        "module audio_mastering",
        "skill audio_mastering.download_track unavailable",
    ]


def test_no_modules_warns() -> None:
    (result,) = check_modules(report_of())

    assert (result.name, result.status) == ("modules", "warn")


# --- run_checks ---------------------------------------------------------------


@needs_git
def test_healthy_setup_all_ok(tmp_path: Path, vaults: Vaults) -> None:
    results = run_checks(healthy_deps(tmp_path, vaults))

    assert {r.status for r in results} == {"ok"}, render_text(results)
    names = [r.name for r in results]
    assert names[:3] == ["git", "config", "anthropic api key"]
    assert "read roots" in names
    assert "module fake" in names
    assert exit_code(results) == 0


@needs_git
def test_stop_file_warns_but_exits_zero(tmp_path: Path, vaults: Vaults) -> None:
    deps = healthy_deps(tmp_path, vaults)
    (vaults.mac / "Agent" / "STOP.md").write_text("stop\n")

    results = run_checks(deps)

    assert [r.name for r in results if r.status != "ok"] == ["vault: kill switch"]
    assert exit_code(results) == 0


@needs_git
def test_missing_system_tool_reported(tmp_path: Path, vaults: Vaults) -> None:
    assert GIT is not None
    deps = replace(healthy_deps(tmp_path, vaults), which=which_from({"git": GIT}))

    results = run_checks(deps)

    fake = next(r for r in results if r.name == "module fake")
    assert fake.status == "fail"
    assert "missing system tool: fake-tool" in fake.detail
    assert exit_code(results) == 1


def test_bad_config_skips_dependent_checks(tmp_path: Path) -> None:
    deps = DoctorDeps(
        config_path=tmp_path / "missing.toml",
        home=tmp_path,
        secrets=FakeSecretStore(),
        entry_points=[FAKE],
        env={},
        which=which_from({"git": "/usr/bin/git"}),
    )

    results = run_checks(deps)

    assert statuses(results) == {"git": "ok", "config": "fail", "anthropic api key": "fail"}


def test_missing_git_skips_vault_git_checks(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    deps = DoctorDeps(
        config_path=write_config(tmp_path, vault, enabled="[]"),
        home=tmp_path,
        secrets=FakeSecretStore({ANTHROPIC_API_KEY: KEY}),
        entry_points=[],
        env={},
        which=which_from({}),
    )

    names = [r.name for r in run_checks(deps)]

    assert "git" in names
    assert "vault: path" in names
    assert "vault: git repo" not in names
    assert "modules" in names


def test_from_environment_uses_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    deps = DoctorDeps.from_environment()

    assert deps.home == tmp_path
    assert deps.config_path == tmp_path / ".config/claudechestra/config.toml"
