---
name: dev-org-fix-upward-import
description: Fix an import that points up the layers, where a lower module (state, policy, agents, gateway, core) imports a higher one or the core imports a concrete adapter. Find the import and what it takes, then give the lower layer a protocol for what it needs and let the caller choose and pass the concrete adapter (ADR-DEV-012). Make the move without changing behaviour and show the upward count fell. Use when the Quality view shows upward imports for a module, `tests/test_architecture.py` refuses an import, or a cleanup issue names this skill.
last_reviewed: 2026-12-18 (written for issue #1692, part of epic #1608)
---

# Fixing an upward import

Each layer may import its own layer or a lower one. An import that points
up means the lower layer knows how a higher part works, so a change up
there breaks code down here. The rule and its reason are
[ADR-DEV-012](../../decisions/ADR-DEV-012-core-depends-on-contracts-not-concretes.md):
the core depends on contracts, never on concrete adapters, and choosing
which adapter to run is the caller's job.

Where a module belongs at all is the
[architecture skill](../dev-org-architecture/SKILL.md); an import that
closes a loop is the [import cycle skill](../dev-org-break-import-cycle/SKILL.md).

## 1. Find the import and what it takes

1. Run `uv run dev-org quality --json` and read the module records with
   `upward_imports` above zero. The layer ranks are the `_CLEAN_RANKS` table in
   `src/dev_org/core/observe/quality/quality/profile.py` (state 0 up to commands, terminal view
   and api 5).
2. In the module, find the imports whose target has a higher rank, and
   write down each name taken. Imports under `if TYPE_CHECKING:` do not
   count.
3. For each name, read what the lower module does with it: calls a
   function, builds an object, reads a constant, or checks a type.

## 2. Choose the move

- **A constant, a plain value type or an exception** that has nothing to
  do with the higher layer: move it down into the lower layer, and let the
  higher module import it from there. No protocol is needed.
- **A concrete adapter or service the lower module calls** (an engine, a
  GitHub client, a store): **put a protocol in the lower layer.** It
  names only the methods the lower module calls, with their types. The
  lower module takes an object of that protocol as a parameter and never
  constructs one. The concrete class stays where it is and matches the
  protocol without importing it, or the adapter's layer already has a
  `protocol.py` (`agents.protocol`, `gateway.protocol`) to extend.
- **A single function the lower module calls**: take it as a parameter
  typed with `Callable[...]`. A one-method protocol for one caller is a
  premature port (specification 3.3).
- **The lower module needs most of the higher one**: it is placed in the
  wrong layer. Stop and use the
  [architecture skill](../dev-org-architecture/SKILL.md).

## 3. Make the move without changing behaviour

One upward import, or one target module, per pull request.

- Write the protocol, or move the value, first. Change the lower module to
  use it: the parameter replaces the import and any default that built
  the concrete object (`engine=OpenCodeAdapter()` is the mistake
  ADR-DEV-012 records).
- The caller chooses: the command, the CLI, a config reader or a factory
  in a higher layer builds the concrete adapter and passes it down. Update
  every caller in the same pull request.
- Tests pass a small fake that matches the protocol. That fake is the
  protocol's second user, which is what makes the protocol worth having.
- Do not read capability flags with `getattr` or test `isinstance`
  against a concrete class in the lower layer. If behaviour differs by
  adapter, it is a method on the protocol.
- Keep behaviour as it was. A rename or a fix is a separate pull request.
- Update the folder's declared imports and `AGENTS.md` if they list what
  it uses.

## 4. Show it worked

In the pull request:

- The tests that passed before pass unchanged, and
  `uv run pytest tests/test_architecture.py` is green.
- The module's `upward_imports` from `uv run dev-org quality --json`
  before and after: it fell by the imports removed, and no other module's
  count rose. `module_cycles` gained nothing.
- One line naming the protocol, the layer it lives in, and the caller
  that now chooses the adapter.

## Do not

- Move the import into a function body or under `TYPE_CHECKING` while
  still calling it at run time. The dependency is hidden, not gone.
- Put a concrete adapter into `core/` to make the import point sideways;
  adapters live in `agents/` or `gateway/` (ADR-DEV-011).
- Give the protocol methods the lower module does not call.
- Fix two target modules in one pull request.
