"""Two plain words joined by a slash are prose, not a path (issue #1426).

On 17 Dec the delivery of issue #1416 opened no pull request: its intent
quoted the issue's title, "gets before/after pictures", and the pr-body check
took "before/after" for a path. These tests show that word pairs pass, that
real paths are still refused with the sentence that holds them, and that the
delivery then opens a draft with the faults listed instead of opening none.
"""

from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace
from typing import Any, cast

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[7] / "scripts"))

import check_pr_body

from dev_org.core.delivery.steps.delivery.pr_body import PrFacts
from dev_org.core.delivery.steps.delivery.tests.test_pr_body_refused import OUTCOMES, VERIFICATION, _Writer

BODY = """## Intent

{intent}
Until now its total left out shipping.

## What changed

The cart total is now the items plus shipping.

## How it was checked

- Local checks: passed.

## The details, for whoever maintains this

- Made by: claude, opus, session s-1426

Closes #11
"""


def _with_intent(sentence: str) -> str:
    """A body that follows the layout, its intent opening on ``sentence``."""
    return BODY.format(intent=sentence)


def _path_faults(body: str) -> list[str]:
    return [fault for fault in check_pr_body.faults(body)[0] if "a path" in fault]


@pytest.mark.parametrize("pair", ["before/after", "and/or", "text/json"])
def test_a_plain_word_pair_is_not_a_path(pair: str) -> None:
    """AC1: two plain words joined by a slash pass the intent's path check."""
    assert _path_faults(_with_intent(f"A change to the view gets {pair} pictures.")) == []


@pytest.mark.parametrize("path", ["src/dev_org", "docs/x.md", "scripts/check", "shop/cart/total", "notes.md"])
def test_a_real_path_is_still_refused(path: str) -> None:
    """AC1: a file ending, a second slash or a folder of the repository still makes a path."""
    assert _path_faults(_with_intent(f"The code in {path} tells what they will pay."))


def test_the_refusal_names_the_sentence_that_holds_the_path() -> None:
    """AC3: the fault quotes the sentence with the path, so the trace shows the cause."""
    body = _with_intent("It was before/after. The code in docs/x.md tells the total.")

    (fault,) = _path_faults(body)

    assert "'docs/x.md'" in fault
    assert "in the sentence 'The code in docs/x.md tells the total.'" in fault


class _PathWriter(_Writer):
    """The real body writer, whose check refuses the rebuilt text on a path alone."""

    def __init__(self, faults: list[str]) -> None:
        """Refuse every body with ``faults``."""
        super().__init__()
        self.refusal = faults

    def _pr_body_faults(self, body: str) -> list[str]:
        del body
        return list(self.refusal)

    def mend_as_runner(self) -> tuple[str, bool]:
        """Mend a refused engine body as the runner does, and say whether it opens as a draft."""
        body = self._mended_pr_body(
            "## Why\nNo layout.\n",
            PrFacts(
                external_id="GH-1416",
                branch="deliver/GH-1416",
                title="A PR that changes the view gets before/after pictures",
                verification=VERIFICATION,
                verified_head="abc1234",
                outcome=OUTCOMES["all-checked"],
            ),
            task=cast("Any", SimpleNamespace(id="task-1")),
            attempt=cast("Any", SimpleNamespace(id="attempt-1")),
        )
        return body, self._opens_as_draft(draft=False)


def _mend(writer: _PathWriter) -> tuple[str, bool]:
    return writer.mend_as_runner()


def test_a_rebuilt_body_failing_only_on_a_path_opens_as_a_draft() -> None:
    """AC2: a path left in the rebuilt intent opens a draft that lists the faults."""
    fault = "fault: the intent holds a path ('x/y'); keep those for the details, in the sentence 'x/y.'"
    writer = _PathWriter([fault])

    body, draft = _mend(writer)

    assert draft is True
    assert fault in body
    assert body.rstrip().endswith("Closes #1416")


def test_a_rebuilt_body_with_another_fault_also_opens_as_a_draft() -> None:
    """Any fault left in dev-org's own text opens a draft with it listed (issue #2263)."""
    writer = _PathWriter(["fault: the intent holds a path ('x/y')", "fault: no 'Made by' line"])

    body, draft = _mend(writer)

    assert draft
    assert "fault: no 'Made by' line" in body
