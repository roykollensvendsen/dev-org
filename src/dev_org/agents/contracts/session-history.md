# Contract `session-history`, version 1

Provided by `dev_org.agents` (MOD-R9). Form: Python functions and classes.

The engine side of reading one engine session (issue #3692). It is carried by
`dev_org.agents.session_history`, which renders a session's history and its
transcript entries, says which engines have a transcript, and names Claude
Code's session folders, and by `dev_org.agents.session_store`, whose
`opencode_session_store` opens the engine's own store.

Only a caller that chooses the adapter (ADR-DEV-012) may use it: the loop
wiring builds the session history and the entries there for the session,
transcript and diagnosis commands (issue #3692). The core never does.

A consumer names it as `dev_org.agents:session-history@1`. A change that breaks
a consumer raises the major version and is a manager's issue (MOD-R3).
