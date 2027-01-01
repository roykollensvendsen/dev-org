"""Pins the text helpers behind issue comments on the old code's answers (issue #2556)."""

from __future__ import annotations

import pytest

from dev_org.core.merge.gate.comments.guidance import _looks_like_path
from dev_org.core.merge.gate.comments.sentences import _sentence_segments

SENTENCE_CASES = [
    ("One. Two! Three?", ["One.", "Two!", "Three?"]),
    ("Version 1.2.3 is out. Next.", ["Version 1.2.3 is out.", "Next."]),
    ('He said "stop." Then left.', ['He said "stop."', "Then left."]),
    ("See https://example.com/a.b now. Done", ["See https://example.com/a.b now.", "Done"]),
    ("No ending", ["No ending"]),
    ("  ", []),
    ('end."x more', ['end."x more']),
    ("a. ", ["a."]),
    ("It's 'quoted.' Yes", ["It's 'quoted.'", "Yes"]),
    ("...wait. ok", ["...wait.", "ok"]),
]

PATH_CASES = [
    ("src/a.py", True),
    ("README.md", True),
    ("https://example.com/x", False),
    ("/abs/path", False),
    ("-flag", False),
    ("#12", False),
    ("a b", False),
    ("a\\b", False),
    ("*.py", False),
    ("src/", True),
    ("src//a.py", False),
    ("./a.py", False),
    ("../a", False),
    ("1.2.3", True),
    ("word", False),
    ("`src/x.py`,", True),
    ("a/../b", False),
    ("docs/", True),
]


@pytest.mark.parametrize(("text", "expected"), SENTENCE_CASES)
def test_sentence_segments_keep_old_answers(text: str, expected: list[str]) -> None:
    assert _sentence_segments(text) == expected


@pytest.mark.parametrize(("token", "expected"), PATH_CASES)
def test_looks_like_path_keeps_old_answers(token: str, *, expected: bool) -> None:
    assert _looks_like_path(token) is expected
