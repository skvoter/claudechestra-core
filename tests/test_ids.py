import re
from datetime import datetime

from claudechestra.ids import new_run_id, random_suffix

CLOCK = datetime(2026, 12, 5, 21, 10, 42)


def test_new_run_id_format() -> None:
    assert new_run_id(CLOCK, lambda: "a3f9") == "20261205-2110-a3f9"


def test_different_suffixes_give_different_ids() -> None:
    assert new_run_id(CLOCK, lambda: "a3f9") != new_run_id(CLOCK, lambda: "b001")


def test_random_suffix_is_four_hex_chars() -> None:
    assert re.fullmatch(r"[0-9a-f]{4}", random_suffix())
