"""The project's own requirements, as the refill's brief shows them to its engine (issue #4523).

The refill drafted slices from the epics and the module list alone, so nothing
told its engine what the project has promised. This module lists, with its first
sentence, each numbered requirement no open epic names, and counts the named ones
the brief quotes after it. It is a pure function over texts; the caller reads the
specification.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.model.backlog.spec_coverage import check_spec_coverage

if TYPE_CHECKING:
    from collections.abc import Iterable

#: What the brief writes after a requirement that no open epic names.
UNCOVERED_MARK = "(uncovered)"

#: The start of a requirement's own paragraph: ``**R1.** Text``, ``**DEL-R1** Text``,
#: ``**MOD-R1. Title.** Text``, or the plain ``R1. Text``.
_DEFINITION = re.compile(
    r"^(?:[-*] +)?(?:\*\*(?P<bold>(?:[A-Z]+-)?R\d+)(?:[.:]?\*\*[.:]?|[.:])|(?P<plain>R\d+)\.)\s*(?P<text>.*)$"
)
#: The status dev-org's own specification writes between the id and the text.
_STATUS = re.compile(r"^`(?:built|target)`\s*")
#: Up to the first full stop that a new sentence, or nothing, follows; "e.g. this" does not end one.
_SENTENCE = re.compile(r"^.*?[.!?](?=\s+[^\sa-z]|$)")

_SECTION = """The project's specification holds these requirements, marked
{mark} because no open epic names them. Draft slices that serve the
requirements, and name in each slice's "## Why" the id of the requirement it
serves, such as {example}.

{requirements}
{left_out} more requirements are named by an open epic and quoted below.

"""

#: The whole section when every requirement is named, so none is listed (issue #5275).
_ALL_NAMED = """All {count} requirements of the specification are named by an open
epic and quoted below; name in each slice's "## Why" the id of the requirement
it serves, such as {example}.

"""


def requirement_paragraphs(spec_text: str) -> dict[str, str]:
    """Each requirement the specification defines, by id, with its whole paragraph (issue #4584)."""
    found: dict[str, str] = {}
    for paragraph in _paragraphs(spec_text):
        match = _DEFINITION.match(paragraph)
        if match:
            found.setdefault(match["bold"] or match["plain"], _plain(match["text"]))
    return found


def requirement_sentences(spec_text: str) -> dict[str, str]:
    """Each requirement the specification defines, by id, with the first sentence of its text."""
    return {name: _first_sentence(text) for name, text in requirement_paragraphs(spec_text).items()}


def requirements_section(spec_text: str, epic_texts: Iterable[str]) -> str:
    """The brief's part about the requirements; empty when the specification defines none.

    It lists only the requirements no open epic names, and counts the rest,
    which the brief quotes whole after it (issue #5275).
    """
    sentences = requirement_sentences(spec_text)
    if not sentences:
        return ""
    uncovered = frozenset(check_spec_coverage(spec_text, epic_texts).uncovered)
    example = next(iter(sentences))
    listed = [f"- {name} {UNCOVERED_MARK}: {text}" for name, text in sentences.items() if name in uncovered]
    if not listed:
        return _ALL_NAMED.format(count=len(sentences), example=example)
    return _SECTION.format(
        mark=UNCOVERED_MARK,
        example=example,
        requirements="\n".join(listed),
        left_out=len(sentences) - len(listed),
    )


def _paragraphs(text: str) -> list[str]:
    """The text's paragraphs, each on one line; a requirement's first line also starts one."""
    paragraphs: list[list[str]] = [[]]
    for line in text.splitlines():
        if not line.strip() or _DEFINITION.match(line):
            paragraphs.append([])
        paragraphs[-1].append(line.strip())
    return [" ".join(lines).strip() for lines in paragraphs]


def _plain(text: str) -> str:
    """A requirement's text without its bold marks and status."""
    return _STATUS.sub("", text.replace("**", "").strip())


def _first_sentence(plain: str) -> str:
    """The first sentence of a plain text, or the whole text when none ends."""
    match = _SENTENCE.match(plain)
    return match.group(0) if match else plain


__all__ = ["UNCOVERED_MARK", "requirement_paragraphs", "requirement_sentences", "requirements_section"]
