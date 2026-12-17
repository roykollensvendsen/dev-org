---
name: dev-org-delivery-repair
description: Bring a dev-org delivery to merge when its CI is red, its merge is blocked, its PR opened half-finished, or it was aborted with its work preserved. Use after dev-org-delivery-verification shows a failure, or when a delivery's PR sits red with no session left to fix it.
last_reviewed: 2026-12-17 (split out of dev-org-delivery-verification, issue #1461)
---

# Repair a delivery that is red, blocked, half-finished, or aborted

The gate itself is [dev-org-delivery-verification](../dev-org-delivery-verification/SKILL.md);
a conflict with main is sorted with [dev-org-conflicts-and-rescue](../dev-org-conflicts-and-rescue/SKILL.md).

## When CI is red or the merge is blocked

- **Run the gates with the exact CI invocation.** `uv run pytest -q`, not
  `python -m pytest`: the two differ in sys.path (`python -m` adds the
  working directory; the console script does not), so a test can pass
  locally and fail in CI. An editable install masks import errors that a
  fresh CI install surfaces — `import tests...` worked locally and failed
  in CI on 2026-12-05. Make cross-test imports robust with
  `pythonpath = ["."]` in `pyproject.toml` instead of relying on how
  pytest was started.
- Read the failed CI run's log (`gh run view <id> --log-failed`) before
  touching anything: distinguish a real failure from the known transient
  infra flakes (a `Failed to spawn: ruff` from a `--locked` sync without
  `--all-extras`; a `jwt:expired` GitHub token; a queue that never starts a
  run). A transient flake is re-run; a real failure is fixed.
- `merge=DIRTY`/`BEHIND` means the branch needs a rebase on `origin/main`,
  not a new commit: rebase, verify again, force-push with lease.
- A conflict after a rebase is a signal to read **both** sides: a "keep
  both" CHANGELOG merge is mechanical, but a module both deliveries rewrote
  from scratch (flow.py by #258 and #265) needs a real merge of the two
  implementations, never a blind "ours/theirs" that drops one behaviour.
- **Never tear down the shared tmux server for a green test.** `dev-org tmux`
  talks to the tmux server on the user's default socket, which is shared by
  every process of the same user — including the operator's own tmux and a
  live delivery loop. When a documented-command test fails because deliveries
  are in flight, the fix is to isolate the test's server (`TMUX_TMPDIR`
  pointed at the throwaway HOME), never `tmux kill-server` / `pkill tmux`.
  Observed Dec 3: reaching for `kill-server` destroyed the operator's working
  tmux outright. dev-org and claude-voice run inside tmux; the shared server
  is the operator's workspace, not disposable test state (issue #330).
- When a merge tool glues two lines together (a `# noqa` comment and `self,`
  on one line, or `return 0` appended to a `print`), the file parses but
  misbehaves subtly. After any manual conflict resolution, grep for
  `<<<<<<<`/`>>>>>>>` markers, then run the linter — it catches the glued
  lines (F821 undefined name, RET503 missing return) that git's merge does
  not.

## Completing a delivery whose PR opened half-finished

The built product ends a delivery when the pull request opens, so a PR can
arrive with failing gates and no one left to fix it: the loop will not
re-pick an issue with an open PR, and the engine session is over. Observed
2026-12-05: a delivery opened with 37 lint and 7 type errors, all checks
red, sitting as a draft labelled `partial, needs:split`. Bringing it to
merge is hand work. Checklist:

1. **Run the gates the CI runs, in the delivery's worktree, first**: `ruff
   check .`, `ruff format --check .`, `mypy src`, and the full `pytest`
   suite. The failures are the to-do list; fix them in order — lint first
   (auto-fixes, then manual), then the type errors (usually reused locals
   and annotation-only imports). Never paper over a failing test.
2. **Environment discipline**: run everything with `env -u OPENAI_API_KEY`.
   A foreign ambient key makes engine sessions fail with a misleading
   "requires more credits" error and produced false diagnostics all one
   night; the project's engine key belongs in the settings (issue #436),
   never in the ambient environment.
3. **When every check passes**: take the PR out of draft and remove
   `partial` and `needs:split` in the same step (GIT-R20), then rebase onto
   the newest main. A rebase conflict in the spec README counts block is
   resolved by regenerating, never by hand-folding:
   `python3 scripts/spec_pages.py --write`.
4. **After the merge**: close the issue the PR served and tick the checked
   criteria, or the loop re-picks it — an issue whose PR merged stays
   `ready` and would be delivered again (seen on #434 the same day). The
   merge itself stays the operator's for a protected class (OD-GIT-2).
5. **The rig side**: exactly one watch and one loop per rig. Old
   automations outlive their sessions and resurrect stale checkouts whose
   old selection picks non-ready issues; dedup, and retire an automation
   when its rig moves.

## When the delivery was aborted and work preserved

A delivery killed mid-run leaves its implementation uncommitted on the
branch. Before it can be retried or opened:

- Preserve the work first (commit it on the branch, or stash it to a rescue
  file) — never delete it; it is often the real delivery (a 278-line
  `merge_keeper.py`, a 325-line `scheduler.py`).
- Then decide: finish the preserved work (fix lint, add missing wiring, run
  the verification gate), or let a fresh delivery rewrite it. Do not silently
  discard preserved work to make a guard pass.
- Squash the preserved commits into one clean delivery commit with a real
  subject before opening the PR; a "chore: Preserve aborted work" subject
  is not a delivery.
