# ADR-DEV-037: Remote-node dispatch is an engine concern, not a new lease

Numbered ADR-DEV-018 until issue #282, which found that number shared with
the CLI subparsers record; older change log entries cite the old number.

How it is enforced: `tests/test_remote_dispatch.py`.

## Status

Accepted. Decided by implementation of issue #201 (phase 4 of epic #198).

Transport amended by ADR-DEV-024, which is still Proposed: the placement in
the engine layer and the task-keyed lease below stand.

## Context

Deliveries today run only in the local `dev-org-delivery` workspace: the
delivery entry (`cli.py`) claims one per-issue durable lease, builds the
gateway with ownership decided by that lease, and runs a local `acp`
engine in a local workspace (`DeliveryRunner`). The remote-node machinery
(TEE machines on Targon / Hippius, the `bittensor-compute` skill) is not
wired into the runner, so there is no verified local-pick → remote-run →
merge path with the same durable lease and evidence.

Two facts frame the change:

1. The durable lease (ADR-DEV-016, issue #168) is keyed by **task id**, not
   by node. Ownership, fencing, and single-start guarantees are decided at
   the entry before any engine starts. A delivery whose engine session runs
   on a remote node therefore already inherits the exact same lease and
   ownership rules as a local run — no new lease service needed.
2. The engine adapter owns *how* its engine really works (specification
   4.1; ADR-DEV-012: the core knows only the `EngineAdapter` contract).
   Whether the session runs on this machine or on a rented node is a property
   of how the engine runs, so remote dispatch belongs in an engine adapter,
   not in the core's lease or in the board.

## Options considered

- **A new durable remote-node lease service.** Rejected: the durable lease
  is already single-owner and node-agnostic; a second lease would duplicate
  the ownership guarantee and create a new abstraction for a change that does
  not need it (AGENTS.md: no premature port).
- **Remote dispatch in the core.** Rejected: it would make the core know how
  a specific remote transport works, violating ADR-DEV-012.
- **Remote dispatch as an engine adapter (chosen).** The entry keeps its
  durable, task-keyed lease untouched. When the caller names a node, the
  engine is wrapped in a `RemoteEngine` adapter that runs the delegate
  engine's session on that node through an injectable `RemoteTransport`, and
  returns the commit sha the session produced. `DeliveryRunner`, verification,
  rebasing, push, open-PR, and the verified-head record are unchanged, so a
  remote run is pushed and verified identically to a local one (AC3).

## Decision

Add an `engine`-layer adapter (`agents/remote_engine.py`) that implements the
existing `EngineAdapter` contract: given a delegate engine adapter, a
`RemoteTransport` (an injectable protocol so the adapter is testable without a
live node), and a node id, it runs the delegate's `deliver_issue` session on
the remote node and returns the commit sha. The CLI gains a `--node` argument
on the delivery verbs; when it is set, the delivery entry wraps the engine in
`RemoteEngine`, records the node id in the session-start and durable evidence
(so a remote run is observable and attributed), and the unchanged durable
lease still gives the exact local same single-owner guarantee. A real rental
on Targon / Hippius waits for Roy's yes and a set cap, per the
`bittensor-compute` skill; until then every node path is exercised through a
deterministic transport double.

## Consequences

- A delivery can be dispatched to a remote node workspace and its engine
  session runs there (AC1), pushed and verified identically to a local run
  (AC3) because the runner and lease are unchanged.
- The same durable lease and ownership hold for a remote run (AC2): the
  lease is acquired before the engine starts and is keyed by task, so a second
  worker or a restart cannot double-start a remote delivery any more than a
  local one.
- The remote node is attributed in evidence, so an operator following the
  delivery sees where it ran (observability + authorization trace to #194).
- What gets worse: wiring a live TEE transport is work deferred until Roy's
  yes; the adapter contract and the lease guarantee are the part proven now.

## Related

- `src/dev_org/adapters/agents/remote_engine.py` (the adapter), `src/dev_org/cli.py`
  (the `--node` wiring at the delivery entry), `decisions/`
  (ADR-DEV-011, ADR-DEV-012, ADR-DEV-016),
  `tests/test_remote_dispatch.py`.
- Issues #201, #198 (epic), #194 (steering authorization), #168 (durable lease).
