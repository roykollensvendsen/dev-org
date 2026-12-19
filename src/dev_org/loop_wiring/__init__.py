"""The code that builds the board loop (module ``loop-wiring``, slice S11).

Its first part is the escalation glue, moved out of ``dev_org.service``
unchanged (issue #1963); the rest of the loop's wiring follows in later
slices of the module map.
"""

from __future__ import annotations

from dev_org.loop_wiring.escalation import (
    _escalation_alarm_age,
    _escalation_has_mergeable,
    _escalation_loop_running,
    _escalation_policy,
    _escalation_probe,
    _escalation_restart_tried,
    _escalation_start_session,
    _escalation_state_path,
    _EscalationJsonStore,
    _loop_escalate,
)

__all__ = [
    "_EscalationJsonStore",
    "_escalation_alarm_age",
    "_escalation_has_mergeable",
    "_escalation_loop_running",
    "_escalation_policy",
    "_escalation_probe",
    "_escalation_restart_tried",
    "_escalation_start_session",
    "_escalation_state_path",
    "_loop_escalate",
]
