# ADR-DEV-020: Parallel delivery — one worktree per delivery, independent by file set

How it is enforced: `src/dev_org/foundation/state/tests/test_parallel.py` and `tests/test_check_parallel.py`.

## Status

Accepted, executors t-GH-252, 2026-12-02: the per-delivery worktree half
(ADR-DEV-020) is implemented. `DeliveryRunner` creates a dedicated `git
worktree` per branch under `DEVORG_WORKTREES_ROOT` (default
`~/.local/share/dev-org/worktrees`), runs each delivery inside it, and can
remove it after the PR merges or the issue is abandoned. The file-set
independence half remains the successor scheduler's, as deferred below.

## Context

The delivery runner (core/delivery.py) uses **one shared workspace**
(`self.workspace`, `/tmp/opencode/dev-org-delivery`) for every delivery:
`_ensure_clean_workspace` checks out one branch at a time into that single
tree. The durable per-issue lease (ADR-DEV-016, #168) stops two workers from
double-starting the *same* issue, but nothing stops two workers from
delivering *different* issues concurrently — and they would collide on the
shared workspace (one checkout overwrites the other) and on shared files.

The live evidence is the night of Dec 1→2: ten deliveries, and roughly eight
rebase/merge conflicts on shared files (`CHANGELOG.md`, `dev-org-specification.md`,
`src/dev_org/cli.py`, `src/dev_org/entries/cli/completion.py`) that an operator resolved
by hand, always "keep both". The delivery flow rebases onto a moving main
(`_rebase_onto_main`) and a conflict is a documented blockage, never
force-resolved. Under concurrency, that blockage would be routine.

#203's acceptance criteria: each concurrent delivery in its own worktree and
lease; two independent deliveries land as two clean PRs with no shared-workspace
or branch collision; the existing lease holds; a reproducible test runs two in
parallel and both merge cleanly.

## Options considered

1. **Do nothing** — keep one workspace, one delivery at a time (the status
   quo, ADR-DEV-017: scale only after trustworthy storage and one proven
   replay). Rejected for #203 itself: the whole point is that independent
   issues proceed in parallel, and the night proved the collision cost.
2. **Per-delivery git worktree.** Each delivery runs in its own
   `git worktree` (a directory per branch), so two checkouts never collide.
   The durable lease stays per-issue; the worktree name derives from the
   branch/attempt id. Chosen: this is the minimal change that satisfies the
   acceptance criteria without a new abstraction (rule 3 of the architecture
   skill: no port for one user — `git worktree` is the existing tool).
3. **Independent-by-file-set definition.** "Independent" is defined as
   non-overlapping file sets: two issues are parallel-eligible when the union
   of the files they name (from the issue body / a manifest) is disjoint, so
   they cannot rebase-conflict on the shared files that caused the night's
   churn. Chosen, as a *scheduler-side* eligibility check, not a new core
   service: the loop's selection consults the issue's stated files before
   letting a second delivery start.
4. **A new orchestration service** (a scheduler that tracks concurrent
   deliveries as first-class state). Rejected for the MVP: the spec and
   ADR-DEV-017 keep the modular monolith and one-run-at-a-time as the pilot's
   operating model; a full scheduler is #203's successor, not #203.

## Decision

Two independent issues may be delivered in parallel **iff** each runs in its
own git worktree (a directory per branch, derived from the branch name) and
their declared file sets do not overlap. The loop's selection keeps a second
issue waiting when the next eligible candidate shares a *declared* file with
an in-flight delivery; the durable per-issue lease is unchanged. The
shared-workspace assumption in `DeliveryRunner` (one `self.workspace`) is
replaced by a per-branch worktree the runner owns; the unfinished-work guard
and the rebase-not-force rule apply per worktree exactly as they do today. A
reproducible test runs two independent deliveries in parallel worktrees and
asserts both PRs are clean.

Independence is **declared, not guessed**: an issue names the file set it
will touch (an explicit "affects" statement or manifest), and the loop's
parallel-eligibility uses that declaration. The issue-body declaration is the
scheduler's input, so "independent" is a verifiable property of the board,
not a heuristic over what the engine happened to write. The convergent files
that serialise every delivery — CHANGELOG, specification, central CLI and
completion tables — are themselves made parallel-friendly (per-module or
generated, command-split), as the first proof of the pattern in dev-org's own
repository before any host project is asked to adopt it.

## Consequences

- Cheaper: two independent issues ship at once instead of serializing, and
  the night's operator hand-conflict-resolution becomes the rare overlap, not
  the routine.
- Costs: worktrees consume more disk (one checkout per active delivery);
  `_ensure_clean_workspace`, `_branch_for`, and the rebase path must be made
  worktree-aware; the delivery entry (cli.py) must pass a per-branch workspace
  instead of one fixed path; the trace/attempt identity (#193) already
  distinguishes runs, and the worktree must too.
- Forecloses: nothing that is not already deferred; a full concurrent
  scheduler remains the successor.
- Gets worse: the file-set independence check is only as good as the
  declaration — an engine can still touch files the issue did not name. The
  guard is best-effort (a collision still surfaces as a documented rebase
  blockage, never a silent overwrite), and the worktree isolation is the real
  protection; the declared file set only reduces how often a blockage
  happens. Making the convergent files parallel-friendly lowers the serial
  bottleneck further but does not remove it entirely.
- Must not be mistaken for a mandate: parallel delivery of *independent*
  issues is automatic; overlapping issues still wait, and the parallel-work
  skill's coordination rules (one temporary owner per shared contract) still
  apply.

## Related

#203 (this decision), #168/#ADR-DEV-016 (the durable lease), #173/#176 (the
delivery base and unfinished-work guard), #193 (per-attempt identity),
ADR-DEV-017 (deliveries scale only after storage and one proven replay),
ADR-DEV-018 (CLI per-command subparsers — the flag that selects a worktree
lives there), the parallel-work skill.
