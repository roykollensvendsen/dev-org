"""A step that takes several looks writes its start and its end, and nothing between (LOG-R16, issue #6655).

LOG-R16 says a step that takes time gets no line for its progress. This file
runs one whole delivery of the story's #11 through ``dev-org start --once``
on the seams of GEN-R44: a board kept as files, pull requests in a folder, a
scripted engine and a clock the test sets, in the test's own temporary
folders. The checks of the delivery stay unfinished for several looks, so a
line for their progress would have several chances to be written.

The checks that span looks are the pull request's: a delivery's local checks
write no record of their own yet (DEL-R1), so the opened pull request is where
the checks start and ``pr.checks`` is where they end.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.tests.test_seams import cet, issue_records, look, seam, write_pr_checks
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE

if TYPE_CHECKING:
    import types

    from dev_org.core.observe.log.log import LogRecord

__all__ = ["seam"]

#: The number of checks the pull request runs.
TOTAL = 6

#: The looks while the checks are still running, and how many are done at each.
WAITING_LOOKS = ((cet(9, 13, 0), 1), (cet(9, 15, 0), 3), (cet(9, 17, 0), 5))

#: Words in an event's name that say it only reports how far a step has come.
PROGRESS_NAME = re.compile(r"progress|percent|tick|heartbeat|still")

#: Payload fields whose only purpose would be to count progress.
PROGRESS_FIELDS = frozenset({"progress", "percent", "percentage", "looks", "look_count", "done_so_far"})

#: A percentage in a line's text, such as ``50%``.
PERCENT = re.compile(r"\d+\s*%")


def write_running_checks(seam: types.SimpleNamespace, number: int, done: int) -> None:
    """The pull request's checks with ``done`` finished green and the rest still running."""
    path = seam.github_dir / "pulls" / f"{number}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["statusCheckRollup"] = [
        {"name": f"check-{i}", "conclusion": "SUCCESS", "status": "COMPLETED"}
        if i < done
        else {"name": f"check-{i}", "conclusion": None, "status": "IN_PROGRESS"}
        for i in range(TOTAL)
    ]
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def deliver_with_slow_checks(seam: types.SimpleNamespace) -> list[str]:
    """One delivery of #11 whose checks take several looks; its records' events in written order."""
    assert look(seam, cet(9, 0, 5)) == 0  # picks #11 and starts attempt 1
    assert look(seam, cet(9, 12, 5)) == 0  # the engine's steps, its end, the push and the pull request
    for when, done in WAITING_LOOKS:
        write_running_checks(seam, 21, done)
        assert look(seam, when) == 0  # the checks are still running
    write_pr_checks(seam, 21, TOTAL)  # every check has passed
    assert look(seam, cet(9, 20, 2)) == 0  # the merge, the closed issue and the clean-up
    return [str(record["event_type"]) for record in issue_records(seam)]


def test_checks_over_several_looks_write_one_start_and_one_end(seam: types.SimpleNamespace) -> None:
    """AC1: the checks write one start and one end, and no line between them."""
    recorded = deliver_with_slow_checks(seam)

    assert recorded.count("pr.opened") == 1
    assert recorded.count("pr.checks") == 1
    start, end = recorded.index("pr.opened"), recorded.index("pr.checks")
    assert end == start + 1, f"lines between the checks' start and end: {recorded[start + 1 : end]}"
    checks = next(record for record in seam.log.read_all() if record.event_type == "pr.checks")
    assert checks.payload["passed"] == TOTAL
    assert checks.payload["total"] == TOTAL


def _progress_signs(record: LogRecord) -> list[str]:
    """What in one record only reports progress: its name, a payload field, or a percentage."""
    signs = [f"name {record.event_type}"] if PROGRESS_NAME.search(record.event_type) else []
    signs += [f"field {name}" for name in sorted(PROGRESS_FIELDS & set(record.payload))]
    return signs + ([f"text {record.text!r}"] if PERCENT.search(record.text or "") else [])


def test_no_record_in_the_log_only_reports_progress(seam: types.SimpleNamespace) -> None:
    """AC2: no record of the delivery, nor any event the catalogue knows, is a progress report."""
    deliver_with_slow_checks(seam)

    found = [
        f"{record.event_type}: {sign}" for record in seam.log.read_all() for sign in _progress_signs(record)
    ]
    assert found == []
    progress_events = sorted(name for name in EVENT_CATALOGUE if PROGRESS_NAME.search(name))
    assert progress_events == []


def test_the_delivery_writes_to_a_temporary_log_store(
    seam: types.SimpleNamespace, tmp_path: pathlib.Path
) -> None:
    """AC3: the log the test reads is the test's own temporary store, never the operator's."""
    deliver_with_slow_checks(seam)

    assert pathlib.Path(os.environ["DEVORG_LOG_DIR"]).is_relative_to(tmp_path)
    assert pathlib.Path(os.environ["HOME"]).is_relative_to(tmp_path)
    assert (seam.state / "dev-org" / "log" / "events.jsonl").is_file()
    assert seam.log.read_all()
