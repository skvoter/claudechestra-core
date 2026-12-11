"""Seeding a module's ``kb_seed/`` starter notes into ``KB/<module id>/``, once."""

import json
import logging
from pathlib import Path

import pytest

from claudechestra.models import EventKind
from claudechestra.modules.loader import ModuleReport
from claudechestra.modules.seed import KbSeeder, SeedLedger, plan_seed, seed_files
from claudechestra.vault.kb import MarkdownKnowledgeBase
from tests.fakes import FakeClock, FakeNotifier

TARGETS = "---\ntags: [seed]\n---\n# Targets\n\n-14 LUFS\n"
PRESETS = "# Export presets\n\nwav24\n"


# --- seed_files / plan_seed ----------------------------------------------------------------------


def test_seed_files_reads_nested_markdown_only(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        files = seed_files("tests.seed_module")
    assert files == {"Loudness targets.md": TARGETS, "presets/Export presets.md": PRESETS}
    assert "cover.png" in caplog.text


def test_seed_files_without_kb_seed_is_empty() -> None:
    assert seed_files("tests.fake_module") == {}


def test_plan_seed_skips_existing_and_recorded() -> None:
    files = {"a.md": "", "b.md": "", "sub/c.md": ""}
    planned = plan_seed("audio", files, exists={"audio/a.md"}.__contains__, seeded={"audio/b.md"})
    assert planned == {"audio/sub/c.md": "sub/c.md"}


# --- SeedLedger --------------------------------------------------------------------------------


def test_ledger_round_trips_by_module(tmp_path: Path) -> None:
    path = tmp_path / "state" / "seeded.json"
    SeedLedger(path).add(["audio/a.md", "os/x.md"])
    SeedLedger(path).add(["audio/b.md", "audio/a.md"])
    assert SeedLedger(path).seeded() == {"audio/a.md", "audio/b.md", "os/x.md"}
    assert json.loads(path.read_text()) == {
        "audio": ["audio/a.md", "audio/b.md"],
        "os": ["os/x.md"],
    }
    assert sorted(p.name for p in path.parent.iterdir()) == ["seeded.json"]


def test_missing_ledger_is_empty(tmp_path: Path) -> None:
    assert SeedLedger(tmp_path / "seeded.json").seeded() == set()


@pytest.mark.parametrize("text", ["{not json", '["a"]', '{"audio": "a.md"}'])
def test_corrupt_ledger_reads_as_empty(
    tmp_path: Path, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "seeded.json"
    path.write_text(text)
    assert SeedLedger(path).seeded() == set()
    assert "seeded.json" in caplog.text


# --- KbSeeder ----------------------------------------------------------------------------------


class Env:
    def __init__(self, tmp_path: Path, *packages: str | None) -> None:
        self.vault = tmp_path / "vault"
        (self.vault / "KB").mkdir(parents=True)
        self.ledger = SeedLedger(tmp_path / "state" / "seeded.json")
        self.notifier = FakeNotifier()
        self.modules = [
            ModuleReport(
                id=f"m{i}" if p != "tests.seed_module" else "seed",
                version="0.1.0",
                state="enabled",
                package=p,
            )
            for i, p in enumerate(packages)
        ]

    def seeder(self) -> KbSeeder:
        return KbSeeder(
            self.modules,
            MarkdownKnowledgeBase(self.vault),
            self.ledger,
            self.notifier,
            FakeClock(),
        )

    def note(self, path: str) -> Path:
        return self.vault / "KB" / path


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path, "tests.seed_module")


def test_seed_writes_missing_notes_and_reports_them(env: Env) -> None:
    seeder = env.seeder()
    assert seeder.seed() == ["seeded KB/seed/ (2 notes)"]
    assert env.note("seed/Loudness targets.md").read_text() == TARGETS
    assert env.note("seed/presets/Export presets.md").read_text() == PRESETS
    assert not env.note("seed/cover.png").exists()
    assert seeder.touched_paths() == [
        "KB/seed/Loudness targets.md",
        "KB/seed/presets/Export presets.md",
    ]
    [event] = env.notifier.events
    assert event.kind is EventKind.MODULE_SEEDED
    assert event.message == (
        "module seed 0.1.0 seeded KB/seed/Loudness targets.md, KB/seed/presets/Export presets.md"
    )


def test_ledger_is_written_only_on_reset_after_commit(env: Env) -> None:
    seeder = env.seeder()
    seeder.seed()
    assert env.ledger.seeded() == set()
    seeder.reset_touched()
    assert seeder.touched_paths() == []
    assert env.ledger.seeded() == {"seed/Loudness targets.md", "seed/presets/Export presets.md"}


def test_failed_commit_means_seeding_again_next_start(env: Env) -> None:
    env.seeder().seed()  # never committed: no reset_touched
    env.note("seed/Loudness targets.md").unlink()
    again = env.seeder()
    assert again.seed() == ["seeded KB/seed/ (1 note)"]
    assert again.touched_paths() == ["KB/seed/Loudness targets.md"]


def test_second_start_writes_nothing(env: Env) -> None:
    first = env.seeder()
    first.seed()
    first.reset_touched()
    second = env.seeder()
    assert second.seed() == []
    assert second.touched_paths() == []
    assert len(env.notifier.events) == 1


def test_owner_edited_note_is_never_overwritten(env: Env) -> None:
    env.note("seed").mkdir()
    env.note("seed/Loudness targets.md").write_text("my own targets\n")
    seeder = env.seeder()
    assert seeder.seed() == ["seeded KB/seed/ (1 note)"]
    assert env.note("seed/Loudness targets.md").read_text() == "my own targets\n"


def test_deleted_seeded_note_is_not_recreated(env: Env) -> None:
    first = env.seeder()
    first.seed()
    first.reset_touched()
    env.note("seed/presets/Export presets.md").unlink()
    assert env.seeder().seed() == []
    assert not env.note("seed/presets/Export presets.md").exists()


def test_broken_module_is_skipped_others_still_seed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    env = Env(tmp_path, "cc_no_such_package", None, "tests.seed_module")
    seeder = env.seeder()
    assert seeder.seed() == ["seeded KB/seed/ (2 notes)"]
    assert "cc_no_such_package" in caplog.text


def test_module_without_seed_files_reports_nothing(tmp_path: Path) -> None:
    env = Env(tmp_path, "tests.fake_module")
    seeder = env.seeder()
    assert seeder.seed() == []
    assert env.notifier.events == []


def test_failed_ledger_write_leaves_no_temp_file(tmp_path: Path) -> None:
    path = tmp_path / "seeded.json"
    path.mkdir()  # os.replace onto a folder fails
    with pytest.raises(IsADirectoryError):
        SeedLedger(path).add(["audio/a.md"])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["seeded.json"]
