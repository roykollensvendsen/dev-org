# ADR-DEV-013: The MCP server is a top-level composition root, not a gateway adapter

How it is enforced:
`tests/test_architecture.py::test_every_module_imports_only_the_modules_it_declares`
and `tests/test_mcp_server.py`.

## Status

Accepted. Decided by the project owner on 2026-11-29.

## Context

Issue #93 (epic #84) delivers the MCP server. MCP is one inbound protocol
entry (specification 3.1, 4.0) with modular tool groups, and every call must
carry a verified `PrincipalContext` and go through the same identity, policy,
and validation layer as the API client (A74).

The repository already has two placement precedents that seem to conflict:

- ADR-DEV-011 says concrete adapters live in `gateway/` or `agents/`, never in
  `core/`. The A2A adapter is an inbound external-agent adapter and lives in
  `gateway/`.
- The CLI (`src/dev_org/cli.py`) is a top-level module, not under a layer, and
  it is the caller that chooses and wires the concrete adapters (ADR-DEV-012).
  The layering rule is `state < policy/agents/gateway/runtime < core`, and
  `core/` imports only adapter *protocols*, so nothing under `core/` may import
  the MCP adapter.

The distinguishing fact is *what the entry composes*. A2A in `gateway/` talks
only to the `Store` port and the legacy `Gateway.protocol`; it never calls a
core use case. The MCP server, by contrast, is an application entry that binds
a core use case (queue delay insight), the `PolicyEngine`, and the durable
store together and also needs to reach identity verification. That is the same
shape as `cli.py`: a composition root that sits above the layers and selects
the concrete services. Putting it in `gateway/` would force it to import
`core/`, which the module graph must not do (a gateway->core edge is the
reverse of the required dependency direction).

## Options considered

- **Place the MCP server in `gateway/`, beside A2A.** Rejected: the server
  must call a core use case and the policy engine; a `gateway/` module importing
  `core/` would create the exact backwards dependency ADR-DEV-012 forbids and
  the module-graph cycle guard would fail.
- **Place it in `core/`.** Rejected outright: ADR-DEV-011 forbids adapters and
  concrete protocol code in `core/`.
- **A new `api/` or `apps/` layer module.** Rejected for now: no second consumer
  of that layer exists, and creating a layer for one entry repeats the
  premature-abstraction mistake ADR-DEV-002 and section 3.3 warn about. `cli.py`
  already occupies the composition position; the MCP server takes the same one.
- **Top-level composition root, sibling to the CLI. Chosen.**

## Decision

The MCP server lives as a top-level module (`src/dev_org/mcp/`) that composes
the durable store, the queue-delay insight use case, the `PolicyEngine`, and an
identity verifier, and exposes MCP tools over the official MCP Python SDK. It
is a caller/composition root like the CLI, not an adapter owned by a layer. It
imports concrete modules freely because nothing imports it back. Identity
verification is defined here, next to its only current consumer (the MCP
entry), rather than spun out into a premature `identity/` module; the spec's
"Identity and access" module absorbs it when the REST/API entry gives it a
second consumer.

## Consequences

- The module graph stays acyclic: nothing under `core/` imports the MCP server,
  and the server sits where the caller already lives.
- MCP and the API client share the same `PolicyEngine` (A70/A74): a write
  action refused over MCP carries the same decision and policy version as one
  refused over the gateway/API.
- The server is instrumented only where it can be: it reads the store through
  the core insight use case and reads policy through the engine; it never
  opens a second database connection.
- What gets worse: identity verification is attached to the MCP entry today.
  When the REST entry lands, the verifier is promoted to a shared module; the
  rehosting cost is a move, not a rewrite, because the verifier is already a
  standalone function over plain claims.

## Related

- `src/dev_org/mcp/` (the server), `src/dev_org/core/board/loop/queue_insight.py` (the
  insight use case it composes).
- `src/dev_org/cli.py` (the composition-root precedent).
- `decisions/ADR-DEV-011` (placement follows responsibility) and
  `decisions/ADR-DEV-012` (the core depends on contracts, never on concretes).
