# ADR-DEV-044: Built-in and plugin adapters plug in through the same contracts

How it is enforced:
`tests/test_adapter_plugin_record.py::test_the_record_states_the_built_in_and_plugin_rules_with_their_security`.
Loading plugins is built in issue #3338, which adds its own tests.

## Status

Proposed on 2026-12-24 for issue #3325 (epic #3322). It waits for the owner.
It builds on ADR-DEV-043 and changes one line of `agents/registry.py`, which
calls plugins out of scope. The rules below were agreed with the owner on
2026-12-23.

## Context

An adapter is the code that talks to one outside thing, such as one engine or
GitHub. ADR-DEV-043 lets the core define the contracts adapters fulfil, and
lets an adapter import those contracts from the core. That makes it possible
for code outside this repository to fulfil a contract too.

Today every engine registers itself with one call in `agents/registry.py`,
and the registry says outside packages are out of scope. A plugin is a
separately installed Python package that offers an adapter.

## Options considered

- **Only built-in adapters, as today.** Rejected: a new engine or board then
  always needs a change in this repository, so the contracts cannot be met
  from outside.
- **Plugins load by a path or a module name in the settings.** Rejected: it
  runs any code a settings file names, and nothing tells an installed package
  from a typing mistake.
- **Every installed plugin loads by itself.** Rejected: installing a package
  for another reason would give it dev-org's rights without anyone choosing it.
- **Built-in adapters wired in one place, plugins loaded through Python entry
  points and switched on in the settings, both through the same contracts.**
  Chosen.

## Decision

- Built-in adapters are wired explicitly, in one place, when dev-org starts.
  The registry stays that place.
- Modular adapters load as plugins through the same contracts, as Python entry
  points (the standard way an installed package announces what it offers).
- The core treats a built-in adapter and a plugin alike: it knows only the
  contract, never where the adapter came from.
- A plugin runs with dev-org's rights. So only plugins switched on in the
  settings load; an installed plugin that is not switched on never runs.
- dev-org shows which plugins are loaded, and which switched-on plugins are
  missing or do not fit their contract.
- A plugin that is missing or does not fit is refused by name, and never
  replaces a built-in adapter without being chosen.

## Consequences

- An engine or a board can be added without a change to this repository.
- **What gets worse:** a plugin can do anything dev-org can. Switching it on
  in the settings is the only gate, so the owner must trust what he enables.
- **What gets worse:** a contract change now also breaks plugins outside this
  repository, so the contract version (MOD-R3) matters more.
- Nothing is built by this record; issue #3338 builds the loading.

## Related

- ADR-DEV-043 and ADR-DEV-012; epic #3322; issues #3325 and #3338.
