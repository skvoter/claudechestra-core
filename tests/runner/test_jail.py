"""Path jail: every rule in specs/safety.md "Path jail" has a named test here."""

import errno
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from claudechestra.interfaces import Files
from claudechestra.runner.jail import (
    JailedFiles,
    JailPolicyError,
    PathJail,
    readable_path,
    vault_overlaps,
)


@dataclass
class Env:
    music: Path
    downloads: Path
    outside: Path
    out: Path
    song: Path
    secret: Path
    jail: PathJail
    files: JailedFiles


@pytest.fixture
def env(tmp_path: Path) -> Env:
    roots = tmp_path / "roots"
    music = roots / "Music"
    downloads = roots / "Downloads"
    outside = tmp_path / "outside"
    out = tmp_path / "out" / "run-1"
    for d in (music, downloads, outside, out):
        d.mkdir(parents=True)
    song = music / "song.wav"
    song.write_bytes(b"RIFF-song")
    secret = outside / "secret.txt"
    secret.write_text("secret")
    jail = PathJail([music, downloads], out)
    return Env(music, downloads, outside, out, song, secret, jail, JailedFiles(jail))


def _case_insensitive_fs(path: Path) -> bool:
    probe = path / "CaseProbe"
    probe.touch()
    try:
        return (path / "caseprobe").exists()
    finally:
        probe.unlink()


# --- read only from the allowlist ---------------------------------------------


def test_read_inside_root_ok(env: Env) -> None:
    assert env.jail.check_read(env.song) == env.song.resolve()
    assert env.files.read_bytes(env.song) == b"RIFF-song"
    assert env.files.read_text(str(env.song)) == "RIFF-song"
    with env.files.open_read(env.song) as f:
        assert f.read() == b"RIFF-song"


def test_read_output_dir_ok(env: Env) -> None:
    made = env.out / "made.txt"
    made.write_text("x")
    assert env.files.read_text(made) == "x"


def test_read_outside_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError):
        env.files.read_bytes(env.secret)


def test_read_dotdot_escape_refused(env: Env) -> None:
    sneaky = env.music / ".." / ".." / "outside" / "secret.txt"
    with pytest.raises(JailPolicyError):
        env.files.read_text(sneaky)


def test_read_symlink_escape_refused(env: Env) -> None:
    (env.music / "link.txt").symlink_to(env.secret)
    (env.music / "linkdir").symlink_to(env.outside, target_is_directory=True)
    with pytest.raises(JailPolicyError):
        env.files.read_text(env.music / "link.txt")
    with pytest.raises(JailPolicyError):
        env.files.read_text(env.music / "linkdir" / "secret.txt")


def test_read_symlink_inside_root_ok(env: Env) -> None:
    (env.downloads / "alias.wav").symlink_to(env.song)
    assert env.files.read_bytes(env.downloads / "alias.wav") == b"RIFF-song"


def test_relative_and_tilde_paths_refused(env: Env) -> None:
    for path in ("~/Music/song.wav", "song.wav", "", Path("song.wav")):
        with pytest.raises(JailPolicyError, match="absolute"):
            env.jail.check_read(path)


def test_prefix_sibling_refused(env: Env) -> None:
    sibling = env.music.parent / "Music2"
    sibling.mkdir()
    (sibling / "x.wav").write_bytes(b"x")
    with pytest.raises(JailPolicyError):
        env.files.read_bytes(sibling / "x.wav")


def test_error_names_rule(env: Env) -> None:
    with pytest.raises(JailPolicyError, match="read refused") as info:
        env.jail.check_read(env.secret)
    assert str(env.secret.resolve()) in str(info.value)


def test_jail_error_is_permission_error() -> None:
    assert issubclass(JailPolicyError, PermissionError)


def test_exists_and_list_dir_inside_roots(env: Env) -> None:
    assert env.files.exists(env.song)
    assert not env.files.exists(env.music / "missing.wav")
    (env.music / "a.wav").write_bytes(b"a")
    assert env.files.list_dir(env.music) == [env.music / "a.wav", env.song]


def test_exists_and_list_dir_outside_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError):
        env.files.exists(env.secret)
    with pytest.raises(JailPolicyError):
        env.files.list_dir(env.outside)


# --- write only to the output dir, or new files beside the input ---------------


def test_write_new_in_output_dir_ok(env: Env) -> None:
    written = env.files.write_new(env.files.output_path("master.wav"), b"data")
    assert written == env.out / "master.wav"
    assert written.read_bytes() == b"data"
    text = env.files.write_new(env.out / "notes.txt", "héllo")
    assert text.read_text(encoding="utf-8") == "héllo"


def test_output_path_inside_output_dir(env: Env) -> None:
    assert env.files.output_path("a.wav") == env.out / "a.wav"
    assert env.files.output_path("sub/a.wav") == env.out / "sub" / "a.wav"
    assert not (env.out / "a.wav").exists()


def test_output_path_dotdot_refused(env: Env) -> None:
    for name in ("../escape.wav", "sub/../../x", "/abs/x.wav", ""):
        with pytest.raises(JailPolicyError):
            env.files.output_path(name)


def test_write_new_beside_allowed_input_ok(env: Env) -> None:
    written = env.files.write_new(env.music / "song.master.wav", b"m")
    assert written.read_bytes() == b"m"


def test_write_new_beside_non_allowed_file_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError, match="write refused"):
        env.files.write_new(env.outside / "new.txt", b"x")
    assert not (env.outside / "new.txt").exists()


def test_write_new_through_dangling_symlink_refused(env: Env) -> None:
    (env.out / "x.txt").symlink_to(env.outside / "new.txt")
    with pytest.raises(JailPolicyError):
        env.files.write_new(env.out / "x.txt", b"x")
    assert not (env.outside / "new.txt").exists()


def test_write_new_missing_parent_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError, match="folder"):
        env.files.write_new(env.out / "nope" / "x.txt", b"x")


def test_check_new_file_does_not_create(env: Env) -> None:
    target = env.out / "later.wav"
    assert env.jail.check_new_file(target) == target.resolve()
    assert not target.exists()


# --- never overwrite originals ---------------------------------------------------


def test_write_new_over_original_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError, match="exists"):
        env.files.write_new(env.song, b"overwritten")
    assert env.song.read_bytes() == b"RIFF-song"


def test_write_new_existing_in_output_dir_refused(env: Env) -> None:
    env.files.write_new(env.out / "a.txt", b"first")
    with pytest.raises(JailPolicyError, match="exists"):
        env.files.write_new(env.out / "a.txt", b"second")
    assert (env.out / "a.txt").read_bytes() == b"first"


# --- no deletes ------------------------------------------------------------------


def test_files_api_has_no_destructive_methods() -> None:
    forbidden = {"delete", "remove", "unlink", "rmdir", "chmod", "write", "overwrite", "rename"}
    assert not forbidden & set(dir(JailedFiles))


def test_jailed_files_satisfies_files_protocol(env: Env) -> None:
    files: Files = env.files
    assert files is env.files


# --- moves only into newly created folders ---------------------------------------


def test_make_dir_records_created(env: Env) -> None:
    made = env.files.make_dir(env.music / "Album")
    assert made.is_dir()
    assert env.jail.check_move(env.song, made) == made / "song.wav"


def test_make_dir_existing_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError, match="exists"):
        env.files.make_dir(env.downloads)


def test_make_dir_outside_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError):
        env.files.make_dir(env.outside / "new")
    assert not (env.outside / "new").exists()


def test_move_into_created_dir_ok(env: Env) -> None:
    album = env.files.make_dir(env.music / "Album")
    moved = env.files.move(env.song, album)
    assert moved == album / "song.wav"
    assert moved.read_bytes() == b"RIFF-song"
    assert not env.song.exists()


def test_move_into_preexisting_dir_refused(env: Env) -> None:
    with pytest.raises(JailPolicyError, match="created by this run"):
        env.files.move(env.song, env.downloads)
    with pytest.raises(JailPolicyError, match="created by this run"):
        env.files.move(env.song, env.out)
    assert env.song.exists()


def test_move_from_outside_refused(env: Env) -> None:
    album = env.files.make_dir(env.music / "Album")
    with pytest.raises(JailPolicyError):
        env.files.move(env.secret, album)
    assert env.secret.exists()


def test_move_directory_refused(env: Env) -> None:
    album = env.files.make_dir(env.music / "Album")
    sub = env.music / "Sub"
    sub.mkdir()
    with pytest.raises(JailPolicyError, match="file"):
        env.files.move(sub, album)


def test_move_onto_existing_name_refused(env: Env) -> None:
    album = env.files.make_dir(env.music / "Album")
    env.files.write_new(album / "song.wav", b"other")
    with pytest.raises(JailPolicyError, match="exists"):
        env.files.move(env.song, album)
    assert env.song.read_bytes() == b"RIFF-song"
    assert (album / "song.wav").read_bytes() == b"other"


def test_move_into_created_dir_via_symlink_alias(env: Env) -> None:
    album = env.files.make_dir(env.music / "Album")
    (env.downloads / "alias").symlink_to(album, target_is_directory=True)
    (env.downloads / "old").symlink_to(env.out, target_is_directory=True)
    with pytest.raises(JailPolicyError):
        env.files.move(env.song, env.downloads / "old")
    assert env.files.move(env.song, env.downloads / "alias") == album / "song.wav"


def test_move_cross_device_refused(env: Env) -> None:
    def cross_device_link(src: Path, dst: Path) -> None:
        raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))

    files = JailedFiles(env.jail, link=cross_device_link)
    album = files.make_dir(env.music / "Album")
    with pytest.raises(JailPolicyError, match="across volumes"):
        files.move(env.song, album)
    assert env.song.exists()


# --- case-insensitive filesystems (APFS default) ---------------------------------


@pytest.fixture
def ci_env(env: Env) -> Env:
    if not _case_insensitive_fs(env.music):
        pytest.skip("filesystem is case-sensitive")
    return env


def test_case_variant_path_inside_root_ok(ci_env: Env) -> None:
    variant = ci_env.music.parent / "music" / "song.wav"
    assert ci_env.files.read_bytes(variant) == b"RIFF-song"
    written = ci_env.files.write_new(ci_env.music.parent / "MUSIC" / "new.wav", b"n")
    assert (ci_env.music / "new.wav").read_bytes() == b"n"
    assert written.name == "new.wav"


def test_case_variant_created_dir_move_ok(ci_env: Env) -> None:
    ci_env.files.make_dir(ci_env.music / "New")
    moved = ci_env.files.move(ci_env.song, ci_env.music / "new")
    assert (ci_env.music / "New" / "song.wav").read_bytes() == b"RIFF-song"
    assert moved.name == "song.wav"


def test_case_variant_does_not_escape(ci_env: Env) -> None:
    other = ci_env.music.parent / "MUSIC2"
    other.mkdir()
    (other / "x.wav").write_bytes(b"x")
    with pytest.raises(JailPolicyError):
        ci_env.files.read_bytes(other / "x.wav")
    with pytest.raises(JailPolicyError):
        ci_env.files.read_bytes(ci_env.outside.parent / "OUTSIDE" / "secret.txt")


def test_move_other_os_error_propagates(env: Env) -> None:
    def denied_link(src: Path, dst: Path) -> None:
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))

    files = JailedFiles(env.jail, link=denied_link)
    album = files.make_dir(env.music / "Album")
    with pytest.raises(PermissionError) as info:
        files.move(env.song, album)
    assert not isinstance(info.value, JailPolicyError)
    assert env.song.exists()


def test_missing_read_root_grants_nothing(env: Env, tmp_path: Path) -> None:
    jail = PathJail([tmp_path / "Movies"], env.out)
    with pytest.raises(JailPolicyError):
        jail.check_read(env.song)
    # Lexically inside a missing root is allowed; reading it just finds nothing.
    assert jail.check_read(tmp_path / "Movies" / "clip.mov") == (tmp_path / "Movies" / "clip.mov")


# --- vault_overlaps: shared by LocalRunner and doctor ------------------------------------


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    path = tmp_path / "home" / "vault"
    path.mkdir(parents=True)
    return path


def test_vault_overlaps_equal(vault: Path) -> None:
    assert vault_overlaps([vault], vault) == [vault]


def test_vault_overlaps_root_inside_vault(vault: Path) -> None:
    inside = vault / "KB"
    assert vault_overlaps([inside], vault) == [inside]


def test_vault_overlaps_root_contains_vault(vault: Path) -> None:
    home = vault.parent
    assert vault_overlaps([home], vault) == [home]


def test_vault_overlaps_sibling_with_shared_prefix_is_apart(vault: Path) -> None:
    sibling = vault.parent / "vault2"
    sibling.mkdir()
    assert vault_overlaps([sibling], vault) == []


def test_vault_overlaps_symlink_to_vault(vault: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(vault)
    assert vault_overlaps([link], vault) == [link]


def test_vault_overlaps_keeps_only_overlapping_roots_in_order(vault: Path, tmp_path: Path) -> None:
    music = tmp_path / "Music"
    inside = vault / "x"
    assert vault_overlaps([music, vault, inside], vault) == [vault, inside]
    assert vault_overlaps([music], vault) == []


# --- readable_path: the read-root test shared with skill checks ----------------------------------


def test_readable_path_inside_a_root(env: Env) -> None:
    assert readable_path(env.song, [env.music]) == env.song.resolve()


@pytest.mark.parametrize("path", ["", "song.wav", "~/song.wav"])
def test_readable_path_none_for_relative_paths(env: Env, path: str) -> None:
    assert readable_path(path, [env.music]) is None


def test_readable_path_none_outside_and_for_escapes(env: Env) -> None:
    (env.music / "out.txt").symlink_to(env.secret)
    assert readable_path(env.secret, [env.music]) is None
    assert readable_path(f"{env.music}/../../outside/secret.txt", [env.music]) is None
    assert readable_path(env.music / "out.txt", [env.music]) is None
