# Work protocol for parallel development

The protocol makes the rules in sections 4.2 and 6 of the [system specification](../../dev-org-specification.md) applicable in daily work. It applies to humans and agents. The specification is authoritative if the wording differs.

## Clarify the task

Before assignment the issue must have:

- a scoped result and observable acceptance criteria;
- affected components, folders, or contracts per the best-known mapping;
- explicit dependencies and an order where work must actually wait;
- a local verification method, relevant contract/integration checks, and any external test requirements;
- shared or scarce resources that must be reserved.

If a central interface is not yet decided, first create a small clarification task. Do not assign several implementers to each guess their own interface.

## Decompose epics and issues into slices

An issue is a deliverable unit, not a wish list. Before work starts, break
an epic (and any issue whose acceptance criteria cannot all land in one
delivery) into **slices**: small, independently deliverable issues that the
loop can pick one at a time. A slice is a single end-to-end change with:

- **One title that names one change** — "X" is a slice, "X and Y and Z" is
  an epic wearing an issue's clothes.
- **Two or three acceptance criteria**, each observable and testable. If an
  issue needs five criteria to feel complete, it is five slices.
- **An "Expected files" list** in the body — the files the delivery may
  touch, so the parallel scheduler can keep overlapping work apart (issue
  #259 reads this marker).
- **A link to the specification's acceptance case (A-ID)** where the slice
  pins a numbered acceptance test, so each slice has a measurable outcome
  in the evidence registry.

Why this shape: a delivery that hits its budget and becomes a draft
(`partial, needs:split`) is a signal the issue was too big, not a reason to
give it more time. The overnight loop turned every five-criteria issue
into a draft because the engine could not finish all of it in one budget;
split into slices, each part would have landed on its own. When a
`needs:split` delivery returns, decompose the issue into slices (this
section) rather than re-running it whole.

**Check completeness before splitting.** A `needs:split` draft is not
automatically an oversized issue. In the Dec 2→3 retrospective, #259 and
#262 both returned `partial, needs:split` and both were actually complete:
they needed a rebase and verification, not a split. Before decomposing,
read the draft against its acceptance criteria; if the work is complete,
finish it (rebase, verify per `dev-org-delivery-verification`, open the PR)
and split only what is genuinely unfinished. This is issue #328.

The slices are ordinary ready issues on the board, in dependency order;
one epic's slices share its "Part of epic #N" line so the epic stays
collectable.

Worked example — issue #259, "Only ready issues are picked":

- *The single issue had five criteria (ready label selection, a
  ready-check command, blocked-by dependencies, expected-files
  requirement, mass-labelling). It hit the delivery budget and became a
  draft.*
- Slices instead: (1) `ready`-label selection + blocked-by + expected-files
  gates in `core/board.py`; (2) `dev-org ready-check <n> --json` command;
  (3) add the `ready` label to every open non-claude-code issue. Each is
  one change with two or three criteria, its own expected files, and its
  own PR.

A slice that still returns `needs:split` after this decomposition should
be split again the same way — the boundary is wherever one delivery
budget cannot finish the criteria.

## Assign and limit concurrency

- Have one responsible per delivery and one temporary responsible for a contract changed across modules. It is not a permanent approval role.
- Distribute work by module responsibility and dependencies. Gather strongly coupled changes with one worker or in one coordinated delivery.
- Limit active work per module when several changes hit the same files, schema, or test state. Prioritize tasks that free blocked workers.
- Use a separate working copy or `git worktree` per concurrent delivery. The main checkout refuses a commit through a `pre-commit` hook (t-GH-260), so a delivery that lands outside a worktree is caught instead of silently reaching the checkout. Do not share writable test data or local working copies between parallel runs.
- Reserve physical benches, account/API quotas, and other scarce resources. Use simulators when they cover the same assumptions.

## Agree the contract before parallel implementation

When a public contract must change, designate the responsible for schema/calls, compatibility, failure types, ownership, and contract tests. Publish a small example or test double that consumers can develop against. Prefer compatible introduction: add new support, move consumers, and remove old support afterwards. If that is not possible, coordinate the delivery and test the whole combination before integration.

Do not create a new abstraction just to distribute work. Use existing ports; the MVP runs as a modular monolith with real isolation boundaries for untrusted execution.

## Integrate continuously

- Keep changes small and branches short. Integrate as soon as the acceptance criteria are met.
- Delete the branch after it is merged: locally in the working copy, and on the remote if GitHub has not already removed it. A merged branch left behind is dead weight that the next worker has to tell apart from live work.
- Run relevant component and contract checks early. Run the integration check on the actual combination to be merged; widen the test selection on unknown impact.
- Cancel stale builds and test jobs no consumer needs. Do not let the CI queue or a shared test resource fill with duplicates.
- On conflict, stop overlapping writing, choose one responsible for the merge, and update dependencies. Do not resolve a conflict by overwriting unknown work.
- Report what changed, which contracts are affected, which checks actually ran, the result, and any open blockages.

## Hold other merges back for a large rename

A pull request that renames or moves hundreds of files goes stale each time another one merges, and its full CI starts again. Label it `merge:hold-others`, and the merge pass arms no other pull request until it lands.

- **When to use it:** only for a change so wide that almost any other merge makes it stale, such as moving a whole folder of files. Never use it to get an ordinary pull request in first.
- **When to set it:** once the pull request is ready and its own fast checks pass, because everything else waits from then on:

  ```bash
  gh label create "merge:hold-others" --description "No other pull request is armed until this one lands." --force
  gh pr edit <number> --add-label "merge:hold-others"
  ```

- **When it ends:** by itself, when the pull request merges, when it closes, or two hours after the merge pass first saw the label. Take the label off to end it sooner. To hold for two more hours, take the label off, wait for one merge pass, and set it again.
- **What it does not stop:** a pull request that was already armed still merges, and so does one a person merges by hand. The labelled pull request passes the same gates as any other.
- **Two at once:** they take turns, and the two hours of the second start when its turn comes.

The trace says why each pull request waited (`merge.held_for_other`), and when the hold started and ended (`merge.hold_started`, `merge.hold_ended`).

## Find and remove bottlenecks

Follow at least:

- time from ready issue to start, and wait time on dependencies;
- active WIP per module and issues blocking others;
- merge conflicts, integration failures, and rework per contract/module;
- CI queue time, run time, reused/duplicated checks, and failure rate;
- wait time on scarce workers, test environments, and external quotas.

Use the measurements to reduce WIP, clarify ownership, or improve the relevant boundary/test. Do not increase the number of parallel workers before the observed bottleneck tolerates more work. The number of agents, commits, or open PRs is not in itself a measure of progress.

## Keep the skills current after each review

After each review round (operator-insight, follow-up, or a delivery retrospective), check the affected skills under `skills/`, update them with the concrete lessons, and mark the `last_reviewed` line (date + which review). A review whose lessons are only in the review log — not in the skill the next worker reads — has not closed the loop. This is issue #214.

A **delivery retrospective** counts as a review round for this rule: after a night of loop deliveries, a batch of manual rescues, or a hard integration, the same skill check runs — name the lessons the retrospective produced (a draft that was really complete, aborted-work residue, a merge artefact), put them in the affected skill, and mark `last_reviewed`. Process-improvement work of this kind is `prio:1`: it lowers the cost of every later delivery, so it is not a low-priority afterthought (issue #328).

## Trace problems to the source

When a delivery fails or a review finds a problem, the first question is where the root cause lives: code, protocol/skill, or specification. Classify it before fixing:

- **Specification cause** (the spec is ambiguous, incomplete, or contradicted by the implementation): change the specification in the same delivery — a normative update with an acceptance case, per `dev-org-doc-maintenance`. A code-only patch for a spec-level gap lets the next implementation repeat the mistake; the specification is the source and must stay buildable (#206).
- **Protocol/skill cause** (no rule said what to do): change the protocol or skill in the same delivery, and mark `last_reviewed` (#214).
- **Code cause** (the spec was correct, the implementation broke it): fix the code and note that the spec requirement was right, so no spec churn happens for a code bug.

## Never tear down the shared tmux server

The tmux server on the default socket (`/tmp/tmux-<uid>/`) is shared by every
process of one user — the operator's own tmux, claude-voice, and a live
delivery loop alike. dev-org's `tmux` command and its documented-command test
attach to it. When a test flakes because deliveries are in flight, the fix is
to isolate the test's server (`TMUX_TMPDIR` at the throwaway HOME), **never**
`tmux kill-server` / `pkill tmux` on the shared server: that destroys the
operator's working tmux outright. Observed live Dec 3 during delivery #255 —
a reach for `kill-server` to make `dev-org tmux --apply` green took down the
operator's sessions. This crosses into the work protocol because it is a
safety rule for the operator's environment, not just a test detail: it applies
to every worker that ships dev-org work (issue #330).

## Move into dev-org's tmux session

`dev-org attach` puts the one `devorg` session in order (it creates what is
missing and starts dead views) and then switches the calling client into it,
or attaches from outside. With an issue it shows that delivery's window,
opening one if none exists. It changes, moves and closes only what carries
dev-org's `@devorg` mark, so a session named `devorg` the operator made is the
operator's and is refused (exit 4); a machine without tmux 3.2 or newer is
refused too (exit 3). From a pipe or a file — where tmux cannot attach — it
says so:

```console
$ dev-org attach
error: there is no terminal to attach
  why:  attach needs a terminal tmux can attach
  next: run dev-org attach in a real terminal
```

One rule from the registry applies here: a delivery that adds or removes an acceptance test must update the backlog pilot statement in the same PR (#217). This discipline is issue #219.
