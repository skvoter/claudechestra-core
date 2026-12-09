from pathlib import Path

import pytest

from claudechestra.interfaces import KnowledgeBase, KnowledgeReader
from claudechestra.models import NoteRef
from claudechestra.vault.kb import KBPathError, MarkdownKnowledgeBase


def _put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    kb = tmp_path / "KB"
    _put(kb / "audio" / "mastering.md", "# Mastering basics\n\nUse a limiter at the end.\n")
    _put(kb / "audio" / "loudness.md", "# Loudness\n\nTarget -14 LUFS for mastering streams.\n")
    _put(
        kb / "personal" / "ideas.md", "---\ntags: [x]\n---\n# Ideas\n\nLearn the Limiter plugin.\n"
    )
    _put(kb / "personal" / "untitled.md", "no heading here, just Reverb notes\n")
    _put(kb / ".obsidian" / "mastering.md", "# Mastering hidden\n")
    _put(kb / "audio" / "mastering.txt", "mastering as plain text\n")
    _put(tmp_path / "Agent" / "Tasks" / "x.md", "# Secret task mastering\n")
    return tmp_path


@pytest.fixture
def kb(vault: Path) -> MarkdownKnowledgeBase:
    return MarkdownKnowledgeBase(vault)


def test_implements_knowledge_base(vault: Path) -> None:
    kb: KnowledgeBase = MarkdownKnowledgeBase(vault)
    assert kb.search("nothing-matches-this") == []


def test_missing_kb_folder_searches_empty(tmp_path: Path) -> None:
    assert MarkdownKnowledgeBase(tmp_path).search("anything") == []


# --- path rule -------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "../Agent/Tasks/x.md",
        "audio/../../Agent/Tasks/x.md",
        "/etc/passwd",
        "~/notes.md",
        "",
        ".",
        "audio/..",
    ],
)
def test_read_refuses_paths_outside_kb(kb: MarkdownKnowledgeBase, path: str) -> None:
    with pytest.raises(KBPathError):
        kb.read(path)


@pytest.mark.parametrize("path", ["../Agent/Tasks/new.md", "/tmp/x.md", "", "audio/../../x.md"])
def test_write_refuses_paths_outside_kb(kb: MarkdownKnowledgeBase, vault: Path, path: str) -> None:
    with pytest.raises(KBPathError):
        kb.write(path, "x")
    assert kb.touched_paths() == []
    assert not (vault / "Agent" / "Tasks" / "new.md").exists()


def test_symlinked_file_escaping_kb_is_refused(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    (vault / "KB" / "escape.md").symlink_to(vault / "Agent" / "Tasks" / "x.md")
    with pytest.raises(KBPathError):
        kb.read("escape.md")
    with pytest.raises(KBPathError):
        kb.write("escape.md", "overwritten")
    assert (vault / "Agent" / "Tasks" / "x.md").read_text() == "# Secret task mastering\n"


def test_symlinked_folder_escaping_kb_is_refused(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    (vault / "KB" / "linkdir").symlink_to(vault / "Agent", target_is_directory=True)
    with pytest.raises(KBPathError):
        kb.read("linkdir/Tasks/x.md")
    with pytest.raises(KBPathError):
        kb.write("linkdir/Tasks/new.md", "x")
    assert not (vault / "Agent" / "Tasks" / "new.md").exists()


def test_symlink_loop_is_refused(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    a = vault / "KB" / "a.md"
    b = vault / "KB" / "b.md"
    a.symlink_to(b)
    b.symlink_to(a)
    with pytest.raises(KBPathError):
        kb.read("a.md")


def test_symlink_inside_kb_is_allowed(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    (vault / "KB" / "alias.md").symlink_to(vault / "KB" / "audio" / "loudness.md")
    assert kb.read("alias.md").startswith("# Loudness")
    kb.write("alias.md", "# Loudness v2\n")
    assert (vault / "KB" / "audio" / "loudness.md").read_text() == "# Loudness v2\n"
    assert kb.touched_paths() == ["KB/audio/loudness.md"]


def test_write_refuses_non_markdown(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    with pytest.raises(KBPathError):
        kb.write("audio/picture.png", "x")
    assert not (vault / "KB" / "audio" / "picture.png").exists()


# --- read ------------------------------------------------------------------


def test_read_returns_text_unchanged(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    _put(vault / "KB" / "crlf.md", "# Café\r\n\r\nbody\r\n")
    assert kb.read("crlf.md") == "# Café\r\n\r\nbody\r\n"
    assert kb.read("audio/mastering.md").startswith("# Mastering basics")


def test_read_missing_note_raises(kb: MarkdownKnowledgeBase) -> None:
    with pytest.raises(FileNotFoundError):
        kb.read("audio/nope.md")


# --- write -----------------------------------------------------------------


def test_write_creates_parent_folders(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    kb.write("os/backup/rsync.md", "# Rsync\r\n")
    target = vault / "KB" / "os" / "backup" / "rsync.md"
    assert target.read_bytes() == b"# Rsync\r\n"
    assert kb.read("os/backup/rsync.md") == "# Rsync\r\n"


def test_write_creates_kb_folder_if_missing(tmp_path: Path) -> None:
    kb = MarkdownKnowledgeBase(tmp_path)
    kb.write("audio/x.md", "# X\n")
    assert (tmp_path / "KB" / "audio" / "x.md").read_text() == "# X\n"


def test_write_overwrites_and_leaves_no_temp_files(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    kb.write("audio/mastering.md", "# New\n")
    folder = vault / "KB" / "audio"
    assert (folder / "mastering.md").read_text() == "# New\n"
    assert sorted(p.name for p in folder.iterdir()) == [
        "loudness.md",
        "mastering.md",
        "mastering.txt",
    ]


def test_failed_write_keeps_original_and_no_temp(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    folder = vault / "KB" / "audio"
    before = (folder / "mastering.md").read_bytes()
    names_before = sorted(p.name for p in folder.iterdir())
    with pytest.raises(UnicodeEncodeError):
        kb.write("audio/mastering.md", "bad \ud800 text")
    assert (folder / "mastering.md").read_bytes() == before
    assert sorted(p.name for p in folder.iterdir()) == names_before
    assert kb.touched_paths() == []


def test_touched_paths_are_vault_relative_sorted_unique(kb: MarkdownKnowledgeBase) -> None:
    kb.write("personal/b.md", "b")
    kb.write("audio/a.md", "a")
    kb.write("personal/b.md", "b2")
    assert kb.touched_paths() == ["KB/audio/a.md", "KB/personal/b.md"]
    assert kb.touched_paths() == ["KB/audio/a.md", "KB/personal/b.md"]


# --- search ----------------------------------------------------------------


def test_search_finds_by_title_and_body_case_insensitive(kb: MarkdownKnowledgeBase) -> None:
    assert kb.search("LOUDNESS") == [NoteRef(path="audio/loudness.md", title="Loudness")]
    assert kb.search("limiter") == [
        NoteRef(path="audio/mastering.md", title="Mastering basics"),
        NoteRef(path="personal/ideas.md", title="Ideas", tags=("x",)),
    ]


def test_search_ranks_title_matches_first(kb: MarkdownKnowledgeBase) -> None:
    assert [r.path for r in kb.search("mastering")] == [
        "audio/mastering.md",
        "audio/loudness.md",
    ]


def test_search_requires_all_terms(kb: MarkdownKnowledgeBase) -> None:
    assert [r.path for r in kb.search("limiter plugin")] == ["personal/ideas.md"]
    assert [r.path for r in kb.search("mastering limiter")] == ["audio/mastering.md"]
    assert kb.search("limiter reverb") == []


def test_search_scope_limits_to_subfolder(kb: MarkdownKnowledgeBase) -> None:
    assert [r.path for r in kb.search("limiter", scope="audio")] == ["audio/mastering.md"]
    assert [r.path for r in kb.search("limiter", scope="personal")] == ["personal/ideas.md"]


def test_search_scope_missing_is_empty(kb: MarkdownKnowledgeBase) -> None:
    assert kb.search("limiter", scope="video") == []


@pytest.mark.parametrize("scope", ["..", "../Agent", "/etc", "audio/../.."])
def test_search_scope_escaping_kb_raises(kb: MarkdownKnowledgeBase, scope: str) -> None:
    with pytest.raises(KBPathError):
        kb.search("mastering", scope=scope)


def test_search_caps_results(vault: Path) -> None:
    for i in range(25):
        _put(vault / "KB" / "many" / f"n{i:02}.md", f"# Note {i}\n\nshared-term\n")
    assert len(MarkdownKnowledgeBase(vault).search("shared-term")) == 20
    assert len(MarkdownKnowledgeBase(vault, max_results=5).search("shared-term")) == 5


def test_search_skips_hidden_non_markdown_and_outside(
    kb: MarkdownKnowledgeBase, vault: Path
) -> None:
    (vault / "KB" / "escape.md").symlink_to(vault / "Agent" / "Tasks" / "x.md")
    (vault / "KB" / "linkdir").symlink_to(vault / "Agent", target_is_directory=True)
    paths = [r.path for r in kb.search("mastering")]
    assert ".obsidian/mastering.md" not in paths
    assert "audio/mastering.txt" not in paths
    assert "escape.md" not in paths
    assert not any("secret" in r.title.lower() for r in kb.search("secret"))


def test_search_skips_symlink_loops(kb: MarkdownKnowledgeBase, vault: Path) -> None:
    a = vault / "KB" / "a.md"
    b = vault / "KB" / "b.md"
    a.symlink_to(b)
    b.symlink_to(a)
    assert [r.path for r in kb.search("limiter")] == ["audio/mastering.md", "personal/ideas.md"]


@pytest.mark.parametrize("query", ["", "   "])
def test_search_empty_query_returns_nothing(kb: MarkdownKnowledgeBase, query: str) -> None:
    assert kb.search(query) == []


def test_search_title_falls_back_to_stem_and_round_trips(kb: MarkdownKnowledgeBase) -> None:
    [ref] = kb.search("reverb")
    assert ref == NoteRef(path="personal/untitled.md", title="untitled")
    assert "Reverb" in kb.read(ref.path)


def test_search_title_skips_frontmatter(kb: MarkdownKnowledgeBase) -> None:
    [ref] = kb.search("ideas")
    assert ref.title == "Ideas"


# --- tag search ------------------------------------------------------------


@pytest.fixture
def tagged(vault: Path) -> MarkdownKnowledgeBase:
    kb = vault / "KB"
    _put(kb / "notes" / "book.md", "---\ntags: [reading, project/x]\n---\n# Book\n\nDune.\n")
    _put(kb / "notes" / "inline.md", "# Inline\n\nAbout #Reading and Dune.\n")
    _put(kb / "notes" / "proj.md", "# Proj\n\n#project/y todo\n")
    return MarkdownKnowledgeBase(vault)


def test_search_by_tag_with_empty_query(tagged: MarkdownKnowledgeBase) -> None:
    assert tagged.search("", tags=["reading"]) == [
        NoteRef(path="notes/book.md", title="Book", tags=("reading", "project/x")),
        NoteRef(path="notes/inline.md", title="Inline", tags=("reading",)),
    ]


def test_search_tags_are_normalized(tagged: MarkdownKnowledgeBase) -> None:
    assert [r.path for r in tagged.search("", tags=["#READING"])] == [
        "notes/book.md",
        "notes/inline.md",
    ]


def test_search_requires_all_tags(tagged: MarkdownKnowledgeBase) -> None:
    assert [r.path for r in tagged.search("", tags=["reading", "project/x"])] == ["notes/book.md"]


def test_search_parent_tag_matches_children(tagged: MarkdownKnowledgeBase) -> None:
    assert [r.path for r in tagged.search("", tags=["project"])] == [
        "notes/book.md",
        "notes/proj.md",
    ]


def test_search_tags_and_query_combine(tagged: MarkdownKnowledgeBase) -> None:
    assert [r.path for r in tagged.search("dune", tags=["reading"])] == [
        "notes/book.md",
        "notes/inline.md",
    ]
    assert [r.path for r in tagged.search("book", tags=["reading"])] == ["notes/book.md"]
    assert tagged.search("dune", tags=["project/y"]) == []


def test_search_untagged_hit_has_empty_tags(tagged: MarkdownKnowledgeBase) -> None:
    [ref] = tagged.search("loudness")
    assert ref.tags == ()


def test_search_invalid_tag_raises(tagged: MarkdownKnowledgeBase) -> None:
    with pytest.raises(ValueError, match="invalid tag"):
        tagged.search("", tags=["a.b"])


def test_knowledge_reader_is_read_only_view() -> None:
    reader: KnowledgeReader = MarkdownKnowledgeBase(Path("/nonexistent"))
    assert not hasattr(KnowledgeReader, "write")
    assert reader.search("x") == []


# --- list_notes ------------------------------------------------------------


def test_list_notes_lists_every_note_sorted_without_cap(vault: Path) -> None:
    for i in range(25):
        _put(vault / "KB" / "many" / f"n{i:02}.md", f"# Note {i}\n\n#t{i % 2}\n")
    refs = MarkdownKnowledgeBase(vault, max_results=20).list_notes("many")
    assert [r.path for r in refs] == [f"many/n{i:02}.md" for i in range(25)]
    assert refs[0] == NoteRef(path="many/n00.md", title="Note 0", tags=("t0",))


def test_list_notes_whole_kb_skips_hidden_non_markdown_and_outside(
    kb: MarkdownKnowledgeBase, vault: Path
) -> None:
    (vault / "KB" / "escape.md").symlink_to(vault / "Agent" / "Tasks" / "x.md")
    assert kb.list_notes() == [
        NoteRef(path="audio/loudness.md", title="Loudness"),
        NoteRef(path="audio/mastering.md", title="Mastering basics"),
        NoteRef(path="personal/ideas.md", title="Ideas", tags=("x",)),
        NoteRef(path="personal/untitled.md", title="untitled"),
    ]


def test_list_notes_scope_missing_is_empty(kb: MarkdownKnowledgeBase) -> None:
    assert kb.list_notes("nope") == []


def test_list_notes_missing_kb_folder_is_empty(tmp_path: Path) -> None:
    assert MarkdownKnowledgeBase(tmp_path).list_notes() == []


@pytest.mark.parametrize("scope", ["..", "../Agent", "/etc"])
def test_list_notes_scope_escaping_kb_raises(kb: MarkdownKnowledgeBase, scope: str) -> None:
    with pytest.raises(KBPathError):
        kb.list_notes(scope)


def test_knowledge_reader_lists_notes() -> None:
    reader: KnowledgeReader = MarkdownKnowledgeBase(Path("/nonexistent"))
    assert reader.list_notes() == []
