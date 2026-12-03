---
name: dev-org-parallel-work
description: Plan and integrate parallel or cross-module development in the dev-org repository. Use when work spans shared contracts, multiple components, or concurrent agents; skip for isolated edits with no shared boundary.
last_reviewed: 2026-12-03 (delivery retrospective, overnight loop: aborted-work residue)
---

# Parallel work in dev-org

Use this skill to keep concurrent repository work independent, testable, and easy to integrate. The system specification is authoritative; this skill is an operating checklist.

## Before splitting work

1. Read the repo's [AGENTS.md](../../AGENTS.md), [work protocol](../../docs/development/work-protocol.md), and the relevant sections of [the specification](../../dev-org-specification.md).
2. Confirm the backlog item has a concrete result, acceptance criteria, known dependencies, affected components/contracts, and a verification path.
3. Map file and contract overlap. Keep tightly coupled changes together. For a shared contract, name one temporary owner and agree on the interface and compatibility before parallel implementation.
4. Assign only work that can start now. Express real blockers as dependencies; do not create artificial ordering between independent tasks.

## While implementing

- Give each concurrent change its own branch and writable worktree.
- Work against established ports and contract tests or test doubles. Do not invent a competing interface to avoid waiting for a necessary contract decision.
- Keep changes small and integrate when their acceptance criteria pass. Stop duplicate or obsolete jobs that consume shared CI or test capacity.
- If overlap or an unknown dependency appears, pause only the conflicting part, record the concrete blocker, and agree ownership or sequencing. Continue independent work.
- Treat scarce workers, CI capacity, test environments, physical benches, and external quotas as scheduled resources.

## Integrate and report

Verify the affected component and contract, then verify the actual combined change with the repository's documented checks. Do not claim a check ran unless it did. Report changed behavior, shared contracts, verification evidence, remaining blockers, and integration risks. Use observed queue time, conflict/rework rate, integration failures, and CI wait to identify the next bottleneck; do not use agent count as a proxy for throughput.

After a merge, delete the branch locally and run `git fetch --prune` so a stale `origin/<branch>` reference does not linger: GitHub may already have removed the branch, but the local remote-tracking reference outlives it and `git branch -r` will keep showing it until pruned. A merged branch left behind is dead weight the next worker has to tell apart from live work.

## When parallel deliveries touch the same read path

Two independent deliveries can still conflict when both change the same module, even if they touch *different* features. Observed live (overnight self-delivery, #169 × #193): both added read-path behaviour to `store.py`/`cli.py` (bounded observer reads and per-attempt selection), so the rebase conflicted and git could not auto-merge. The fixes were complementary, but the merge still needed an operator to keep BOTH and update the affected tests.

Follow this when overlapping read/state paths are in flight:

1. If two deliveries touch the same module or its tests, call out the shared surface when splitting the work, and decide a merge order or a temporary owner for that file before both run.
2. When integrating a conflicted but complementary change, resolve by keeping both behaviours and their tests — do not pick one side. A forced "ours/theirs" that drops a behaviour is a silent regression.
3. Verify the combined change with the repository's checks (including the other delivery's tests), not just the new one.
4. Prefer the low-level primitives and one-contract principle (issues #208–#211) so concurrent work composes instead of colliding at the same helper.

## After an aborted delivery: clear the branch and worktree residue first

A delivery killed mid-run (a connection drop, a crash, a timeout) leaves two
kinds of residue that silently block every later delivery — the loop looks
idle but is stuck:

- **Uncommitted work on the delivery branch.** The unfinished-work guard
  (issue #176) refuses to start a fresh session over a tree with uncommitted
  changes, so the issue is stuck forever. Before retrying, **preserve the
  work** (commit it on the branch or stash it to a rescue file — never
  delete it; it is often the delivery's real implementation, e.g. the
  278-line `merge_keeper.py` rescued from #264), then clear the tree.
- **Orphaned git worktrees.** A delivery that creates a per-branch worktree
  and is then killed leaves it registered; the next delivery for that branch
  fails with "branch is already used by worktree at …". List them with
  `git worktree list`, confirm none is in use (`readlink /proc/<pid>/cwd`),
  and remove the orphans with `git worktree remove <path> --force`.

Recognise the symptom: a `work --loop` that picks issues and immediately
logs `loop.delivered result="1"` again and again is not delivering — it is
hitting a guard on every issue. Check the delivery clone's `git status`
and `git worktree list` before debugging anything else.

If advice in this skill conflicts with the system specification, follow the specification and report the mismatch for correction.
