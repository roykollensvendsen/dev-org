"""An engine's report never recreates a workspace that is gone (issue #1210).

The engine writes the delivery's report to ``.devorg/report.json`` in its
workspace. On 16 December a session wrote it after its workspace had been
moved away (or was never made), and the write made the folder again: a
folder holding only that file, and no git worktree, which then blocked every
later attempt on the issue at ``git worktree add``.

:class:`ReportPlace` sits in front of the engine's file writes. A report
written while the workspace is a git worktree goes through unchanged. A
report written when the workspace is not one is stored in the attempt's own
record folder instead, and the write itself is refused with a reason that
names where the report went, so no folder is made at the workspace path.
The reminder to write a missing report is likewise only sent while the
workspace still exists as a worktree.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING, Final

from claude_agent_sdk.types import PermissionResultDeny

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The report's path inside a workspace.
REPORT_PATH: Final = pathlib.PurePosixPath(".devorg") / "report.json"

#: The file the report is kept as in the attempt's record folder.
RECORD_NAME: Final = "report.json"


def workspace_live(workspace: str | pathlib.Path) -> bool:
    """Whether ``workspace`` is still a git worktree (it holds a ``.git`` entry)."""
    return (pathlib.Path(workspace) / ".git").exists()


class ReportPlace:
    """Send the engine's report to its workspace, or to the record when that is gone."""

    def __init__(
        self, workspace: str | pathlib.Path | None = None, record_dir: pathlib.Path | None = None
    ) -> None:
        """Bind the delivery's workspace and the attempt's record folder (None: no delivery)."""
        self.workspace = pathlib.Path(workspace) if workspace is not None else None
        self.record_dir = record_dir

    def _targets_report(self, tool_input: Mapping[str, object]) -> bool:
        """Whether a file write names the workspace's report file."""
        path = tool_input.get("file_path")
        if self.workspace is None or not isinstance(path, str):
            return False
        target = pathlib.Path(path)
        if not target.is_absolute():
            target = self.workspace / target
        return target == self.workspace / REPORT_PATH

    def decide(self, tool_name: str, tool_input: Mapping[str, object]) -> PermissionResultDeny | None:
        """Keep a report for a missing workspace in the record and refuse the write; else None."""
        if tool_name != "Write" or self.workspace is None or self.record_dir is None:
            return None
        if not self._targets_report(tool_input) or workspace_live(self.workspace):
            return None
        content = tool_input.get("content")
        self.record_dir.mkdir(parents=True, exist_ok=True)
        kept = self.record_dir / RECORD_NAME
        kept.write_text(content if isinstance(content, str) else "", encoding="utf-8")
        message = (
            f"dev-org kept your report in the attempt's record at {kept}: the workspace "
            f"{self.workspace} is no longer a git worktree, so nothing is written there. "
            "Do not recreate the workspace folder."
        )
        return PermissionResultDeny(message=message)


__all__ = ["RECORD_NAME", "REPORT_PATH", "ReportPlace", "workspace_live"]
