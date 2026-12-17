---
name: dev-org-issue-splitting
description: Split a dev-org epic or an over-big delivery issue into slices on the board, and keep the epic open until every child is closed. Use when splitting an epic or an issue too big for one delivery, or when closing an issue another issue names as its epic.
last_reviewed: 2026-12-17 (split out of dev-org-backlog, issue #1461)
---

# Split epics and over-big issues into slices

The board rules and the plan-first step are in [dev-org-backlog](../dev-org-backlog/SKILL.md);
read it first. Grooming a stuck backlog stays there too.

## Before splitting an epic

1. Read the repo's [AGENTS.md](../../AGENTS.md), the [work protocol](../../docs/development/work-protocol.md), and the relevant sections of [the specification](../../dev-org-specification.md).
2. Confirm the epic is a "planned epic, not a ready implementation issue" (its body says so) before decomposing it.
3. Break it into concrete issues **on the board**, each with its own acceptance criteria, dependencies, scope, and the A-tests it must pass. Order them with each child's `## Depends on` list (issues only, never a pull request), and mark each child's body with `Part of epic #N` so the epic's children are findable. (Write `#N` as a placeholder — a concrete number in a tracked file would look like a parallel plan.)
4. Do **not** write the breakdown as a tracked document in the repository. The plan lives on the board; a repo copy duplicates the authoritative source and silently drifts.

## Splitting an over-big delivery issue (by hand, until `approve` lands)

An issue that is not an epic can still be too big for one delivery: a
whole spec surface in one issue (dozens of rules) must become slices
of two or three criteria, because one issue becomes one pull request
(DEL's first rule) and BOARD-R5 allows only two or three criteria. The
machine flow (the session proposes, the operator's `approve` carries
it out) is being built — issue #434, mentioned here in prose — and
until it lands the breakdown is hand work. The spec owns the rules
(BOARD-R27 to BOARD-R31); this is the operating checklist, learned on
the run that split eight surfaces into 46 slices.

1. Read the issue's body and the spec surface it names **from the
   merged main** (`git show origin/main:spec/surfaces/<name>.md`; the
   delivery and generations surfaces live at `spec/<name>.md`), not
   from a stale checkout.
2. Inventory the rules; separate the `built` ones (satisfied today —
   leave them out of acceptance criteria) from the `target` ones (the
   work).
3. Group the target rules into 3-6 coherent slices. The first slice is
   the thinnest whole that works end to end (BOARD-R27); later slices
   widen. Fit-for-purpose groupings repeat: store / writer / view for
   a log; grammar and streams / shared rendering / per-command
   behavior / help and formats for a command surface.
4. **Coverage-check before creating anything**: every target rule and
   every criterion of the old issue must land in exactly one slice.
   Reject a draft that leaves a rule out or puts one in two slices,
   and rework it rather than shipping the gap.
5. Keep the template exact. The body opens with `Part of epic #N`,
   then `Short name: <slug>` (the branch slug, GIT-R1). The headings
   are spelled exactly `## Why`, `## Acceptance criteria` (two or
   three items), `## Out of scope`, `## Expected files`,
   `## Depends on` — and `- nothing` is written out, because a missing
   list is a fault. English only.
6. Dependencies point at earlier slices only, so the parts form a DAG.
   Create slices in delivery order: the loop picks lowest priority
   first, then lowest issue number, so creation order is the pick
   order.
7. Label every slice `type:delivery`, the old issue's priority, and
   `ready` — the operator's yes is the go (BOARD-R31). Record
   slug -> number as you create, so a rerun does not create twice and
   only rewrites the dependency references.
8. The old issue keeps its criteria as a tracking list and must not be
   picked whole: take `ready` off it and append a `## Split into`
   list with the slice numbers. dev-org never does this on its own
   (BOARD-R9); the operator asks for the breakdown.
9. Pitfalls while today's loose parser is still the gate (they fall
   away when the board parser of BOARD-R6 lands): the phrases
   `expected files` and `blocked by` in *prose* fool ready-check —
   `expected files` in a Why paragraph makes it report "does not list
   expected files", and any line holding `blocked by` declares its
   numbers as dependencies. Keep both phrases out of prose; only the
   heading and real dependency lines may carry them. And ready-check's
   overlap list is advisory: it compares against every open issue
   (including old umbrellas), while the loop only holds a slice whose
   files overlap an issue it actually picked — a slice whose only
   complaint is overlap is still pickable.

The full run — rule extraction, grouping, creation, verification —
is recorded in the hand-off runbook `issue-splitting.md`; read it
when a breakdown is larger than one surface.

## Keeping an epic open

- An epic (`type:epic`) stays open until **every** issue naming it as `Part of epic #N` is closed. Closing the epic while children are open strands them without an open collector.
- A delivery PR for a child closes the child, not the epic. Do not put `Closes #N` for the epic in a PR that delivers only part of it.
- If an epic must be closed early, first close or move all its children; the epic is not closed while any child remains open.

## Enforcement

The repository enforces both sides mechanically, so a mistake turns CI red
instead of passing silently:

- `.github/workflows/checks.yml`'s `epic-close` job refuses a PR whose body
  closes an epic that still has open children.
- `tests/test_no_parallel_task_list.py` fails when a tracked document in
  `docs/` or `decisions/` carries a delivery chain of issue numbers or a
  `Part of epic #N` marker.

Run the repo's checks before opening or updating a PR, and report which
checks actually ran and their result.

