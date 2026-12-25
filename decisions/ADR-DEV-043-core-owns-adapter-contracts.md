# ADR-DEV-043: The core owns the contracts its adapters fulfil

How it is enforced: `tests/test_core_owned_contracts.py` refuses a core import
of an adapter layer that this record does not list. With every move landed,
`tests/test_architecture_adapter_imports.py` refuses any import of an adapter
layer from the core or `service.py`, protocol modules included, and names the
contract in `dev_org.core.adapter_contracts` to use instead (issue #4134).

## Status

Accepted by the owner on 2026-12-24. It was proposed on 2026-12-23 for epic
#3322, and it amends ADR-DEV-012.

## Context

An adapter is the code that talks to one outside thing, such as one engine or
GitHub. A contract states what the core needs from every adapter of a kind.

ADR-DEV-012 lets the core import contracts and never a concrete adapter. The
contracts themselves sit beside the adapters, in three modules:
`dev_org.agents.protocol`, `dev_org.gateway.protocol` and
`dev_org.gateway.scenario_contract`. So the core still imports the adapter
layers, and the owner of an adapter folder also owns what the core may ask for.

Epic #3322 turns this round: the core defines the contracts, adapters fit
them, and the core imports no adapter layer.

The contracts were placed low on purpose. An adapter may not import a higher
layer, and the core is higher. But adapters already import the core's common
part (`core-common` in the quality profile), which is ranked below them.

## Options considered

- **Leave the contracts beside the adapters.** Rejected: it costs nothing, but
  the core keeps importing adapter layers, so the epic's second criterion can
  never hold.
- **A new top-level folder, `src/dev_org/contracts/`.** Rejected: it would load
  faster, but no layer would own it. The question of who decides a contract
  would stay open.
- **One file per contract directly in `core/`.** Rejected: nothing would then
  tell a contract from the other small core files, and adapters need one
  folder they may import.
- **The folder name `core/contracts/`.** Rejected: `core/contracts.py` exists
  and does another job, the versions of contracts between modules.
- **Each core module declares the contract it needs.** Rejected for these
  modules: several core modules share the same errors and value types, which
  would be written many times. It stays right for a need only one module has.
- **Move everything in one pull request.** Rejected: 40 source files import
  `agents.protocol` alone, far over the eight files one slice may expect.
- **A folder inside the core that adapters may import.** Chosen.

## Decision

The core owns the contracts adapters fulfil. They live in
`src/dev_org/core/adapter_contracts/`, one file per contract. The quality
profile places that folder in `core-common`, which ranks below the adapters. An
adapter reads these contracts too, so from there no import points upward.

- A contract the core calls is defined in the core, and adapters import it from
  there.
- An adapter may import this folder and the rest of `core-common`, and nothing
  else of the core.
- A contract file imports only the standard library, `state` and `core-common`.
  It never imports an adapter.
- When the last move has landed, the core imports nothing from `agents/`,
  `gateway/`, `runtime/` or `providers/`.
- Choosing and building an adapter stays the caller's job, as ADR-DEV-012 says.

### What moves, in delivery order

Each row is one later slice of epic #3322, and each waits for the row above.
Issue #3325 delivers the first. File names are relative to `src/dev_org/`.

| Step | Protocol module | Part that moves | New home |
|---|---|---|---|
| 1 | `gateway/scenario_contract.py` | all of it | `core/adapter_contracts/scenario.py` |
| 2 | `gateway/protocol.py` | all of it | `core/adapter_contracts/gateway.py` |
| 3 | `agents/protocol.py` | the engine contract, its errors and its marks | `core/adapter_contracts/engine.py` |
| 4 | `agents/protocol.py` | the language contract and its facts about source files | `core/adapter_contracts/language.py` |

The smallest goes first, because it proves the new rule with one core importer.
The engine part goes before the language part because the other order breaks
the program, as described below.

### How each step moves

1. The code moves unchanged to its new home.
2. The old module becomes a re-export: it only imports the names from the new
   home. It stays until its last reader has moved, and is then removed.
3. Every core import of a moved name that runs when the program loads changes
   in the same step. An import used only for type checking may follow in a
   later slice, when the step would otherwise pass eight files.
4. The step updates the module's `module.toml`, its contract page and the
   module map. The contract keeps its name and version, as nothing it promises
   has changed.
5. The architecture test lost its list of modules the core may import once
   the last move landed; it now refuses every adapter import (issue #4134).

Point 3 is not a matter of taste. The moves were tried in a throwaway copy on
2026-12-23. With the engine contract moved and the core's imports left behind,
`dev_org.cli` failed to load with a circular import. It failed the same way
when the language part moved first. In the order above it loaded.

### Core imports that are not contracts

Two more core imports reach an adapter layer. Neither is a contract an adapter
fulfils, so neither goes to the new folder. Issue #3325 settles both this way:

| Module | Imported by | What happens |
|---|---|---|
| `runtime/places.py` | `core/limits.py` | Moves to `core/places.py` in `core-common`, as it holds only values and a parser. The runtime then imports it from there. |
| `gateway/service.py` | `core/handover.py` | The import goes away. The handover stores the gateway and never calls it, so the argument is removed. |

### What stays

- `providers/contracts.py` and the `ExecutionBackend` in `runtime/` stay. No
  core module imports them, so the core asks nothing of them today. One moves
  the day a core module needs it.
- A protocol that only an adapter uses stays in the adapter's folder.
- How adapters load as plugins is not decided here. Issues #3325 and #3338
  carry it.

## Consequences

- An adapter's folder can be replaced or removed without touching the core.
- A change to what the core asks for is a change in the core's own folder,
  seen by whoever looks after the core.
- **What gets worse:** loading a contract also loads the core package. In the
  trial `dev_org.agents.protocol` went from about 0.06 to 0.7 seconds. The
  command line loads the core already, so its commands do not pay this. A
  small program that needs only a contract does.
- **What gets worse:** until its last reader has moved, a contract has two
  addresses.
- **What gets worse:** adapters depend on a folder inside the core, so only a
  test, and no longer the folder layout, keeps them out of the rest.
- Reversing this costs the same four moves again.

## Related

- ADR-DEV-012, which this amends; ADR-DEV-011 and ADR-DEV-036.
- Epic #3322; issues #3325, #3338, #2159 and #2239.
- [The module map](../docs/design/module-map.md#proposed-modules), whose
  section on layers links here.
