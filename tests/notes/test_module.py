"""The built-in ``notes`` module is installed with the core and loads like any module."""

from importlib.metadata import EntryPoint
from pathlib import Path

import claudechestra
from claudechestra.config import CoreConfig
from claudechestra.modules.loader import ModuleReport, discover, load_modules


def notes_entry_point() -> EntryPoint:
    eps = [ep for ep in discover() if ep.name == "notes"]
    assert len(eps) == 1, "the core's own 'notes' entry point is not installed"
    return eps[0]


def load(tmp_path: Path, *enabled: str) -> ModuleReport:
    config = CoreConfig(vault=tmp_path, enabled_modules=list(enabled))
    report = load_modules([notes_entry_point()], claudechestra.__version__, config, env={})
    assert len(report.modules) == 1
    return report.modules[0]


def test_builtin_module_loads_enabled(tmp_path: Path) -> None:
    # The running core version: a minor bump that forgets the manifest's range fails here.
    module = load(tmp_path, "notes")

    assert module.state == "enabled"
    assert module.problems == ()
    assert [s.name for s in module.skills] == [
        "notes.write_note",
        "notes.find_notes",
        "notes.edit_note",
        "notes.list_tags",
        "notes.find_untagged",
        "notes.rename_tag",
    ]
    assert module.version == "0.5.0"


def test_builtin_module_is_opt_in(tmp_path: Path) -> None:
    module = load(tmp_path)

    assert module.state == "disabled"
    assert module.problems == ("not listed in enabled_modules",)
