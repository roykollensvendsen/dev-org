"""The front door the audit command reaches the core through (issue #4040).

Epic #3322 asks that each interface reach the core through one small door
per area. The board audit needs the audit pass and its records, the
delivery branches and their removal, the work view over the trace, and the
board's issue record. This door only names them, so a change behind any of
them stops here instead of reaching the command. It knows no adapter.

The audit, repair and branch reads are thin calls that look their target up
when they run, so a test that replaces the core's own function is still
obeyed through the door.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core import audit as _audit
from dev_org.core import workspace as _workspace
from dev_org.core.audit import KINDS, AuditFinding, AuditRepairer, AuditSource, OpenHold, TraceRow
from dev_org.core.board import BoardIssue
from dev_org.core.work_view import WorkView

if TYPE_CHECKING:
    from collections.abc import Callable


def audit(source: AuditSource) -> list[AuditFinding]:
    """Run one audit pass over ``source``, as ``core.audit.audit`` does."""
    return _audit.audit(source)


def repair(
    findings: list[AuditFinding],
    source: AuditSource,
    repairer: AuditRepairer,
    *,
    on_event: Callable[[str, dict[str, object]], None] | None = None,
) -> list[AuditFinding]:
    """Apply the fixable repairs, as ``core.audit.repair`` does."""
    return _audit.repair(findings, source, repairer, on_event=on_event)


def delivery_branches(repo: str) -> list[str]:
    """The delivery branches of ``repo``, as the workspace lists them."""
    return _workspace.delivery_branches(repo)


def discard_branch(repo: str, branch: str) -> None:
    """Delete one delivery branch of ``repo``, as the workspace does."""
    _workspace.discard_branch(repo, branch)


__all__ = [
    "KINDS",
    "AuditFinding",
    "AuditRepairer",
    "AuditSource",
    "BoardIssue",
    "OpenHold",
    "TraceRow",
    "WorkView",
    "audit",
    "delivery_branches",
    "discard_branch",
    "repair",
]
