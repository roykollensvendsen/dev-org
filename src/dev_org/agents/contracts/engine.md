# Contract `engine`, version 1

Provided by `dev_org.agents` (MOD-R9). Form: a Python protocol.

The engine-independent agent adapter: what the core may ask of any engine,
never how one engine works. It is carried by `dev_org.agents.protocol`:
`AgentAdapter`, `Capabilities`, `SessionUsage`, the errors `EngineError`,
`ModelUnknownError` and `DeliveryPartialError`, the process marks `OWNER_ENV`
and `ATTEMPT_ENV`, and `attempt_mark`.

The contract also carries the shared pieces every engine adapter builds a
delivery from, so an engine in its own folder (such as `dev_org.agents.acp`)
reaches them without reaching another engine: the brief's rules
(`dev_org.agents.brief`, `dev_org.agents.test_scope`), the report's shape
(`dev_org.agents.report_shape`), the cleaned Python environment
(`dev_org.agents.python_env`), the count of retried model calls
(`dev_org.agents.retry_count`) and the steering of a running session
(`dev_org.agents.session_steer`). Adding these names broke no consumer, so
it raised the minor version to 1.1 and consumers still name `engine@1`
(issue #1587).

A consumer names it as `dev_org.agents:engine@1`. A change that breaks a
consumer raises the major version and is a manager's issue (MOD-R3).
