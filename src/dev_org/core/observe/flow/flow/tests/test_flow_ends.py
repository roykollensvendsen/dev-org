"""A finished attempt is read from the trace in its own file (issue #3128)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime

from dev_org.core.observe.flow.flow import ends
from dev_org.core.plan.modules import maintainers

SRC = maintainers.default_root() / "src" / "dev_org" / "core"


def _flow_imports(path: str) -> list[tuple[str, str]]:
    """Each ``(module, name)`` the file imports from ``dev_org.core.observe.flow.flow``."""
    tree = ast.parse((SRC / path).read_text(encoding="utf-8"))
    return [
        (node.module or "", alias.name)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("dev_org.core.observe.flow.flow")
        for alias in node.names
    ]


def test_issue_diagnosis_borrows_no_private_name() -> None:
    imported = _flow_imports("delivery/failures/issue_diagnosis.py")

    assert ("dev_org.core.observe.flow.flow.ends", "end_of") in imported
    assert [pair for pair in imported if pair[1].startswith("_")] == []


def test_the_ends_file_does_not_import_the_diagnosis() -> None:
    assert [
        module for module, _name in _flow_imports("observe/flow/flow/ends.py") if module.endswith("diagnosis")
    ] == []


def test_a_delivery_ended_record_reads_as_one_finished_attempt() -> None:
    record = {
        "event_type": "delivery.ended",
        "occurred_at": "2026-12-23T10:00:00+00:00",
        "attempt_id": "a-1",
        "payload": {
            "external_id": "GH-3128",
            "pr_opened": True,
            "draft": True,
            "pr": "#3200",
            "reason": "criteria unchecked",
            "unchecked_criteria": [{"why": "nothing named"}],
        },
    }

    end = ends.end_of(record)

    assert end == ends.End(
        3128,
        "a-1",
        datetime(2026, 12, 23, 10, tzinfo=UTC),
        "draft",
        "criteria unchecked",
        "#3200",
        "unchecked",
        ("nothing named",),
    )


def test_a_record_without_an_issue_or_a_time_reads_as_none() -> None:
    assert ends.end_of({"occurred_at": "2026-12-23T10:00:00+00:00"}) is None
    assert ends.end_of({"task_id": "GH-1", "occurred_at": "not a time"}) is None
