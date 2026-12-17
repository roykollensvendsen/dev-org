---
name: dev-org-backlog
description: Manage dev-org's backlog and epics as board-authoritative work: break epics into concrete issues on the board, keep an epic open until its children are closed, and never restate the plan as a parallel task list in the repository. Use when splitting an epic, closing an issue that another issue names as its epic, or writing any plan that describes future issues. Read this before implementing any change that crosses a layer or touches how the rig operates: it is the automatic plan-first step, not a step the operator has to ask for.
last_reviewed: 2026-12-17 (grooming a stuck backlog: the rules applied by hand on 16 and 17 December)
---

# Backlog and epic management in dev-org

The board (GitHub Issues/Projects) is the authoritative home of tasks,
backlog, priority, acceptance criteria, dependencies, and decisions. The
system specification's section 4 states this directly: "No parallel task
list in Git." This skill is an operating checklist for the work that
touches that boundary; the specification is authoritative.

## The automatic plan-first step

Before implementing anything that is more than one small delivery, or that
touches the rig's operation, an agent must do this **without being asked**:

1. **Spec first**: does the change belong in dev-org-specification.md? If
   it sets operating policy (self-healing, notifications, failure classes),
   open the spec PR first; it is protected class and the operator merges it.
2. **Epic and slices**: if the work spans several deliveries, create (or
   reuse) a `type:epic` issue, break it into children with acceptance
   criteria, a `## Depends on` list, and `Part of epic #N` in each body,
   in delivery order.
3. **Then small PRs**: each slice is one runnable delivery.

The Dec 2026 pattern this prevents: a rig failure (missing model config,
dead watch, hung gh, partial deliveries blocking retries) was about to be
fixed straight to code; the operator had to ask twice for spec and slices.
The board and the spec already require this order; the agent must do it
without the reminder.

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

## Grooming a stuck backlog

When the loop has free lanes and no eligible issue, read its skip reasons
(`loop.skipped` in the trace, or `dev-org board`) and work the board in this
order. These are the rules a supervisor and a grooming agent applied by hand
on 16 and 17 December 2026, when 28 of 81 open issues carried `ready` but
almost none could be picked.

**What makes an issue pickable.** Every rule below exists because the loop
skipped an issue for it:

- A title of at most 60 characters. Count it before creating the issue: a
  61-character title gets `needs:split` from the split pass, and the loop
  skips it.
- Four sections: `## Why`, `## Acceptance criteria`, `## Expected files`,
  and `## Depends on`, with `- nothing` when there is no dependency.
- At most 3 criteria, written as `- [ ] N.` lines.
- Each criterion is provable by a named test. A criterion that only adds
  text to a document gets a test that asserts the text is in the file.
- At most 8 expected files, each checked on main
  (`git cat-file -e origin/main:<path>`) or a new test file.
- Exactly one `type:` label, one `prio:` label, and `ready`.

**Old issues.**

- Close an issue as done when the code its criteria name is on main and a
  test covers it. Find it with `git grep` on main and the merged PRs. The
  comment names the commit or PR.
- Close it as superseded when a later rule or module meets the same need
  another way, and name what replaced it.
- Otherwise rewrite it. Keep only the criteria main still lacks, and say in
  the Why what is already done. A criterion no delivery may meet, such as an
  edit to the changelog, goes under "Out of scope" with the reason.
- A Why says what the user loses today and how it behaves now. Name the file
  or function, found on main.

**Splitting.**

- Cut along layers in dependency order: core model, then storage, then views.
- List the parts already on main in the parent's `## Split into`; do not
  slice them again.
- Leave a part that waits on an owner choice unsliced, and name it in the
  parent.
- Take `ready` and `needs:split` off the parent once its slices exist.
- Before removing a stale `needs:split`, recount the three causes the split
  pass uses: more than 3 criteria, more than 8 files, or a title over 60
  characters. Remove the label only when none applies.

**Diagnosis reports.**

- Check each cause against main and the issues, open and closed.
- Close it when a commit or closed issue covers it, and name them.
- Fold it into an existing issue when the fix is the same.
- File a new delivery only when main still lacks the fix, for example when a
  hook has no caller.
- A diagnosis that has been split becomes the parent, with `type:epic`.

**An issue that keeps failing.** Read the verdict lines before blaming the
size of the issue. On 17 December, #274 and #291 failed nine and five times
on "not found" for tests that were only skipped on this machine. A split
would not have helped; the fix was in the verdict (#1289).

**Owner or supervisor.** A question goes to the owner only when it is about
how the owner uses or sees dev-org, money beyond a cap already decided, or
outside machines and hardware. Criteria, splitting, order and engineering
are the supervisor's to decide. Ask the owner one question at a time.

## Keeping an epic open

- An epic (`type:epic`) stays open until **every** issue naming it as `Part of epic #N` is closed. Closing the epic while children are open strands them without an open collector.
- A delivery PR for a child closes the child, not the epic. Do not put `Closes #N` for the epic in a PR that delivers only part of it.
- If an epic must be closed early, first close or move all its children; the epic is not closed while any child remains open.

## When writing plans and docs

- Put each fact in its authoritative location and link to it instead of copying it: acceptance criteria live in the issue, decisions live in `decisions/` ADRs, operational guidance lives in skills, and behavior lives in the specification.
- A tracked document may *mention* an issue in prose ("issue #13 delivers handover") or record a decision about it; it must not restate the backlog as a plan (a delivery chain of issue numbers, or `Part of epic #N` markers).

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

If advice in this skill conflicts with the system specification, follow the specification and report the mismatch for correction.
