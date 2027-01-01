"""The front door the audit command reaches the core through (issue #4040).

Epic #3322 asks that each interface reach the core through one small door
per area. The board audit needs the audit pass, its repairs and its records,
and the board's issue record. This door only names them, so a change behind
any of them stops here instead of reaching the command. It knows no adapter.

The delivery branches and the work view over the trace belong to later
domains (ADR-DEV-047), so the command takes them from ``workspace_wiring``
in the service layer instead of through this door (issue #6438).

The audit and repair are thin calls that look their target up when they
run, so a test that replaces the core's own function is still obeyed
through the door.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.watch import audit as _audit
from dev_org.core.observe.watch.audit import (
    KINDS,
    AuditFinding,
    AuditRepairer,
    AuditSource,
    OpenHold,
    TraceRow,
)
from dev_org.model.board.board import BoardIssue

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


__all__ = [
    "KINDS",
    "AuditFinding",
    "AuditRepairer",
    "AuditSource",
    "BoardIssue",
    "OpenHold",
    "TraceRow",
    "audit",
    "repair",
]
