import re
from datetime import datetime

import pytest

from claudechestra.ids import (
    new_run_id,
    next_task_number,
    random_suffix,
    slugify,
    task_note_name,
)

CLOCK = datetime(2026, 12, 5, 21, 10, 42)


def test_new_run_id_format() -> None:
    assert new_run_id(CLOCK, lambda: "a3f9") == "20261205-2110-a3f9"


def test_different_suffixes_give_different_ids() -> None:
    assert new_run_id(CLOCK, lambda: "a3f9") != new_run_id(CLOCK, lambda: "b001")


def test_random_suffix_is_four_hex_chars() -> None:
    assert re.fullmatch(r"[0-9a-f]{4}", random_suffix())


# --- task note names ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tell me what skills you have", "tell-me-what-skills-you"),
        ("Café Tour", "cafe-tour"),
        ("Hello, world! 🎉\nsecond line", "hello-world-second-line"),
        ("!!!", ""),
        ("", ""),
        ("../../etc/passwd", "etc-passwd"),
        ('"slug: master-beat-042"', "slug-master-beat-042"),
        ("Back up   the PHOTOS", "back-up-the-photos"),
    ],
)
def test_slugify(text: str, expected: str) -> None:
    assert slugify(text) == expected


def test_slugify_cuts_at_word_boundary_within_max_len() -> None:
    assert slugify("alpha beta gamma delta", max_len=12) == "alpha-beta"


def test_slugify_honours_max_words() -> None:
    assert slugify("a b c d e f", max_words=3) == "a-b-c"


def test_slugify_cuts_a_single_long_word_hard() -> None:
    assert slugify("x" * 60, max_len=40) == "x" * 40


def test_task_note_name() -> None:
    created = datetime(2026, 12, 9, 12, 10, 59)

    assert (
        task_note_name(7, created, "skills-and-intro") == "0007-20261209-1210-skills-and-intro.md"
    )
    assert task_note_name(12345, created, "x") == "12345-20261209-1210-x.md"


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ([], 1),
        (["0003-20261201-0900-a.md", "0010-20261202-0900-b.md", "init.md", ".gitkeep"], 11),
        (["7-x.md"], 8),
        (["12345-x.md", "0002-y.md"], 12346),
    ],
)
def test_next_task_number(names: list[str], expected: int) -> None:
    assert next_task_number(names) == expected
