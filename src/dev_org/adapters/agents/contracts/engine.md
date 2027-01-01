# Contract `engine`, version 1

Provided by `dev_org.adapters.agents` (MOD-R9). Form: a Python protocol.

The engine-independent agent adapter: what the core may ask of any engine,
never how one engine works. It is carried by `dev_org.adapters.agents.protocol`:
`AgentAdapter`, `Capabilities`, `SessionUsage`, the errors `EngineError`,
`ModelUnknownError` and `DeliveryPartialError`, the process marks `OWNER_ENV`
and `ATTEMPT_ENV`, and `attempt_mark`.

A consumer names it as `dev_org.adapters.agents:engine@1`. A change that breaks
a
consumer raises the major version and is a manager's issue (MOD-R3).
