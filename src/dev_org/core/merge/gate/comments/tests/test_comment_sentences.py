"""The sentence helpers behind issue comments, tested on their own (issue #3056).

They format times and durations, wrap text and quote it, and must stay
free of the rest of the comments package so the two never import each
other.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.core.merge.gate import comments
from dev_org.core.merge.gate.comments import sentences

PACKAGE = "dev_org.core.merge.gate.comments"
OFFERED = (
    "MAX_LINE_LENGTH",
    "format_absolute_time",
    "format_duration",
    "item_lines",
    "wrap_paragraph",
    "wrap_words",
)
INIT_LINE_LIMIT = 620


def _imported_names(source: str) -> list[str]:
    """Every module or name a file in the package imports, as a full dotted name."""
    names: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _import_base(node)
            names.extend(f"{base}.{alias.name}" for alias in node.names)
    return names


def _import_base(node: ast.ImportFrom) -> str:
    """The full module a ``from`` import reads, its leading dots resolved."""
    module = node.module or ""
    if not node.level:
        return module
    parents = PACKAGE.split(".")
    kept = parents[: len(parents) - node.level + 1]
    return ".".join([*kept, module]) if module else ".".join(kept)


def _package_imports(source: str) -> list[str]:
    """The imports of a file that reach the comments package."""
    return [name for name in _imported_names(source) if f"{name}.".startswith(f"{PACKAGE}.")]


def test_package_offers_the_helpers_from_their_own_file() -> None:
    for name in OFFERED:
        assert name in comments.__all__
        assert getattr(comments, name) is getattr(sentences, name)
    init = Path(comments.__file__).read_text(encoding="utf-8")
    assert len(init.splitlines()) < INIT_LINE_LIMIT


def test_sentences_import_nothing_from_the_comments_package() -> None:
    source = Path(sentences.__file__).read_text(encoding="utf-8")
    assert _package_imports(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "import dev_org.core.merge.gate.comments",
        "from dev_org.core.merge.gate import comments",
        "from dev_org.core.merge.gate.comments import finish",
        "from dev_org.core.merge.gate.comments.done import post_done",
        "from . import finish",
        "from .done import post_done",
        "from .. import comments",
        "def late():\n    from dev_org.core.merge.gate import comments",
    ],
)
def test_import_guard_sees_every_way_into_the_package(source: str) -> None:
    assert _package_imports(source)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "0s"), (38, "38s"), (59.4, "59s"), (59.6, "1m 00s"), (60, "1m 00s"), (462, "7m 42s")],
)
def test_duration_turns_to_minutes_at_sixty_seconds(seconds: float, expected: str) -> None:
    assert sentences.format_duration(seconds) == expected


def test_absolute_time_names_its_zone_and_falls_back_to_utc() -> None:
    when = datetime(2026, 12, 2, 9, 5, tzinfo=UTC)
    assert sentences.format_absolute_time(when) == "2 Dec at 09:05 UTC"
    assert sentences.format_absolute_time(when.replace(tzinfo=None)) == "2 Dec at 09:05 UTC"


def test_paragraph_keeps_whole_sentences_together_up_to_the_limit() -> None:
    first = f"{'a' * 39}."
    fits = f"{'b' * 38}."
    too_long = f"{'b' * 39}."
    assert sentences.wrap_paragraph(f"{first}\n {fits}") == [f"{first} {fits}"]
    assert sentences.wrap_paragraph(f"{first} {too_long}") == [first, too_long]
    assert sentences.wrap_paragraph("  ") == []


def test_words_wrap_at_the_limit_and_a_long_word_stands_alone() -> None:
    long_word = "x" * (sentences.MAX_LINE_LENGTH + 5)
    assert sentences.wrap_words(f"see {long_word} now", "", "") == ["see", long_word, "now"]
    assert sentences.item_lines("- ", f"{'a' * 40} {'b' * 40}") == [f"- {'a' * 40}", f"  {'b' * 40}"]


def test_quote_marks_stand_around_the_whole_and_clauses_on_their_own_lines() -> None:
    assert sentences.quote_lines("Which one?") == ['"Which one?"']
    assert sentences.quote_lines('"Which one?"') == ['"Which one?"']
    assert sentences.quote_lines("Pick one: red\nor blue?") == ['"Pick one:', 'red or blue?"']


def test_long_quote_wraps_inside_one_pair_of_marks() -> None:
    lines = sentences.quote_lines(" ".join(["word"] * 40))
    assert len(lines) > 1
    assert max(map(len, lines)) <= sentences.MAX_LINE_LENGTH
    assert " ".join(lines) == f'"{" ".join(["word"] * 40)}"'


def test_sentence_gets_a_full_stop_only_when_it_has_no_ending() -> None:
    assert sentences.as_sentence("It  failed") == "It failed."
    assert sentences.as_sentence("Did it fail?") == "Did it fail?"
