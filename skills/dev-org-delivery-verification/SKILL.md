---
name: dev-org-delivery-verification
description: Verify a dev-org delivery before opening or merging its PR — the checks that catch a broken or half-finished delivery that lint alone misses. Use before opening any PR from a delivery worktree (loop-delivered or hand-built), when a delivery's CI is red, and when a delivery was aborted and its work preserved. Skip for a trivial doc-only change whose gates are already green.
last_reviewed: 2026-12-22 (who runs the full checks, issue #2995; pre-push gate in full; help-text drift 09.12; worktree-venv fallback and editor trap)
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

## While an engine works: only the affected tests

An engine (the coding agent writing a delivery's change) checks itself
while it works, but must run only the tests for the files you changed:
their own test files and tests that name the changed module, with lint and
type checks on those files; never the whole suite or `dev-org check`, which
dev-org runs after the engine stops, and CI runs again on the PR.
On 15.12 whole-suite runs, about five minutes each, took most of four
deliveries' time (issue #959). On a rented machine a run of the whole suite
or `dev-org check` is refused (issue #2995).

## The gate that catches what lint misses

**If you are an engine working on a delivery, do not run this gate.** dev-org
runs these full checks after the engine stops, not the engine while it works.
The list is for a person or a session with a hand-built PR, and for whoever
examines a delivery after its engine has stopped.

Run **all** of these before opening or updating such a PR, in the delivery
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
   a newly split command must have one in README. **When the delivery
   changes any command's printed output — help text, usage line, status
   format — the console blocks that document that command (in README.md and
   anywhere else the extractor walks) must be updated in the same delivery,
   or this test goes red.** The red is correct: a documented example is a
   promise to the reader. Observed live (2026-12-09, t-GH-397): a delivery
   reshaped the help texts, README still showed the old `dev-org log --help`
   block, and CI failed exactly here; the fix was a docs commit on the same
   branch, verified by this same test before pushing.

3b. **The pre-push gate must go green in full, and the final line is read.**
   `uv run ruff check src tests` is green only when ruff prints `All checks passed!`
   (or "Found 0 errors") — a "`N` fixable" suggestion line means one error is still
   open. Observed 2026-12-10: a branch was pushed twice with "1 fixable" on the
   table; CI's lint step failed in 35 s both times. Same for `ruff format --check`
   ("would be reformatted" for nothing must not print). When the worktree's own
   `.venv` cannot be created (disk full, tmpfs quota — check `df -h / /tmp` first),
   fall back to the rig's venv + `PYTHONPATH=src`: run ruff and pytest with the rig's
   binaries. Before pushing, fetch+rebase onto the remote branch: the watch rebases
   active PR branches onto new main, so a local branch falls behind in minutes.
   A manual `rebase --continue` on the headless rig must run with
   `GIT_EDITOR=true EDITOR=true VISUAL=true git -c core.hooksPath=/dev/null -c
   core.editor=true rebase --continue` — the installed `code --wait` editor otherwise
   never closes and the rebase hangs forever (09.12).
4. The full suite: `uv run python -m pytest -q`. A delivery is not verified
   by its own new tests alone; it must not break the other deliveries'
   tests (shared read paths, CI workflow files, board selection).
5. `uv run dev-org check` — the command a delivery runner invokes; CI proves
   it stays green.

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

## The skills this gate points to

- [dev-org-command-wiring](../dev-org-command-wiring/SKILL.md): when the
  delivery splits or moves a command, or adds a hook the core calls.
- [dev-org-delivery-repair](../dev-org-delivery-repair/SKILL.md): when CI is
  red, the merge is blocked, the PR opened half-finished, or the delivery
  was aborted and its work preserved.
