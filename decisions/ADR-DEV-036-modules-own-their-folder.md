# ADR-DEV-036: A module owns its folder, and an agent works inside one

How it is enforced:
`tests/test_architecture.py::test_every_module_imports_only_the_modules_it_declares`
and `src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py`.

## Status

Accepted on 2026-12-15, at the owner's request. A pilot on one module comes
before any other module moves.

## Context

dev-org is a modular monolith in one repository, but its modules are not
separate enough for many agents to work at once. On 15 December the source
held about 74,000 lines. Two files carried 6,580 and 4,468 of them, and most
issues touch one of the two. The 204 test files sit in one folder, and the
specification is one document. So deliveries collide in the same files, the
loop refuses issues whose files overlap, and every delivery runs a check of
five to nine minutes over the whole suite.

The owner's experience points the other way. Small plugins, each in a
repository of its own with one agent responsible for it and a manager
directing them, moved fast. Each agent read little, tested in seconds and
never collided with another. The owner asked for the same shape here: code
modules with clear layers and no cycles, an agent file per module that
mirrors the code's hierarchy, managers for the work between modules, and
rights given at the level where they belong.

## Options considered

- **Keep the layout and only cut the two big files.** Fewer collisions, but
  tests, specification and instructions stay shared, so an agent still needs
  the whole repository to work on one part. **Rejected as the whole answer;
  kept as a step.**
- **Split into many repositories now.** It gives the separation at once, but
  every change that crosses a boundary becomes several pull requests to
  order, and the contracts between them must be versioned before they are
  stable. It does not raise CI parallelism, which GitHub limits per account,
  not per repository. **Rejected for now.**
- **One repository, where each module owns a folder as if it were its own
  repository.** The folder holds the module's code, tests, part of the
  specification and an agent file. A declared list says which modules it
  may use. CI runs a module's tests when its folder changes, and an agent
  given a module may change only that folder. A module can move to its own
  repository later, once its contract is stable and it has its own
  releases. **Chosen.**

## Decision

1. **A module owns a folder** holding its code, its tests, its part of the
   specification and an `AGENTS.md` for the agent working on it. Agent files
   nest as the folders do, so an agent reads its module's file and those
   above it.
2. **A module declares what it may use.** `tests/test_architecture.py`
   refuses an import outside the declared list, as well as any cycle. The
   layer rules of ADR-DEV-011 and ADR-DEV-012 still hold.
3. **Rights follow the hierarchy.** A module agent's delivery is refused if
   it changes files outside its module. A change to the contract between
   modules is a manager issue, delivered by an agent given the modules on
   both sides. Continuous integration and the operator's settings stay with
   the owner.
4. **CI runs what a change touched.** A change in a module's folder runs
   that module's tests and the tests of the modules that use it. The full
   suite still runs before a merge to main (ADR-DEV-033).
5. **Complexity may only fall** (issue #1022). Each file's length and number
   of switched-off complexity limits are recorded and may not rise.
6. **Pilot first.** The terminal view (`dev-org top`) moves first. It is
   new, small, and reads only the fixed data format. Other modules follow
   one at a time, only once the pilot shows shorter deliveries and no
   collisions.

## Consequences

- Several agents can deliver in parallel, one per module, without colliding.
  The loop schedules by module rather than by file overlap.
- An agent reads its module rather than the whole repository, and runs that
  module's tests in seconds while it works.
- A misled agent can harm only its own module.
- Moving the existing tests and specification into modules is a long
  migration. Until it is done, the old layout and the new one live side by
  side, and the architecture test must handle both.
- A module that later needs its own releases can move to its own repository
  with little change, and become a project hub under epic #776.
