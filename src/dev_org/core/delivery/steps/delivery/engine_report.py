"""The engine's report as dev-org reads it (GIT-R27, issue #1431).

The engine writes ``.devorg/report.json`` in the shape
``dev-org.engine-report.v1``; this module turns the parsed JSON into an
``EngineReport``. A sentence field may be a list of strings or one string
(the session of issue #1387 wrote one string each, and its words never
reached the PR). A field of any other shape is named in ``unread`` so the
delivery can say so in the trace instead of dropping it without a word.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from dev_org.model.contracts.adapter_contracts.engine import REPORT_PATH

#: The report's shape name, the only one dev-org reads.
SCHEMA = "dev-org.engine-report.v1"

#: The shell command that takes the report out of one commit's index (issue #6245).
#: The branch rewrite before the push runs it on every delivery commit, so a
#: report the engine committed with the rest of its work never reaches main.
REPORT_UNSTAGE = f"git rm -q --cached --ignore-unmatch -- '{REPORT_PATH}'"

#: The trace event naming a report field dev-org could not read (issue #1431).
UNREAD_EVENT = "delivery.report_field_unread"

#: The trace event saying a report the engine committed was taken out of the branch (issue #6336).
REMOVED_EVENT = "delivery.report_removed"

_SENTENCE_FIELDS = ("intent", "changed", "weak_points")


@dataclass(frozen=True)
class EngineReport:
    """The engine's report, read from ``.devorg/report.json`` (GIT-R27).

    The report is the engine's own words for the PR body: ``intent`` is what
    the change is for and where it stood, ``changed`` is what is different
    now (each string becomes one line of its part), ``weak_points`` are the
    weakest parts for the reviewer to push on, and ``criteria`` names one
    test per criterion of the issue (GIT-E18). ``unread`` names each field
    that was present but of a shape dev-org cannot read. Dev-org reads the
    file and removes it, so the report is never committed.
    """

    intent: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    weak_points: tuple[str, ...] = ()
    criteria: dict[str, str] = field(default_factory=dict)
    unread: tuple[str, ...] = ()
    #: The engine's split of the rest (a BOARD-E16 object), for the note of a time-out (issue #6521).
    split: dict[str, object] | None = None


def report_lines(value: object) -> tuple[tuple[str, ...], bool]:
    """A sentence field's non-empty lines, and whether its shape was readable.

    One string is read as a list holding it; a list keeps its string items.
    A missing field is no lines and readable; anything else, or a list with
    an item that is not a string, is not readable.
    """
    if value is None:
        return (), True
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return (), False
    lines = tuple(line for item in value if isinstance(item, str) if (line := item.strip()))
    return lines, all(isinstance(item, str) for item in value)


def parse_engine_report(data: object) -> EngineReport | None:
    """The report in parsed JSON, or None when it is not the report's shape.

    A report that names no criteria has an empty criteria map, which is
    different from no report: its criteria read ``Not met`` (GIT-R13).
    """
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    unread: list[str] = []
    sentences: dict[str, tuple[str, ...]] = {}
    for name in _SENTENCE_FIELDS:
        sentences[name], readable = report_lines(data.get(name))
        if not readable:
            unread.append(name)
    criteria, readable = report_criteria(data.get("criteria"))
    if not readable:
        unread.append("criteria")
    split, readable = report_split(data.get("split"))
    if not readable:
        unread.append("split")
    return EngineReport(**sentences, criteria=criteria, unread=tuple(unread), split=split)


def report_split(value: object) -> tuple[dict[str, object] | None, bool]:
    """The engine's split answer as a map, and whether its shape was readable.

    A missing field is no answer and readable; anything but a map is no
    answer and not readable. Whether the map is a usable split is the
    split module's question (BOARD-R29), asked when the note is written.
    """
    if value is None:
        return None, True
    if not isinstance(value, dict):
        return None, False
    return {str(key): item for key, item in value.items()}, True


def report_criteria(value: object) -> tuple[dict[str, str], bool]:
    """The criteria map's string entries, and whether its shape was readable.

    A missing field is an empty map and readable; a value that is not a map,
    or a map with an entry that is not a string, is not readable.
    """
    if value is None:
        return {}, True
    if not isinstance(value, dict):
        return {}, False
    criteria = {str(key): item for key, item in value.items() if isinstance(item, str)}
    return criteria, len(criteria) == len(value)


def report_removed_record(
    commits: list[str], *, branch: str, task_id: str, attempt_id: str
) -> dict[str, object] | None:
    """The trace record naming the commits the report was taken out of, or None for none (issue #6336).

    ``commits`` are the delivery commits that held the report before the
    branch rewrite ran ``REPORT_UNSTAGE`` on them.
    """
    if not commits:
        return None
    return {
        "event_type": REMOVED_EVENT,
        "task_id": task_id,
        "attempt_id": attempt_id,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"branch": branch, "path": str(REPORT_PATH), "commits": list(commits)},
    }


def unread_record(
    report: EngineReport | None, *, task_id: str, attempt_id: str, external_id: str
) -> dict[str, object] | None:
    """The trace record naming the report's unread fields, or None when there are none."""
    if report is None or not report.unread:
        return None
    return {
        "event_type": UNREAD_EVENT,
        "task_id": task_id,
        "attempt_id": attempt_id,
        "external_id": external_id,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"fields": list(report.unread)},
    }
