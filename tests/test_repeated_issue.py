"""Which newer issues repeat an older one under the same epic (issue #4083)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.log.log import LOG_DIR_ENV
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.plan.groom.repeated_issue import Repeat, close_repeats, repeats, same_title
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.journal.sinks.records import log_record_for
from dev_org.service.loop.loop_events import loop_event_sink
from dev_org.service.loop.service import read_trace_records

#: The four "Needs you" issues of 25 December 2026, with their own epic lines.
NEEDS_YOU = [
    BoardIssue(
        "3642",
        "Needs you lists an idle spell only the owner can lift",
        body="Part of epic #3611, step 4 of its plan.",
    ),
    BoardIssue("3727", "Needs you shows an idle spell waiting on the owner", body="Epic #3611 step 4"),
    BoardIssue("3956", "Needs you shows an idle spell that waits on the owner", body="Epic #3611, part 4"),
    BoardIssue("4001", "Needs you shows an idle spell only the owner can lift", body="Step 4 of epic #3611"),
]
#: Two different reliefs of the flow watch under one epic.
RELIEFS = (
    "The flow watch names the item blocking most issues",
    "The flow watch marks a blocking prerequisite ready",
)


def test_the_oldest_needs_you_issue_is_kept_and_the_newer_ones_closed() -> None:
    assert repeats(NEEDS_YOU) == [Repeat("3727", "3642"), Repeat("3956", "3642"), Repeat("4001", "3642")]


def test_an_issue_held_by_work_or_a_person_is_never_closed() -> None:
    held = [
        NEEDS_YOU[0],
        replace(NEEDS_YOU[1], has_open_pr=True),
        replace(NEEDS_YOU[2], labels=frozenset({"needs:human"})),
        NEEDS_YOU[3],
    ]
    assert repeats(held, running={"4001"}) == []


def test_the_same_title_under_another_epic_is_no_repeat() -> None:
    other = replace(NEEDS_YOU[3], body="Part of epic #3322.")
    assert repeats([NEEDS_YOU[0], other]) == []


def test_three_issues_with_one_repeated_title_form_one_chain() -> None:
    # The middle title repeats both others, which do not repeat each other; it is newest, so two groups merge.
    oldest = BoardIssue("101", "Groom closes repeated issue quickly", body="Part of epic #9.")
    other_end = BoardIssue("102", "Groom closes repeated ticket daily", body="Part of epic #9.")
    middle = BoardIssue("103", "Groom closes repeated issue daily", body="Part of epic #9.")
    assert not same_title(oldest.title, other_end.title)
    assert repeats([middle, other_end, oldest]) == [Repeat("102", "101"), Repeat("103", "101")]


def test_two_different_reliefs_of_the_flow_watch_are_no_repeat() -> None:
    assert not same_title(*RELIEFS)


def test_the_loop_trace_keeps_a_closed_repeat_with_both_numbers(tmp_path, monkeypatch) -> None:
    """The loop's own trace sink writes ``groom.repeat_closed``, though the log catalogue lacks it."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)  # the loop sink reads the settings folder

    class Board:
        def close_as_not_planned(self, external_id: str, comment: str) -> None:
            pass

    close_repeats([NEEDS_YOU[0], NEEDS_YOU[3]], Board(), loop_event_sink())
    records = read_trace_records(tmp_path / "follow.jsonl")
    assert [(r["event_type"], r["payload"]) for r in records] == [
        ("groom.repeat_closed", {"external_id": "4001", "kept": "3642"})
    ]


def test_the_log_store_leaves_out_a_closed_repeat_without_failing() -> None:
    """The ``dev-org log`` store has no catalogue entry for it yet, so it drops the record quietly."""
    record = {
        "event_type": "groom.repeat_closed",
        "task_id": "t-GH-4001",
        "title": "",
        "source": "dev-org-loop",
        "occurred_at": "2026-12-25T05:41:14+00:00",
        "payload": {"external_id": "4001", "kept": "3642"},
    }
    assert log_record_for(record) is None


@pytest.fixture(scope="module")
def measured() -> dict[str, Any]:
    """The package measured as ``dev-org quality --json`` measures it."""
    return quality.measure(Path(__file__).parent.parent / "src" / "dev_org", adapter=PythonAdapter())


def _grouping_row(measured: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = [
        m for m in measured["modules"] if m["module"] == "core.plan.groom.repeated_issue"
    ]
    (row,) = rows
    return row


def test_the_quality_report_counts_no_function_over_ten(measured: dict[str, Any]) -> None:
    """Issue #4112: the grouping was the last function over ten, so the module and the system are 0.

    The count covers the whole package, so a red run names each culprit's module (issue #6025):
    the change to blame is the one that touched that module, not this test's file.
    """
    culprits = _functions_over_ten(measured)
    assert culprits == []
    assert measured["system"]["over_10"] == 0, culprits
    assert _grouping_row(measured)["over_10"] == 0


def _functions_over_ten(measured: dict[str, Any]) -> list[str]:
    """Each function over ten as ``module: function (complexity)``, so a red main names where it is."""
    over: list[str] = []
    for row in measured["modules"]:
        entries = row["complex"].get("over_10", [])
        over.extend(f"{row['module']}: {entry['function']} ({entry['complexity']})" for entry in entries)
    return over


def test_no_grouping_function_is_over_complexity_ten_or_eighty_lines(measured: dict[str, Any]) -> None:
    row = _grouping_row(measured)
    assert row["functions"] > 0
    assert row["complex"]["over_10"] == []
    assert row["functions_over_80"] == 0
