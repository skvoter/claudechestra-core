"""``rename_tag``: rename one frontmatter tag in place, never touching the body."""

import pytest

from claudechestra.notes.frontmatter import rename_tag

BODY = "# Note\n\nSee #ideas inline and #ideas/old too.\n"


def test_renames_in_place_keeping_order_other_keys_and_comments() -> None:
    text = (
        "---\n"
        "title: Note  # keep me\n"
        "tags:\n"
        "  - todo\n"
        "  - ideas\n"
        "  - home\n"
        "aliases: [n]\n"
        "---\n" + BODY
    )
    assert rename_tag(text, "ideas", "idea") == (
        "---\n"
        "title: Note  # keep me\n"
        "tags:\n"
        "  - todo\n"
        "  - idea\n"
        "  - home\n"
        "aliases: [n]\n"
        "---\n" + BODY
    )


def test_merges_into_an_existing_tag() -> None:
    text = "---\ntags:\n  - ideas\n  - todo\n  - idea\n---\n" + BODY
    assert rename_tag(text, "ideas", "idea") == "---\ntags:\n  - todo\n  - idea\n---\n" + BODY


def test_matches_old_tag_normalized_and_keeps_its_quoting() -> None:
    text = "---\ntags: [Ideas, '#todo']\n---\n" + BODY
    assert rename_tag(text, "todo", "later") == "---\ntags: [Ideas, 'later']\n---\n" + BODY


def test_scalar_tags_value() -> None:
    text = "---\ntags: ideas home\n---\n" + BODY
    assert rename_tag(text, "ideas", "idea") == "---\ntags:\n  - idea\n  - home\n---\n" + BODY


def test_body_is_unchanged_byte_for_byte() -> None:
    body = "# Note\r\n\r\n#ideas stays\u00a0here\r\n"
    out = rename_tag("---\ntags: [ideas]\n---\n" + body, "ideas", "idea")
    assert out == "---\ntags: [idea]\n---\n" + body


@pytest.mark.parametrize(
    "text",
    [
        BODY,
        "---\ntags: [todo]\n---\n" + BODY,
        "---\ntitle: x\n---\n" + BODY,
        "---\ntags: [ideas/old]\n---\n" + BODY,
    ],
)
def test_note_without_the_frontmatter_tag_raises(text: str) -> None:
    with pytest.raises(ValueError, match="no frontmatter tag 'ideas'"):
        rename_tag(text, "ideas", "idea")


def test_nested_sibling_is_untouched() -> None:
    text = "---\ntags: [project/claudechestra, project/other]\n---\n"
    assert rename_tag(text, "project/claudechestra", "cc") == (
        "---\ntags: [cc, project/other]\n---\n"
    )


def test_parent_and_child_are_independent() -> None:
    text = "---\ntags: [project, project/x]\n---\n"
    assert rename_tag(text, "project", "p") == "---\ntags: [p, project/x]\n---\n"
    assert rename_tag(text, "project/x", "y") == "---\ntags: [project, y]\n---\n"


def test_unreadable_frontmatter_raises() -> None:
    with pytest.raises(ValueError, match="cannot read"):
        rename_tag("---\ntags: [ideas\n", "ideas", "idea")
