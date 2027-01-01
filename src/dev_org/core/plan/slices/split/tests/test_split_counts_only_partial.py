"""Only an unfinished draft asks for a split; a failed check does not (issue #4443).

On 25 December 107 deliveries ended as drafts, but only 5 left their work
unfinished (``partial: true``). The rest finished and failed a check, which a
split cannot mend. Issue #4295 was parked for a split although both its
attempts finished, the second failing only the test main itself was red on.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.plan.groom.split_evidence import (
    flag_split_on_evidence,
    own_failures,
    split_unfinished_reasons,
)
from dev_org.core.plan.slices.split.tests.test_split_on_evidence import EvidenceBoard, _issue
from dev_org.entries.commands.work import evidence_split

if TYPE_CHECKING:
    import pathlib

#: The test main was red on while issue #4295's second attempt ran.
DURATIONS = "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py::test_the_recorded_times_cover_the_suite"


def _trace(tmp_path: pathlib.Path, *records: dict[str, object]) -> pathlib.Path:
    """A trace file holding the given records, one per line."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(record) + "\n" for record in records))
    return trace


def _ended(issue: str, **payload: object) -> dict[str, object]:
    """One ``delivery.ended`` record of an issue."""
    return {"event_type": "delivery.ended", "external_id": f"GH-{issue}", "payload": payload}


def _main(kind: str, *failing: str) -> dict[str, object]:
    """One record of main's watch: ``red`` with its failing tests, or ``green``."""
    return {"event_type": f"main.{kind}", "payload": {"failing_tests": list(failing)}}


def test_two_finished_drafts_that_failed_a_check_ask_no_split(tmp_path):
    """AC1: drafts that finished count toward the failure diagnosis, not the split."""
    failed = {
        "pr_opened": True,
        "draft": True,
        "partial": False,
        "failing_tests": ["tests/test_x.py::test_a"],
    }
    partial = {"pr_opened": True, "draft": True, "partial": True}
    endings = evidence_split.delivery_ending_evidence(
        _trace(
            tmp_path,
            _ended("7", **failed),
            _ended("7", **failed),
            _ended("8", **partial),
            _ended("8", **partial),
        )
    )
    assert [(e.failed_check, e.failing_tests) for e in endings["7"]] == [
        (True, ("tests/test_x.py::test_a",))
    ] * 2
    assert split_unfinished_reasons(endings["7"]) == ()
    assert split_unfinished_reasons(endings["8"])


def test_a_test_main_was_red_on_is_not_held_against_the_issue(tmp_path):
    """AC2: a failure main shared at the time is main's; one after main went green is the issue's."""
    draft = {"pr_opened": True, "draft": True, "partial": False, "failing_tests": [DURATIONS]}
    trace = _trace(
        tmp_path, _main("red", DURATIONS[:60]), _ended("9", **draft), _main("green"), _ended("9", **draft)
    )
    first, second = evidence_split.delivery_ending_evidence(trace)["9"]
    assert (first.finished, first.failed_check, first.failing_tests) == (True, False, ())
    assert (second.failed_check, second.failing_tests) == (True, (DURATIONS,))
    assert own_failures([DURATIONS, "tests/test_y.py::test_b"], [DURATIONS]) == ("tests/test_y.py::test_b",)


def test_issue_4295s_two_endings_are_not_parked_for_a_split(tmp_path):
    """AC3: the two real endings of issue #4295, read as the loop reads them, flag nothing."""
    first = {"step": "opened", "reason": "opened a draft pull request", "pr": "4405", "pr_opened": True}
    first |= {"draft": True, "partial": False, "failing_tests": [], "failing_tests_source": "unknown"}
    second = {**first, "pr": "4413", "failing_tests": [DURATIONS], "failing_tests_source": "junit"}
    documented = (
        "tests/test_documented_commands.py::test_a_documented_command_prints_what_the_page_says[dev-org"
    )
    trace = _trace(
        tmp_path, _ended("4295", **first), _main("red", documented, DURATIONS), _ended("4295", **second)
    )
    endings = evidence_split.delivery_ending_evidence(trace)
    board = EvidenceBoard({"4295": {"body": "## Acceptance criteria\n\n- [ ] One.\n", "labels": ["ready"]}})
    assert flag_split_on_evidence(board, [_issue("4295", labels=("ready",))], endings=endings) == []
    assert board.writes == []
