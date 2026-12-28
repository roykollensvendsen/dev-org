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
   open the spec PR first; it is protected class, merged by the owner,
   the supervisor, or the loop where the rig grants it.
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

## Filing a decoupling slice

A decoupling slice is an issue that removes an import to lower the
propagation cost (how much of the system each module reaches through its
imports). `dev-org quality --edges` picks candidates, but its gain assumes
the import goes and nothing takes its place. On 28 December slice #5373
narrowed an import inside one node, and the cost rose from 5.16 to 5.18 %.

- Before filing, try the whole change: `dev-org quality --try-cut A:B
  --add C:D`, with one `--add` for each import the change brings in its
  place. An import between two modules of the same node is not on the graph,
  and the trial refuses it.
- File the slice only with that trial's before and after numbers in its
  Why, and only when the after is lower than the before. A trial that does
  not lower the cost is no slice; leave it out.

## Keeping a stock of ready work

Break work down just in time (specification section 3). Epics and the
module map hold the coarse plan; write detailed issues only when fewer free
ready issues remain than twice the lanes. First check the part is not
already done on main. Pass over a part whose expected files overlap work in
flight or another ready issue; among equals, take the one that splits the
most contended file.

## When writing plans and docs

- Put each fact in its authoritative location and link to it instead of copying it: acceptance criteria live in the issue, decisions live in `decisions/` ADRs, operational guidance lives in skills, and behavior lives in the specification.
- A tracked document may *mention* an issue in prose ("issue #13 delivers handover") or record a decision about it; it must not restate the backlog as a plan (a delivery chain of issue numbers, or `Part of epic #N` markers).

Splitting an epic or an over-big issue, keeping an epic open, and the checks
that enforce both are in [dev-org-issue-splitting](../dev-org-issue-splitting/SKILL.md).

If advice in this skill conflicts with the system specification, follow the specification and report the mismatch for correction.
