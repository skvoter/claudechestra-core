from pathlib import Path

import pytest

from claudechestra.config import (
    DEFAULT_NAMER_MODEL,
    DEFAULT_PLANNER_MODEL,
    ConfigError,
    CoreConfig,
    default_config_path,
    load_config,
    merge_module_settings,
)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "home"


def write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_default_config_path(home: Path) -> None:
    assert default_config_path(home) == home / ".config/claudechestra/config.toml"


def test_minimal_config_loads_with_defaults(tmp_path: Path, home: Path) -> None:
    config = load_config(write_config(tmp_path, 'vault = "~/Vault"\n'), home)

    assert config == CoreConfig(
        vault=home / "Vault",
        poll_interval_s=45,
        state_dir=home / ".local/state/claudechestra",
        output_root=home / "AgentOutput",
        allowed_inputs=[home / "Music", home / "Movies", home / "Downloads"],
        run_timeout_s=1800,
        planner_model=DEFAULT_PLANNER_MODEL,
        namer_model=DEFAULT_NAMER_MODEL,
        enabled_modules=[],
        modules={},
        monitoring={},
    )


def test_full_config_round_trips(tmp_path: Path, home: Path) -> None:
    text = """
vault = "/abs/Vault"
poll_interval_s = 30
state_dir = "~/state"
output_root = "/out"
allowed_inputs = ["~/Bounces", "/Volumes/Media"]
run_timeout_s = 600
planner_model = "claude-sonnet-5-5"
namer_model = "claude-sonnet-5-5"
enabled_modules = ["audio"]

[modules.audio]
lufs = -14
max_tokens = 1000
"""
    config = load_config(write_config(tmp_path, text), home)

    assert config.vault == Path("/abs/Vault")
    assert config.poll_interval_s == 30
    assert config.state_dir == home / "state"
    assert config.output_root == Path("/out")
    assert config.allowed_inputs == [home / "Bounces", Path("/Volumes/Media")]
    assert config.run_timeout_s == 600
    assert config.planner_model == "claude-sonnet-5-5"
    assert config.namer_model == "claude-sonnet-5-5"
    assert config.enabled_modules == ["audio"]
    assert config.modules == {"audio": {"lufs": -14, "max_tokens": 1000}}


@pytest.mark.parametrize("value", [5, 29, 61])
def test_poll_interval_out_of_range_is_rejected(tmp_path: Path, home: Path, value: int) -> None:
    path = write_config(tmp_path, f'vault = "~/V"\npoll_interval_s = {value}\n')

    with pytest.raises(ConfigError) as exc:
        load_config(path, home)

    assert str(path) in str(exc.value)
    assert "poll_interval_s" in str(exc.value)


def test_unknown_key_is_rejected(tmp_path: Path, home: Path) -> None:
    path = write_config(tmp_path, 'vault = "~/V"\npol_interval = 45\n')

    with pytest.raises(ConfigError, match="pol_interval"):
        load_config(path, home)


def test_missing_vault_is_rejected(tmp_path: Path, home: Path) -> None:
    path = write_config(tmp_path, "poll_interval_s = 45\n")

    with pytest.raises(ConfigError, match="vault"):
        load_config(path, home)


def test_missing_file_is_a_config_error(tmp_path: Path, home: Path) -> None:
    path = tmp_path / "nope.toml"

    with pytest.raises(ConfigError, match=r"nope\.toml"):
        load_config(path, home)


def test_invalid_toml_is_a_config_error(tmp_path: Path, home: Path) -> None:
    path = write_config(tmp_path, "vault = \n")

    with pytest.raises(ConfigError, match=r"config\.toml"):
        load_config(path, home)


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ('anthropic_api_key = "sk"', "anthropic_api_key"),
        ('api_key = "sk"', "api_key"),
        ('API-KEY = "sk"', "API-KEY"),
        ('apikey = "sk"', "apikey"),
        ('github_token = "t"', "github_token"),
        ('password = "p"', "password"),
        ('client_secret = "s"', "client_secret"),
        ('[modules.telegram]\nbot_token = "t"', "modules.telegram.bot_token"),
    ],
)
def test_secret_looking_keys_are_rejected(tmp_path: Path, home: Path, text: str, key: str) -> None:
    path = write_config(tmp_path, f'vault = "~/V"\n{text}\n')

    with pytest.raises(ConfigError) as exc:
        load_config(path, home)

    message = str(exc.value)
    assert str(path) in message
    assert key in message
    assert "Keychain" in message


def test_token_like_but_not_secret_keys_are_allowed(tmp_path: Path, home: Path) -> None:
    text = 'vault = "~/V"\n[modules.x]\nmax_tokens = 1000\ntokenizer = "t"\n'

    config = load_config(write_config(tmp_path, text), home)

    assert config.modules["x"] == {"max_tokens": 1000, "tokenizer": "t"}


def test_monitoring_section_is_kept_unvalidated(tmp_path: Path, home: Path) -> None:
    text = 'vault = "~/V"\n[monitoring]\nhost = "127.0.0.1"\nport = 8765\nrefresh_s = 15\n'

    config = load_config(write_config(tmp_path, text), home)

    assert config.monitoring == {"host": "127.0.0.1", "port": 8765, "refresh_s": 15}


def test_monitoring_section_secret_keys_are_rejected(tmp_path: Path, home: Path) -> None:
    path = write_config(tmp_path, 'vault = "~/V"\n[monitoring]\napi_key = "x"\n')

    with pytest.raises(ConfigError, match=r"monitoring\.api_key"):
        load_config(path, home)


def test_monitoring_typo_is_still_an_unknown_key(tmp_path: Path, home: Path) -> None:
    path = write_config(tmp_path, 'vault = "~/V"\n[monitorin]\nport = 8765\n')

    with pytest.raises(ConfigError, match="monitorin"):
        load_config(path, home)


DEFAULTS = {"lufs": -16, "format": "wav"}


def test_merge_defaults_pass_through() -> None:
    assert merge_module_settings(DEFAULTS, {}, {}, "audio") == DEFAULTS


def test_merge_config_beats_defaults() -> None:
    merged = merge_module_settings(DEFAULTS, {"lufs": -14}, {}, "audio")

    assert merged == {"lufs": -14, "format": "wav"}


def test_merge_env_beats_config() -> None:
    env = {"CLAUDECHESTRA_AUDIO_LUFS": "-9"}

    merged = merge_module_settings(DEFAULTS, {"lufs": -14}, env, "audio")

    assert merged == {"lufs": "-9", "format": "wav"}


def test_merge_env_can_override_a_key_only_in_config() -> None:
    env = {"CLAUDECHESTRA_AUDIO_EXTRA": "y"}

    assert merge_module_settings({}, {"extra": "x"}, env, "audio") == {"extra": "y"}


def test_merge_ignores_other_modules_and_unprefixed_vars() -> None:
    env = {"CLAUDECHESTRA_VIDEO_LUFS": "-1", "LUFS": "-2", "AUDIO_LUFS": "-3"}

    assert merge_module_settings(DEFAULTS, {}, env, "audio") == DEFAULTS


def test_merge_ignores_env_for_unknown_keys() -> None:
    env = {"CLAUDECHESTRA_AUDIO_LUFZ": "-1", "CLAUDECHESTRA_AUDIO_PRO_LUFS": "-2"}

    assert merge_module_settings(DEFAULTS, {}, env, "audio") == DEFAULTS


def test_merge_module_id_with_dash() -> None:
    env = {"CLAUDECHESTRA_AUDIO_TOOLS_FORMAT": "flac"}

    merged = merge_module_settings(DEFAULTS, {}, env, "audio-tools")

    assert merged == {"lufs": -16, "format": "flac"}


def test_merge_does_not_mutate_inputs() -> None:
    defaults = dict(DEFAULTS)
    overrides = {"lufs": -14}

    merge_module_settings(defaults, overrides, {"CLAUDECHESTRA_AUDIO_LUFS": "-9"}, "audio")

    assert defaults == DEFAULTS
    assert overrides == {"lufs": -14}


def test_log_level_defaults_to_info(tmp_path: Path, home: Path) -> None:
    assert load_config(write_config(tmp_path, 'vault = "~/Vault"\n'), home).log_level == "INFO"


@pytest.mark.parametrize("level", ["DEBUG", "INFO", "WARNING"])
def test_log_level_accepts_known_levels(tmp_path: Path, home: Path, level: str) -> None:
    path = write_config(tmp_path, f'vault = "~/Vault"\nlog_level = "{level}"\n')

    assert load_config(path, home).log_level == level


def test_log_level_rejects_unknown(tmp_path: Path, home: Path) -> None:
    path = write_config(tmp_path, 'vault = "~/Vault"\nlog_level = "TRACE"\n')

    with pytest.raises(ConfigError, match="log_level"):
        load_config(path, home)


def test_namer_model_default_is_haiku() -> None:
    assert DEFAULT_NAMER_MODEL == "claude-haiku-5-5"
