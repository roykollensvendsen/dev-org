# ADR-DEV-014: The REST entry shares identity and use cases with MCP at the top level

How it is enforced: `tests/test_a77_rest_mcp_equivalence.py`.

## Status

Accepted. Decided by the project owner on 2026-11-30.

## Context

epic #84's MCP delivery is reused by the REST entry (the A77 delivery). The
specification's section 3.2 requires that REST and MCP carry forward the same
verified `PrincipalContext` and enforce the same identity and mandate, and
acceptance test A77 requires the same use case to run through REST and MCP
with matching results, and that the architecture control refuses a direct
import of a concrete adapter from the core.

As of this decision the repository has one inbound protocol entry: the MCP
server, placed as a top-level composition root beside the CLI (ADR-DEV-013).
It owns identity verification in `src/dev_org/entries/api/mcp/identity.py` and the
insight/action use cases in `src/dev_org/entries/api/mcp/service.py`, wiring the store,
`QueueInsight`, and `PolicyEngine` together.

The REST entry is a second, separate protocol entry that binds the same core
use cases and the same policy and must give the same result for the same
action. Two things follow:

1. The identity verifier must be shared. ADR-DEV-013 already said it moves to
   a shared module "when the REST/API entry gives it a second consumer".
2. The use cases must be shared, not copied. If REST reimplemented the
   queue-delay and write-action logic, the two entries could drift and the
   A77 "same result" promise would be a hope rather than a fact.

## Options considered

- **Place REST in `gateway/` beside A2A.** Rejected by the same reasoning
  already applied to MCP in ADR-DEV-013: the REST entry calls a core use case
  and the policy engine, so a `gateway/` module importing `core/` would create
  the backwards dependency ADR-DEV-012 forbids.
- **Duplication: reimplement the use cases in `rest/`.** Rejected: two copies
  of the insight and write-action logic silently drift, exactly the divergence
  A77 forbids. The two entries must run one set of use-case code.
- **Place the shared use cases in `core/`.** Rejected: the write-action
  evaluation and its audit are an *entry* concern shared by inbound adapters,
  not a lifecycle or policy service the core owns; and they reference policy
  and identity directly.
- **Wrap `McpService` and have REST import it.** Rejected on naming and
  placement: `rest/` depending on `dev_org.mcp` would couple one protocol
  entry to another and put "mcp" inside a REST name.
- **Do nothing (a REST entry was already in scope).** Rejected: the delivery
  explicitly needs REST to exist and to guarantee the shared identity.

## Decision

The REST entry lives as a top-level composition root, `dev_org/rest/`, the
same position the MCP server and the CLI occupy (ADR-DEV-013). Identity
verification moves to a shared top-level module, `dev_org/identity.py`
(`PrincipalContext`, `verify_identity`, `IdentityDeniedError`, `ActorType`),
which both REST and MCP import; `dev_org/mcp/identity.py` becomes a
backwards-compatible re-export so the existing `dev_org.mcp` surface and its
tests are unchanged. The queue-delay and write-action use cases move once into
a shared top-level `EntryService` (`dev_org/service.py`) that composes the
durable store, `QueueInsight`, and the same `PolicyEngine` the API client
uses; `McpService` and `RestService` are then thin adapters over it. Each
entry passes its own source label (`mcp` or `rest`) so the append-only audit
log records which boundary acted.

## Consequences

- REST and MCP enforce the same identity and mandate and run the same use-case
  code, so A77's "same result" is a single fact tested once rather than two
  implementations compared.
- The identity verifier is now shared by two consumers (REST + MCP), which is
  the "second user" condition section 3.3 asks for before a shared abstraction
  is extracted; it is a pure function over plain claims, so the move is a
  re-export, not a rewrite.
- The module graph stays acyclic: `rest/` and `mcp/` are top-level and import
  `dev_org.identity` and `dev_org.service`; nothing under a layer imports
  them, and `core/` still imports only contracts, so A77's architectural refusal
  of a direct core->concrete-adapter import is preserved.
- An audit event now records whether the action came over REST or MCP
  (the `source` field), improving traceability without changing the decision
  itself.
- What gets worse: there are now three top-level composition roots (CLI, MCP,
  REST) to keep in step, and the re-export shim `dev_org/mcp/identity.py` is a
  small amount of indirection kept only for backward compatibility. If a
  second abstraction in the same family appears with no second consumer, the
  premature-abstraction rule applies again.

## Related

- `src/dev_org/rest/` (the REST entry), `src/dev_org/service/loop/service.py` (the shared
  entry use cases), `src/dev_org/foundation/support/identity.py` (the shared verifier),
  `src/dev_org/mcp/` (the MCP entry now delegating to both).
- `tests/test_a77_rest_mcp_equivalence.py` (A77 evidence; the architectural
  guard shared with `tests/test_architecture.py`).
- `decisions/ADR-DEV-011` (placement follows responsibility) and
  `decisions/ADR-DEV-012` (the core depends on contracts, never on concretes).
