---
name: dev-org-decouple
description: Cut one costly import so the system gets easier to change, the way the propagation cost fell from 9.84 to 7.7 percent on 25.12-26.12. Use when `dev-org quality --edges` names an import to cut, when the groomer files an edge issue, or when a plan says "move the names into a module of their own".
last_reviewed: 2026-12-26 (issue #4783)
---

# Cutting one costly import

Propagation cost is the share of the system a change in one module can reach.
An import is costly when removing it alone lowers that share a lot.

## 1. Measure

Run `dev-org quality --edges 20`. It ranks each import by the points the cost
drops when that import alone goes, and lists the names that cross it. Write the
cost before into the pull request.

Read the coupling grade too, before and after, not the propagation cost alone.
On 26.12 the cost kept falling while the grade fell from C to D: issue #4775
moved a module out of the service, and the new file had no layer.

A moved or new module gets its layer in the same pull request: add its line
to the layer map in `src/dev_org/core/quality/profile.py`. Left out, it falls
to the bottom layer and every import it takes counts as upward.

## 2. Pick the cut by what the importer takes

Read what the importer uses from the imported module, then pick one cut:

- **(a) The name already lives in a leaf file: import the leaf.** A leaf is a
  module that imports little. Example: PR for issue #4780 took a label from
  `core.labels` instead of through the groom module.
- **(b) A few small files sit in a big package: move them to a package of their
  own, with no re-export left behind.** A re-export would keep the old import
  alive. Example: issue #4724.
- **(c) The importer only builds and runs the thing: the caller injects a
  factory typed by a Protocol** (ADR-DEV-012). Example: issue #4733, where
  `BoardLoop` was only built and run, so moving its name would have moved the
  import without cutting it.

When none fits, do not move names by template. Read both modules and propose the
cut; if none exists, set the edge aside with the `stopped` label. The groomer
files such an edge as an analysis issue for `engine:claude-code`.

## 3. Never a door or facade

A door is a pass-through module that re-exports names. On 25.12 the door issues
(issue #4060) moved imports through doors, so fan-out rose and the code got
harder to follow.

## 4. One edge per pull request

Cut one import per pull request. Put the propagation cost and the coupling
grade, before and after, in its text.

## 5. Out of time: move, then repoint

When a pull request runs out of time, split it in two: first move the code with
the old import still working, then repoint the importers (issues #4775, #4776).

## In other languages

Steps 1, 2 (a) and (b), 4 and 5 hold in any language `dev-org quality`
measures. Cut (c) needs the language's form of an interface, such as a Protocol,
an interface or a trait.
