"""Ask an ACP engine once more for its report when a finished turn left none.

The delivery reads ``.devorg/report.json`` to tie the passed checks to the
criteria; a finished turn that leaves it off became a closed draft on 15
December (t-GH-951). So a successful turn that wrote no report gets one
reminder on the same engine session, while the engine still holds the
context, and the trace records that it was sent (t-GH-963). The report is
never committed: it stays untracked for the delivery to read and remove.

Moved out of the adapter class (issue #2003); the adapter calls it with its
own event recorder and engine name.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from acp.client.connection import (  # type: ignore[attr-defined]  # SDK does not export it in __all__
    TextContentBlock,
)

from dev_org.adapters.agents.report_shape import REPORT_REMINDER

if TYPE_CHECKING:
    from collections.abc import Callable

    from acp.client.connection import ClientSideConnection

    from dev_org.foundation.state.models import Task


def report_written(workspace: str) -> bool:
    """Whether the engine left its report where the delivery reads it (t-GH-951)."""
    return (Path(workspace) / ".devorg" / "report.json").is_file()


def reminder_record(task: Task, source: str) -> dict[str, object]:
    """The ``task.progress`` record that says the engine was asked once more.

    It carries the task's real identifiers so the trace never names an
    invented scope; the human log line is skipped for task progress, as it
    is for every progress event (LOG-R16).
    """
    return {
        "event_type": "task.progress",
        "task_id": task.id,
        "title": task.title,
        "organization_id": task.organization_id,
        "project_id": task.project_id,
        "source": source,
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "report_reminder": True,
            "agent_reported": True,
        },
    }


async def remind_if_missing(
    conn: ClientSideConnection,
    session_id: str,
    workspace: str,
    record: Callable[[], None],
) -> None:
    """Send the reminder on ``session_id`` unless the report is already there."""
    if report_written(workspace):
        return
    record()
    await conn.prompt(session_id=session_id, prompt=[TextContentBlock(type="text", text=REPORT_REMINDER)])
