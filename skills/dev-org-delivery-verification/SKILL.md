---
name: dev-org-delivery-verification
description: Verify a dev-org delivery before opening or merging its PR — the checks that catch a broken or half-finished delivery that lint alone misses. Use before opening any PR from a delivery worktree (loop-delivered or hand-built), when a delivery's CI is red, and when a delivery was aborted and its work preserved. Skip for a trivial doc-only change whose gates are already green.
last_reviewed: 2026-12-03 (delivery retrospective: draft-completeness, conflict-glue, and never-touch-the-shared-tmux lessons)
---

# Verify a dev-org delivery before it opens or merges

Lint green does not mean the delivery works. Observed live (overnight loop,
Dec 2→3): a delivery passed `ruff check`, `ruff format --check`, and `mypy`
but `dev-org flow` crashed with `KeyError: 'flow'` — the cli.py split had
dropped the command entirely, and only the documented-command test caught
it. Another delivery's tests imported `parallel_eligible` from `board.py`
which did not exist: the tests were written but the implementation was in a
different, aborted delivery. Lint is necessary, never sufficient.

The system specification and work protocol are authoritative; this skill is
the verification checklist.

## The gate that catches what lint misses

Run **all** of these before opening or updating a PR, in the delivery
worktree with its own `.venv` synced (`uv sync --locked --all-extras`):

1. `uv run ruff check src tests` and `uv run ruff format --check src tests`
   (format matters: the repo gates on it).
2. `uv run mypy src`.
3. `uv run python -m pytest tests/test_documented_commands.py` — this is the
   one that proves the CLI still *runs*. It executes every ```` ```console ````
   block in the docs and compares the actual output. A command dropped from
   the parser, a handler table missing an entry, or a `COMMAND_HELP`
   key missing shows up here as `KeyError` or a mismatched line, even when
   every linter is green. `test_every_verb_the_command_has_appears_in_a_worked_example`
   fails when a command in `COMMANDS` has no documented, runnable example —
   a newly split command must have one in README.
4. The full suite: `uv run python -m pytest -q`. A delivery is not verified
   by its own new tests alone; it must not break the other deliveries'
   tests (shared read paths, CI workflow files, board selection).
5. `uv run dev-org check` — the command a delivery runner invokes; CI proves
   it stays green.

## Structure checks for a command split

When a delivery splits or moves commands (the cli.py split, #267), verify
the command is wired everywhere it was before, not just where the split
happened:

- `COMMANDS` in cli.py lists the verb.
- `_HANDLER` maps the verb to its module function (`_flow.flow`, not a name
  that no longer exists).
- `COMMAND_HELP` / `COMMAND_OPTIONS` in completion.py have the entry (a
  missing help key is a runtime `KeyError` at parser build).
- The historical `dev_org.cli` entry point is kept for callers and tests
  (`flow = _flow.flow`).
- A `tests/test_<command>.py` exists and passes; if the delivery removed an
  existing test file, the behaviour it pinned is covered elsewhere.
- The command works live: run it once (`dev-org flow`, `dev-org flow --json`)
  and read the output, including the durable-log-unreachable fallback.

## When a draft or needs:split delivery returns, check completeness first

A `partial, needs:split` delivery is not necessarily too big. Observed twice
in one retrospective (Dec 2→3): #259 and #262 both came back as drafts and
were both actually **complete** — the readiness gates and risk classifier
were implemented and tested; they only needed a rebase, a few wiring fixes,
and verification, then merged as-is. Splitting them would have divided
already-delivered work.

So before splitting a returned delivery, verify it against this checklist.
A draft that passes the gates and the full suite is a finished delivery
that was mislabelled: clear the draft and merge it. Only a draft that fails
a real acceptance criterion (not just lint) is a candidate for slicing.
This is the first question `dev-org split` (once automated) must ask.

## When CI is red or the merge is blocked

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

## When the delivery was aborted and work preserved

A delivery killed mid-run leaves its implementation uncommitted on the
branch. Before it can be retried or opened:

- Preserve the work first (commit it on the branch, or stash it to a rescue
  file) — never delete it; it is often the real delivery (a 278-line
  `merge_keeper.py`, a 325-line `scheduler.py`).
- Then decide: finish the preserved work (fix lint, add missing wiring, run
  this checklist), or let a fresh delivery rewrite it. Do not silently
  discard preserved work to make a guard pass.
- Squash the preserved commits into one clean delivery commit with a real
  subject before opening the PR; a "chore: Preserve aborted work" subject
  is not a delivery.
