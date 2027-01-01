# Contract `remote-engine`, version 1

Provided by `dev_org.adapters.agents` (MOD-R9). Form: Python classes.

The adapter that runs an engine session on a rented remote node over ssh
(issue #201). It is carried by `dev_org.adapters.agents.remote_engine`:
`RemoteEngine`,
which wraps a delegate engine and is bound to one node, and
`SSHRemoteTransport`, which raises `EngineError` when no ssh is installed.

Only a caller that chooses the adapter (ADR-DEV-012) may use it: the
attempts' dispatch builds it there (issue #2306). The core never does.

A consumer names it as `dev_org.adapters.agents:remote-engine@1`. A change that
breaks
a consumer raises the major version and is a manager's issue (MOD-R3).
