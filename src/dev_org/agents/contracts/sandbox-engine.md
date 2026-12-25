# Contract `sandbox-engine`, version 1

Provided by `dev_org.agents` (MOD-R9). Form: Python classes and texts.

The engine that delivers an issue from inside a rented machine (issue #347),
and what it needs to run on TrajRL (issues #348 and #349):

- `dev_org.agents.sandbox.engine`: `SandboxEngine`, its times
  (`SandboxTimes`) and the files a machine needs (`RoomFiles`).
- `dev_org.agents.sandbox.room`: the programs sent into the machine, and the
  names of the files there.
- `dev_org.agents.sandbox.trajrl_adapter`: `TrajrlAdapter`, the sandbox on TrajRL, and
  `TrajrlRun`, the pinned program it is driven with.

Only a caller that chooses the adapter (ADR-DEV-012) may use it: the
attempts' TrajRL place builds it there. The core never does.

A consumer names it as `dev_org.agents:sandbox-engine@1`. A change that breaks
a consumer raises the major version and is a manager's issue (MOD-R3).
