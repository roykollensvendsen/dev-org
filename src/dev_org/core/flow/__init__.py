"""Flow: how fast work merges, and why it stalls when it does (epic #1146).

The folder keeps the parts apart (ADR-DEV-036, issue #2022): the
measures read from the durable event log stand in :mod:`.events`, the
falling-rate watch in :mod:`.rate`, the per-hour count in
:mod:`.hourly`, the cause-finding replay of the trace in
:mod:`.diagnosis`, its merge side read back per pull request in
:mod:`.merge_side` (issue #2418), which side a finding blames in
:mod:`.merge_side_findings` (issue #4131), the lesson issues it files in :mod:`.response`,
and the one item an idle spell waits on most in :mod:`.top_blocker` (issue #3695),
and the hold of a top blocker that keeps failing the same way in :mod:`.relief_hold` (epic #3611).
The event-log names stay importable from ``dev_org.core.flow`` as before.
"""

from __future__ import annotations

from dev_org.core.flow.events import CheckTime, FlowView, check_time, flow_report

__all__ = ["CheckTime", "FlowView", "check_time", "flow_report"]
