"""The failing tests of each closed attempt, kept on its issue (issue #6848).

When the merge pass closes a red ``partial`` pull request, its issue gets a
note naming the failing tests. Issue #6712 was attempted ten times, each red on
the same three tests, and no attempt was told what the last one had failed.
This module writes that note, reads the notes back from the issue's comments,
and says two things: which tests the next attempt must know about, and whether
the issue waits for a diagnosis because two closed attempts in a row failed on
the same tests with nobody commenting or editing the issue since.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.results.job_log import failed_tests_in

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: The hidden line that marks a failure note, with the digest of the issue body it was written on.
_MARKER = "<!-- dev-org:released-failure body={digest} -->"
_MARKER_RE = re.compile(r"<!-- dev-org:released-failure body=(\w*) -->")
_TEST_LINE = re.compile(r"^- `([^`]+)`$", re.MULTILINE)

#: How many closed attempts in a row on the same tests make the issue wait.
SAME_FAILURES_NEEDED = 2


@dataclass(frozen=True)
class Released:
    """One closed attempt's note: its failing tests and the body digest it saw."""

    tests: tuple[str, ...]
    digest: str


def body_digest(body: str) -> str:
    """A short digest of an issue body, so a later edit can be noticed."""
    return hashlib.sha256(body.strip().encode()).hexdigest()[:16]


def released_tests(logs: Iterable[str]) -> tuple[str, ...]:
    """The failed test ids the closed pull request's job logs name, each once, in order."""
    return tuple(dict.fromkeys(failed_tests_in(logs)))


def failure_note(tests: Sequence[str], body: str) -> str:
    """The note a closed attempt's issue gets: its failing tests, or nothing when none is named."""
    if not tests:
        return ""
    lines = "\n".join(f"- `{test}`" for test in tests)
    return f"\n\nFailing tests:\n\n{lines}\n\n{_MARKER.format(digest=body_digest(body))}\n"


def read_note(comment: str) -> Released | None:
    """The failure note a comment holds, or None when it holds none."""
    marker = _MARKER_RE.search(comment)
    if marker is None:
        return None
    return Released(tuple(_TEST_LINE.findall(comment)), marker.group(1))


def _by_dev_org(author: str) -> bool:
    """Whether a comment's author is a bot account such as dev-org's own app."""
    return author.endswith("[bot]") or author.startswith("app/")


def notes_since_people(comments: Sequence[Mapping[str, object]]) -> list[Released]:
    """The failure notes after the last comment a person wrote, oldest first."""
    notes: list[Released] = []
    for comment in comments:
        note = read_note(str(comment.get("body") or ""))
        if note is not None:
            notes.append(note)
        elif not _by_dev_org(str(comment.get("author") or "")):
            notes = []
    return notes


def waits_for_diagnosis(comments: Sequence[Mapping[str, object]], body: str) -> bool:
    """Whether the last closed attempts failed on the same tests, untouched by anyone since."""
    notes = notes_since_people(comments)[-SAME_FAILURES_NEEDED:]
    if len(notes) < SAME_FAILURES_NEEDED or not notes[-1].tests:
        return False
    same = len({frozenset(note.tests) for note in notes}) == 1
    return same and notes[-1].digest == body_digest(body)


def brief_note(comments: Sequence[Mapping[str, object]]) -> str:
    """The section the next attempt's brief opens with: the tests the last closed attempt failed."""
    notes = [note for note in map(read_note, (str(c.get("body") or "") for c in comments)) if note]
    if not notes or not notes[-1].tests:
        return ""
    lines = "\n".join(f"- `{test}`" for test in notes[-1].tests)
    return f"## The last attempt failed these tests\n\nFind why before you change code:\n\n{lines}\n\n"
