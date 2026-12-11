import pydantic
import pytest

from claudechestra.modules import Manifest, ManifestError, parse_manifest

MODULE = """
[module]
id = "audio"
name = "claudechestra-audio-mastering"
version = "0.1.0"
core = ">=0.1,<0.2"
description = "Loudness, conversion and analysis for audio files"
"""

SKILL = """
[[skills]]
name = "master_track"
entry = "claudechestra_audio_mastering.skills.master_track:MasterTrack"
risk = "write"
"""

EXAMPLE = (
    MODULE
    + """
[requirements]
system = ["ffmpeg"]

[settings]
target_lufs = -14.0
allowed_inputs = ["~/Music"]
output_dir = "~/AgentOutput/audio"
"""
    + SKILL
)


def test_example_manifest_parses() -> None:
    m = parse_manifest(EXAMPLE)

    assert m.module.id == "audio"
    assert m.module.core == ">=0.1,<0.2"
    assert m.requirements.system == ["ffmpeg"]
    assert m.settings["target_lufs"] == -14.0
    assert m.settings["allowed_inputs"] == ["~/Music"]
    assert len(m.skills) == 1
    assert m.skills[0].name == "master_track"
    assert m.skills[0].risk == "write"
    assert m.provides is None


def test_provides_only_manifest_uses_defaults() -> None:
    m = parse_manifest(
        MODULE + '[provides]\nnotifier = "claudechestra_telegram.notifier:TelegramNotifier"\n'
    )

    assert m.skills == []
    assert m.requirements.system == []
    assert m.settings == {}
    assert m.provides is not None
    assert m.provides.notifier == "claudechestra_telegram.notifier:TelegramNotifier"
    assert m.provides.task_store is None


def test_manifest_is_frozen() -> None:
    m = parse_manifest(EXAMPLE)

    with pytest.raises(pydantic.ValidationError):
        m.module = m.module  # type: ignore[misc]
    assert isinstance(m, Manifest)


def _replace(text: str, old: str, new: str) -> str:
    assert old in text
    return text.replace(old, new)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("[module\nid = 1", "invalid TOML", id="bad-toml"),
        pytest.param(SKILL, "module: Field required", id="missing-module"),
        pytest.param(_replace(EXAMPLE, 'id = "audio"', 'id = "Audio"'), "module.id", id="id-upper"),
        pytest.param(
            _replace(EXAMPLE, 'id = "audio"', 'id = "1audio"'), "module.id", id="id-digit"
        ),
        pytest.param(
            _replace(EXAMPLE, 'core = ">=0.1,<0.2"', 'core = "not a spec"'),
            "module.core: Value error, invalid version specifier",
            id="bad-core",
        ),
        pytest.param(
            _replace(EXAMPLE, 'version = "0.1.0"', 'version = "banana"'),
            "module.version: Value error, invalid version",
            id="bad-version",
        ),
        pytest.param(
            _replace(EXAMPLE, 'name = "master_track"', 'name = "Master-Track"'),
            "skills.0.name",
            id="bad-skill-name",
        ),
        pytest.param(
            EXAMPLE + SKILL,
            "duplicate skill names: master_track",
            id="duplicate-skill",
        ),
        pytest.param(
            _replace(EXAMPLE, ".master_track:MasterTrack", ".master_track.MasterTrack"),
            "skills.0.entry",
            id="entry-no-colon",
        ),
        pytest.param(
            _replace(EXAMPLE, "claudechestra_audio_mastering.skills", "bad-pkg.skills"),
            "skills.0.entry",
            id="entry-bad-path",
        ),
        pytest.param(
            _replace(EXAMPLE, ":MasterTrack", ":Outer.Inner"),
            "skills.0.entry",
            id="entry-dotted-attr",
        ),
        pytest.param(
            MODULE + '[provides]\nnotifier = "not an entry"\n',
            "provides.notifier",
            id="bad-provides-entry",
        ),
        pytest.param(
            _replace(EXAMPLE, 'risk = "write"', 'risk = "nuke"'),
            "skills.0.risk",
            id="bad-risk",
        ),
        pytest.param(
            MODULE, "at least one of [[skills]] or [provides]", id="no-skills-no-provides"
        ),
        pytest.param(
            MODULE + "[provides]\n",
            "at least one of [[skills]] or [provides]",
            id="empty-provides",
        ),
        pytest.param(
            _replace(EXAMPLE, "[[skills]]", "[[skill]]"),
            "skill: Extra inputs are not permitted",
            id="unknown-table",
        ),
        pytest.param(
            _replace(EXAMPLE, 'id = "audio"', 'id = "audio"\nauthor = "me"'),
            "module.author: Extra inputs are not permitted",
            id="unknown-module-key",
        ),
        pytest.param(
            _replace(EXAMPLE, "[settings]\ntarget_lufs = -14.0\n", "settings = 3\n"),
            "settings",
            id="settings-not-table",
        ),
    ],
)
def test_invalid_manifest_raises_readable_error(text: str, expected: str) -> None:
    with pytest.raises(ManifestError) as exc_info:
        parse_manifest(text)

    assert expected in str(exc_info.value)


def test_all_errors_reported_together() -> None:
    text = _replace(EXAMPLE, 'id = "audio"', 'id = "Audio"')
    text = _replace(text, 'risk = "write"', 'risk = "nuke"')

    with pytest.raises(ManifestError) as exc_info:
        parse_manifest(text)

    message = str(exc_info.value)
    assert "module.id" in message
    assert "skills.0.risk" in message


def test_manifest_error_is_value_error() -> None:
    assert issubclass(ManifestError, ValueError)


# --- per-skill requires and network (task 044) --------------------------------------------------


def skill_with(extra: str) -> str:
    return MODULE + SKILL + extra


def test_requires_and_network_parse() -> None:
    m = parse_manifest(
        skill_with('requires = ["yt-dlp"]\nnetwork = ["youtube.com", "youtu.be", "sndcdn.com"]\n')
    )

    assert m.skills[0].requires == ["yt-dlp"]
    assert m.skills[0].network == ["youtube.com", "youtu.be", "sndcdn.com"]


def test_requires_and_network_default_empty() -> None:
    entry = parse_manifest(skill_with("")).skills[0]
    assert (entry.requires, entry.network) == ([], [])


@pytest.mark.parametrize(
    "host",
    ["*.x.com", "1.2.3.4", "x.com:443", "YouTube.com", "localhost", "https://x.com", "x..com", ""],
)
def test_bad_hosts_are_refused_naming_the_field(host: str) -> None:
    with pytest.raises(ManifestError, match=r"skills\.0\.network"):
        parse_manifest(skill_with(f'network = ["{host}"]\n'))


def test_duplicate_hosts_are_refused() -> None:
    with pytest.raises(ManifestError, match=r"skills\.0.*duplicate.*youtube\.com"):
        parse_manifest(skill_with('network = ["youtube.com", "youtube.com"]\n'))


@pytest.mark.parametrize("tool", ["", "yt dlp", "bin/yt-dlp"])
def test_bad_tool_names_are_refused(tool: str) -> None:
    with pytest.raises(ManifestError, match=r"skills\.0\.requires"):
        parse_manifest(skill_with(f'requires = ["{tool}"]\n'))


def test_duplicate_tools_are_refused() -> None:
    with pytest.raises(ManifestError, match=r"skills\.0.*duplicate.*yt-dlp"):
        parse_manifest(skill_with('requires = ["yt-dlp", "yt-dlp"]\n'))
