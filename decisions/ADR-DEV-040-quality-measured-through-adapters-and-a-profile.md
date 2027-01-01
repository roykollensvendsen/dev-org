# ADR-DEV-040: Code quality is measured through language adapters and graded by a profile

How it is enforced: pending issue #1686, which adds the adapter protocol,
the profile and their tests. The view's side is TUI-11 to TUI-17 in
[the terminal view's specification](../src/dev_org/entries/tui/SPEC.md#the-quality-tab-how-good-the-code-is).

| | |
|---|---|
| Status | Accepted |
| Decides | How dev-org measures and grades code quality so that the same Quality tab works on any project and any view of quality |
| Decided by | The owner, with the supervisor, while shaping the demo on 18 December 2026 (epic #1608) |
| Amended by | [ADR-DEV-045](ADR-DEV-045-coupling-graded-by-propagation-cost.md): the system's coupling grade comes from propagation cost (issue #4150) |

## Context

Section 8.7 of the specification asks for code quality per module, layer
and system, with a ratchet that only lets it improve. The first measure,
`dev-org quality` (issue #1609), and the demo on branch
`devorg/quality-tab-demo` were written for dev-org: Python only, with
dev-org's own layer names written into the code.

While the demo took shape, the owner raised three points:

1. The pages must work for other code bases than dev-org, perhaps through
   adapters for different kinds of code.
2. People disagree on what quality is, so it should be configurable.
3. The measures should follow Clean Code and Clean Architecture
   (Robert C. Martin), including single responsibility.

Column names were a first sign of the problem. They had been short forms
of dev-org's module names and meant nothing in another project. They are
now numbers with full names in the rows.

## Decision

Quality is measured in three parts, and the views read only the middle one.

1. **Language adapters** read the code into neutral facts: files,
   functions (lines, complexity, arguments, flag arguments), classes
   (abstract or not, which fields each method uses), and imports between
   files. An adapter sits behind a protocol, like the engine adapters
   (ADR-DEV-011, ADR-DEV-012). There are two users from the start:
   - Python, through `ast` and radon;
   - every other language, through lizard, which counts complexity, length
     and arguments for about 20 languages. For these, imports and fields
     need one small reader per language, and until it exists those measures
     show as not measured, never as zero.

   Git history (which files change together) and test coverage (the
   Cobertura and LCOV reports most tools write) need no language adapter.
2. **A neutral measurement**: one versioned JSON document per commit with
   the system, its layers, its modules, the imports between modules, and
   the worst functions. Nothing in it names Python or dev-org.
3. **A quality profile** in the project's settings. It decides:
   - which layers exist and in what order; with none given, the levels
     are worked out from the import graph;
   - what counts as a module (folder depth);
   - which measures are graded, with their limits and grade cuts;
   - which grades make up the overall grade.

   dev-org ships one default profile, "clean", built on the two books. A
   project overrides values; it does not write code. The Quality tab's `?`
   dialog shows the limits in force.

   **What "clean" grades** (owner, 18 December 2026). A grade counts what
   is plainly too much, not every step from the ideal:
   - Complexity is the share of functions that are too big: complexity
     over 10, a body over 40 lines, or over 5 arguments. That is twice the
     books' ideal of 20 lines and 3 arguments. The ideal is shown as the
     target, in yellow.
   - Coupling counts imports up the layers, modules in an import cycle,
     painful modules, and imports into a clearly less stable module (an
     instability gap of 0.25 or more).
   - A painful module is in the zone of pain and also changes: five or more
     commits on main in the 30 counted days (issue #3652, 25 December 2026).
     Robert Martin defines the zone of pain as modules that are "highly
     stable and concrete": rigid, because they "cannot be extended" and are
     "very difficult to change". He adds that "nonvolatile components are
     harmless in the (0, 0) zone, since they are not likely to be changed",
     and gives a string library as the example (Clean Architecture,
     chapter 14). So a module in the zone that nobody changes costs nothing,
     and counting it would invite splitting or abstracting code that needs
     neither. The zone of pain is still listed in full beside the grade.
     When the changes were not counted, the whole zone counts, as before.
   - Responsibility counts extra jobs. Size is the share of lines in files
     over 800 lines. Coverage is lines and branches run by the tests.
   - Each grade runs from A to E, with cuts of 0, 2, 5 and 10 for counts and
     2, 4, 7 and 12 % for complexity.

   Once a grade reaches B, the profile tightens that grade's limit one step
   toward the ideal. The bar rises as the code improves, as the ratchet
   does.

   At ec02a454 the ideal limits would flag 894 of 4,638 functions, which
   is a list nobody can act on. The graded limits flag 375.

## Consequences

- The Quality tab, the ratchet and `dev-org quality --json` read one
  document, so they cannot disagree on a number.
- A measure an adapter cannot produce is shown as not measured, and grades
  that need it are left out of the overall grade, never filled with zero.
- A new language needs an adapter, not a change to the tab.
- The profile is a contract. Changing a limit changes grades, so the
  history records which profile and version produced each measurement. A
  trend across a profile change is drawn with a mark at the change.
- Rejected: hard-coding dev-org's layers and limits. That would only suit
  dev-org.
- Rejected: one adapter per measure tool (radon, lizard, coverage) feeding
  the views directly. The views would then have to know every tool.
- Rejected: letting each view compute its own measures. That was the
  first demo's speed problem, and it would let views disagree.
