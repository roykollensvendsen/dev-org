---
name: dev-org-delivery-verification
description: Verify a dev-org delivery before opening or merging its PR — the checks that catch a broken or half-finished delivery that lint alone misses. Use before opening any PR from a delivery worktree (loop-delivered or hand-built), when a delivery's CI is red, and when a delivery was aborted and its work preserved. Skip for a trivial doc-only change whose gates are already green.
last_reviewed: 2026-12-10 (pre-push gate in full; help-text drift 09.12; worktree-venv fallback and editor trap)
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
deliveries' time (issue #959). The full gate below is for the delivery as a
whole, after the engine stops, or for a hand-built PR.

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

## A new hook needs a caller in the running program

A step the core calls through a hook or port does nothing until the running
program hands it one. Issue #1224 merged an idle-lane groom step that no
caller ever set, so the live loop never groomed (issue #1243). For every new
hook, port, or `None`-defaulted callable the core calls, search for a caller
outside `core/` and outside the tests:

```sh
grep -rn "<hook_name>" src/dev_org --include='*.py' | grep -v '^src/dev_org/core/'
```

The search must show the command or factory that supplies the hook (for the
loop, `src/dev_org/commands/work.py`). A hit only in `core/` or `tests/` means
the delivery is not done. Add a test that starts the program the way the
command line does, with stand-ins, and shows the hook running
(`tests/test_idle_groom_wired.py` is the pattern).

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
  this checklist), or let a fresh delivery rewrite it. Do not silently
  discard preserved work to make a guard pass.
- Squash the preserved commits into one clean delivery commit with a real
  subject before opening the PR; a "chore: Preserve aborted work" subject
  is not a delivery.
