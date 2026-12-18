# Contract `engine-brief`, version 1

Provided by `dev_org.agents` (MOD-R9). Form: Python modules.

What every engine adapter shares when it briefs an engine and watches its
session, so the rules an engine is shown are written once. It is carried by
`dev_org.agents.brief` (the brief's fixed rules and `decided_first`),
`dev_org.agents.report_shape` (the report's shape and its reminder),
`dev_org.agents.test_scope` (the affected-tests rule),
`dev_org.agents.python_env` (the scrubbed Python environment),
`dev_org.agents.retry_count` (counting retried model calls) and
`dev_org.agents.session_steer` (steering a running session).

Its users are the engine adapters: the ACP adapter in `dev_org.agents.acp`
and the Claude Code adapter. A consumer names it as
`dev_org.agents:engine-brief@1`. A change that breaks a consumer raises the
major version and is a manager's issue (MOD-R3).
