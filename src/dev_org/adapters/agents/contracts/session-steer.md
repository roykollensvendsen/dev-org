# Contract `session-steer`, version 1

Provided by `dev_org.adapters.agents` (MOD-R9). Form: Python classes.

The adapter that sends a line of text into a running engine session through
the engine's own HTTP input (issue #156). It is carried by
`dev_org.adapters.agents.session_steer`: `SessionSteer`, whose
`steer(session_id=...,
text=...)` answers the engine's message id, and `SteerError`, raised with the
concrete reason when the engine cannot be reached or refuses the text.

Only the steer module (`dev_org.service.delivery.steer`) uses it, and hands it
to the `steer`
command (issue #3870). The core never does.

A consumer names it as `dev_org.adapters.agents:session-steer@1`. A change that
breaks
a consumer raises the major version and is a manager's issue (MOD-R3).
