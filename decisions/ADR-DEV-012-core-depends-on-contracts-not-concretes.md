# ADR-DEV-012: The core depends on contracts, never on concrete adapters

How it is enforced:
`tests/test_architecture_adapter_imports.py::test_the_core_and_the_service_import_no_adapter_layer`
and `tests/test_architecture.py::test_the_module_graph_has_no_import_cycles`.

## Status

Accepted. Decided by the project owner on 2026-11-29.

[ADR-DEV-043](ADR-DEV-043-core-owns-adapter-contracts.md), accepted on
2026-12-24, replaces one part of this record: that the core imports its contracts from the
adapter layers (`agents.protocol`, `gateway.protocol`). There the core defines
them, and adapters import them from the core. Every contract has now moved,
so the allowance for protocol imports is withdrawn (issue #3986).

The rest of this record is not replaced. The core never imports a concrete
adapter, the caller chooses the adapter, and the module graph has no cycles.

## Context

The delivery runner was written with its engine chosen inside the core:
`DeliveryRunner.__init__` defaulted to `OpenCodeApcAdapter()` and imported
it directly. To decide its own behaviour the runner also read engine
capability flags with `getattr`, polled the working tree, and swept up
uncommitted work. That leaked knowledge of how one engine works into the
core, and it is exactly the class of mistake that made engines
non-interchangeable (section 4.1: "new engines must be addable through
adapters").

The repository already had one mechanical architecture guard
(`tests/test_architecture.py`, from the A2A adapter placement mistake),
but it only checked where adapter *classes* live, not which modules the
core *imports*. So this mistake passed the guard.

## Options considered

- **A capability flag on the engine** (`commits_itself`), read by the core
  with `getattr`. Rejected: the core still knows engine internals, just
  behind a flag; it was the same leak in a thinner disguise.
- **A directive in the mandate, always sent.** Rejected: an engine that
  commits itself would be told how to commit, fighting its own convention.
- **The adapter owns the whole delivery translation.** The adapter has one
  method, `deliver_issue`, which runs its engine to completion and returns
  the commit sha. The core only knows the `EngineAdapter` contract and
  never chooses or inspects an engine. Choosing the engine is the caller's
  job (the CLI, a config, a factory). Chosen.

## Decision

The core never imports a concrete adapter module (agents.acp,
gateway.github, ...). It once imported the adapter *protocols*
(agents.protocol, gateway.protocol); since
[ADR-DEV-043](ADR-DEV-043-core-owns-adapter-contracts.md) it imports
nothing from `agents/`, `gateway/` or `machines/`, protocols included, and
takes each contract from `core/adapter_contracts/` instead. Choosing which engine or board adapter to run is a caller's job,
never the core's. The module graph has no import cycles: each module
depends only on lower layers (state lowest, then policy/agents/gateway/
runtime, then core).

## Consequences

- Engines and adapters are genuinely interchangeable: adding one touches
  only its adapter and the caller that selects it, not the core.
- The core's git plumbing is only what the core owns (branch, rebase,
  push); engine-specific work lives in the adapter.
- The rule is enforced mechanically:
  `tests/test_architecture_adapter_imports.py` fails when core/ imports any
  adapter layer, naming the file, the line and the contract to import
  instead, and `tests/test_architecture.py` fails when the module graph
  has a cycle. A future instance of this mistake is a red test, not a
  review comment.
- What gets worse: the caller (CLI) now names the engine explicitly, so
  wiring one engine per command is slightly more verbose; that is the
  correct cost of keeping the core engine-agnostic.

## Related

- `src/dev_org/adapters/agents/protocol.py` (EngineAdapter contract, EngineError)
- `src/dev_org/core/delivery.py` (the runner, engine-agnostic)
- `tests/test_architecture.py` (the mechanical guards)
- `decisions/ADR-DEV-005.md` (the ACP adapter), ADR-DEV-011 (placement
  follows responsibility)
