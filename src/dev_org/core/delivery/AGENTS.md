# The delivery runner

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

The delivery runner carries one live delivery from a real issue on the board
to a real pull request: it runs an engine in a working copy, checks the
commits, and opens the pull request. The module map
([docs/design/module-map.md](../../../../docs/design/module-map.md)) moves one
responsibility at a time out of `__init__.py` into a small file of its own.

## What is here

- `__init__.py`: the runner itself, still large; it only shrinks.
- `messages.py`: the rules for a message's text: trailers (GIT-R7), faults (GIT-R3).
- `history_rewrite.py`: rewriting the branch's commits with git: the changelog
  expunge (GIT-R25), the trailer pass and the hand-back of a refused message.
- `pr_body.py`, `pr_review.py`, `self_review.py`, `self_review_step.py`, `open_pr.py`, `closing_report.py`: the body, its review, the code's self-review, opening, the last message.
- `claim.py`, `git_auth.py`, `publish_check.py`: the claim, Git sign-in and push check.
- `engine_report.py`, `session_model.py`, `unwired.py`, `file_drift.py`,
  `errors.py`: reading what the engine reports and what it left out.
- `checks.py`, `check_tests.py`, `local_tests.py`, `late_checks.py`, `check_load.py`:
  the local checks, their tests, time, late skips, machine load.
- `scratch.py`: the scratch space: measuring its disk and /tmp, the doctor's
  warning, the loop's pause reason, and cleaning up after a dead attempt.
- `pytest_slots.py`: how full /tmp's file slots are; which test runs are finished.
- `workspace.py`: removing a closed issue's worktree, its loose work kept
  under a `partial/GH-N/<time>` tag, the nightly sweep (`work.swept`), and
  the runner's own worktree and branch steps (`WorkspaceStepsMixin`).
- `git_steps.py`: the runner's push, head, partial tag, leftover processes
  and its `git` helpers (`GitStepsMixin`).
- `attempt_steps.py`: the steps one attempt calls in order: session usage, engine
  error, engine report, criterion evidence and the split mark (`AttemptStepsMixin`).
- `attempt.py`: one attempt itself, from the engine's run to the opened
  pull request, and the partial release it ends with (`AttemptMixin`).
- `fix_proof.py`: whether a bug fix's new tests fail on the code before the fix.
- `stopped_note.py`: the `stopped` note after the last failure (BOARD-R23).
- `on_main.py`: a branch with nothing ahead of main after the rebase asks for
  no pull request: its issue closes, naming the merged one, on proof the work
  is on main (own commits or the engine's word); else the attempt fails.
- `merge_event.py`: the `pr.merged` record a merge leaves, the delivery's
  author identity, and the mandate text a review asking for changes adds.

## What it may use

The modules listed under `uses` in `module.toml`, and the engine only through
its contract `dev_org.agents:engine@1`, never a concrete adapter (ADR-DEV-012).

## Rules

- New code goes in a new small file that `__init__.py` imports; the runner
  never grows (tests/test_complexity_ratchet.py).
- A moved name is imported from its new file, never left behind as a copy.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../skills/dev-org-delivery-verification/SKILL.md)
- [dev-org-conflicts-and-rescue](../../../../skills/dev-org-conflicts-and-rescue/SKILL.md)
