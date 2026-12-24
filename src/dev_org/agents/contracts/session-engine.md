# Contract `session-engine`, version 1

Provided by `dev_org.agents` (MOD-R9). Form: Python functions and classes.

The engine side of reading and steering one engine session (issue #3692). It
is carried by `dev_org.agents.session_history`, which renders a session's
history and its transcript entries and names Claude Code's session folders,
by `dev_org.agents.session_store`, whose `opencode_session_store` opens the
engine's own store, and by `dev_org.agents.session_steer`, whose
`SessionSteer` sends text to a running session or raises `SteerError`.

Only a caller that chooses the adapter (ADR-DEV-012) may use it: the loop
wiring builds the session history, the entries and the steer there for the
session, steer and transcript commands (issue #3692). The core never does.

A consumer names it as `dev_org.agents:session-engine@1`. A change that breaks
a consumer raises the major version and is a manager's issue (MOD-R3).
