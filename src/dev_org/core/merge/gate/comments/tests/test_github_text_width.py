"""Every comment dev-org builds keeps its lines within 80 characters.

BOARD-R7 holds text dev-org writes on GitHub to 80 characters a line,
because a comment arrives as a notice on the operator's phone (BOARD-R23).
This file renders each comment kind of ``dev_org.core.merge.gate.comments`` from a
fixed example with long, realistic facts, and fails naming the kind and
the line that is too wide. A URL line, a code line (indented by four
spaces or inside a fence) and the hidden last line that names the kind
are left out: none of them can be wrapped without breaking it. Each
rendered comment must also open on a first paragraph that holds the
message (BOARD-R24), so the test refuses one that is empty.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org.core.merge.gate import comments
from dev_org.core.merge.gate.comments import inbox
from dev_org.model.results.verdicts import CriterionVerdict, VerdictKind

if TYPE_CHECKING:
    from collections.abc import Callable

ISSUE = 12345
WHEN = datetime(2026, 12, 27, 9, 20, tzinfo=UTC)

#: A slice body whose sections the not-a-slice guidance quotes back.
SLICE_BODY = """Part of epic #12000, which is about the long names of things

## Why

Something is wrong.

## Expected files

the change touches the comment writer and its tests, nothing more than that
- src/dev_org/core/merge/gate/comments/a_rather_long_module_name_for_the_example.py
- not a path at all but a sentence that keeps going past the end of the line

## Depends on

- #12001 which is the issue that has to land first, in a long sentence here
"""


def _question() -> str:
    question = (
        "Should the comment writer wrap the evidence line under each criterion, "
        "or leave it whole: the test name is long and a phone cuts it?"
    )
    return comments.render_question_comment(ISSUE, question=question, attempt=3, when=WHEN)


def _attempts_failed() -> str:
    facts = comments.AttemptsFailedFacts(
        attempts_failed=3,
        attempts_max=3,
        last_failure="the last attempt ran out of its budget while the full suite was still running",
        attempt_notes=("Attempt one stopped on a red lint check in a file it did not touch",),
        branch="devorg/12345-a-comment-dev-org-writes-on-github-keeps-lines",
    )
    return comments.render_attempts_failed_comment(ISSUE, facts)


def _operator_stopped() -> str:
    note = "You said the work went the wrong way, and the branch is kept for reading later."
    return comments.render_operator_stopped_comment(ISSUE, when=WHEN, note=note)


def _split() -> str:
    return comments.render_split_comment(
        summary="The slice did not finish in its budget, so dev-org proposes two smaller slices",
        details=("The first slice writes the test, and the second rewraps every template it finds.",),
        answer_command=f"dev-org split {ISSUE} --yes",
    )


def _answered() -> str:
    return comments.render_answer_comment(ISSUE, when=WHEN)


def _done() -> str:
    verdicts = [
        CriterionVerdict(
            n=1,
            text="A test renders each comment kind from a fixed example and fails on a wide line.",
            kind=VerdictKind.CHECKED,
            evidence="Checked by tests/test_github_text_width.py::test_no_comment_line_is_wider_than_80",
        ),
        CriterionVerdict(
            n=2,
            text="Every comment kind on main passes.",
            kind=VerdictKind.NOT_MET,
            evidence="Not met: the engine claimed it, and no test names it.",
        ),
    ]
    summary = ("Local checks passed in 7m 42s, and the checks on the pull request passed in 12m 03s.",)
    return comments.render_done_comment(pr=12399, merged_at=WHEN, verdicts=verdicts, summary_lines=summary)


#: The parser's own words for a fault, where an example gives some.
_FAULT_WORDS = {"bad_depends": "#12001 is a pull request in this repository, not an issue"}


def _not_a_slice(code: str) -> Callable[[], str]:
    def render() -> str:
        faults = [(code, _FAULT_WORDS.get(code, ""))]
        return comments.render_not_a_slice_comment(ISSUE, faults, body=SLICE_BODY)

    return render


def _inbox(decision: str) -> Callable[[], str]:
    return lambda: inbox.render_answer(decision)


_NOT_A_SLICE_FIRST = sorted(set(comments.FAULT_ORDER) - comments.NOTE_CODES)

#: Each comment kind dev-org builds, by a name the failure message shows.
RENDERERS: dict[str, Callable[[], str]] = {
    "question": _question,
    "stopped (attempts failed)": _attempts_failed,
    "stopped (operator)": _operator_stopped,
    "split": _split,
    "answered": _answered,
    "done": _done,
    **{f"not-a-slice ({code})": _not_a_slice(code) for code in _NOT_A_SLICE_FIRST},
    **{f"inbox ({decision})": _inbox(decision) for decision in sorted(inbox.OPENINGS)},
}


def _is_exempt(line: str, *, in_fence: bool) -> bool:
    """Whether a line is a URL, a code line, or the hidden kind line."""
    if in_fence or line.startswith(("    ", "\t")):
        return True
    if line.strip().startswith("<!-- devorg:"):
        return True
    return any(word.startswith(("http://", "https://")) for word in line.split())


def wide_lines(body: str) -> list[str]:
    """The lines of a body over the limit that are neither URL nor code."""
    wide: list[str] = []
    in_fence = False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if len(line) > comments.MAX_LINE_LENGTH and not _is_exempt(line, in_fence=in_fence):
            wide.append(line)
    return wide


def first_paragraph(body: str) -> str:
    """The text up to the first blank line, which a phone's notice shows."""
    return body.strip("\n").split("\n\n", 1)[0].strip()


def test_the_check_names_a_wide_prose_line_and_spares_url_and_code() -> None:
    prose = "word " * 20
    url = "see https://github.com/roykollensvendsen/dev-org/blob/main/spec/vocabulary.md#attempt"
    code = "    " + "x" * 90
    assert wide_lines(f"{prose}\n{url}\n{code}\n") == [prose]


@pytest.mark.parametrize("kind", sorted(RENDERERS))
def test_no_comment_line_is_wider_than_80(kind: str) -> None:
    body = RENDERERS[kind]()
    wide = wide_lines(body)
    assert not wide, f"the {kind} comment has lines over 80 characters: {wide}"


@pytest.mark.parametrize("kind", sorted(RENDERERS))
def test_every_comment_opens_on_a_first_paragraph_with_its_message(kind: str) -> None:
    paragraph = first_paragraph(RENDERERS[kind]())
    assert _without_opening(paragraph), f"the {kind} comment opens on an empty first paragraph: {paragraph!r}"


def _without_opening(paragraph: str) -> str:
    """The first paragraph's words after the bold opening of its kind."""
    for opening in comments.OPENINGS.values():
        paragraph = paragraph.removeprefix(opening)
    return paragraph.strip()


def test_an_empty_first_paragraph_is_refused() -> None:
    assert not _without_opening(first_paragraph("**Done.**\n\nThe rest of it.\n"))
    assert not first_paragraph("\n\n")
