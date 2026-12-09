"""Obsidian tag rules: normalizing, reading tags from a note, nested matching."""

import pytest

from claudechestra.tags import normalize_tag, normalize_tags, note_tags, tag_matches


@pytest.mark.parametrize(
    ("raw", "tag"),
    [
        ("#Reading", "reading"),
        (" deep  work ", "deep-work"),
        ("Project/Claudechestra", "project/claudechestra"),
        ("a_b-c", "a_b-c"),
        ("2026x", "2026x"),
        ("#", None),
        ("   ", None),
    ],
)
def test_normalize_tag(raw: str, tag: str | None) -> None:
    assert normalize_tag(raw) == tag


@pytest.mark.parametrize("raw", ["123", "a/", "/a", "a//b", "a,b", "a.b", "naïve!", "#x#y"])
def test_invalid_tag_named_in_error(raw: str) -> None:
    with pytest.raises(ValueError, match="invalid tag"):
        normalize_tag(raw)


def test_normalize_tags_drops_empty_and_duplicates() -> None:
    assert normalize_tags(["#Reading", " deep work ", "reading", "#"]) == ["reading", "deep-work"]


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("---\ntags:\n  - Reading\n  - project/x\n---\nbody\n", ("reading", "project/x")),
        ("---\ntags: [a, b]\n---\n", ("a", "b")),
        ("---\ntags: a, b c\n---\n", ("a", "b", "c")),
        ("---\ntags: a\n---\n", ("a",)),
        ("---\ntitle: x\n---\nno tags\n", ()),
        ("---\ntags: [a\n---\n", ()),  # malformed YAML
        ("---\ntags: [ok, '123', 'bad tag!']\n---\n", ("ok",)),
        ("plain #inline and #Nested/Tag.\n", ("inline", "nested/tag")),
        ("# Heading\n\n## Sub\n", ()),
        ("see https://x.org/page#anchor and a#b\n", ()),
        ("```\n#include <x>\n```\nafter #real\n", ("real",)),
        ("#123 is a number, #2026x is not\n", ("2026x",)),
        ("---\ntags: [a]\n---\n#a #b\n", ("a", "b")),
        ("\ufeff---\ntags: [bom]\n---\n", ("bom",)),
    ],
)
def test_note_tags(text: str, tags: tuple[str, ...]) -> None:
    assert note_tags(text) == tags


@pytest.mark.parametrize(
    ("wanted", "have", "match"),
    [
        ("a", "a", True),
        ("project", "project/x", True),
        ("project/x", "project", False),
        ("pro", "project", False),
    ],
)
def test_tag_matches(wanted: str, have: str, match: bool) -> None:
    assert tag_matches(wanted, have) is match
