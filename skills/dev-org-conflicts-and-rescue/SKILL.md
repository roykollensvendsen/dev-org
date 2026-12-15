---
name: dev-org-conflicts-and-rescue
description: Resolve a conflicted dev-org pull request, or rescue a delivery that nearly made it, without writing the change again. Use when a pull request shows a conflict with main, when the loop passes over a pull request "with a rebase conflict", when a delivery's draft was closed as partial but its code may be sound, when a leftover devorg/ branch holds work for an open issue, and before closing any pull request that only needs fixing.
last_reviewed: 2026-12-14 (rescue of #726, #731 and #799; conflicts in #756 and #702)
---

# Conflicts and rescue: keep work that nearly made it

On 14 December most of the day's deliveries failed for reasons outside their
code: a shared test folder, an old branch that refused the push, a lost
checkout. Their work sat under `partial/` tags and leftover `devorg/`
branches while the loop paid to write it again. Three of them were rescued by
hand and merged within the hour. This is how, and when not to try.

The specification is authoritative: a failed draft stays open and the next
attempt fixes it (DEL-R12); splitting is the only reason to close one.

## First, sort the conflict

Rebase on main in a worktree of your own (`git worktree add`, never the
main checkout) and look at what conflicts. There are three kinds, and only
the first two are resolved by hand:

1. **A generated file.** The rule counts in `spec/README.md`, written by
   `scripts/spec_pages.py`. Never merge the lines. Take main's file, run the
   script again, and continue:
   `git show origin/main:spec/README.md > spec/README.md && python3 scripts/spec_pages.py --write`.
2. **Both sides added something.** Two new imports, two new fields, two new
   tests at the end of a file. Keep both, then run the formatter and the
   type checker; they catch a duplicate or a missing import at once.
3. **Code that main removed or renamed.** The branch calls a function that is
   gone (`mypy` says `Name ... is not defined`), or reads a format main no
   longer reads. Stop: no hand resolution keeps the change true. Abort the
   rebase, close the pull request with a comment naming the removed code and
   the commit that removed it, update the issue's criteria to the current
   format, and let the issue be delivered again from main. #702 is the
   example: it wrote `Blocked by` lines after main had moved to `Depends on`.

Also check, whatever the conflict:

- **A decision record number** (`decisions/ADR-DEV-NNN-…`) already taken on
  main. Renumber to the next free one, and fix every link to it.
- **A hand edit to `CHANGELOG.md`.** The project forbids it
  (`scripts/changelog.py --check`). Take it out with a commit of its own:
  `git checkout origin/main -- CHANGELOG.md`.

## Rescuing a partial delivery

1. Find the work: the newest `partial/GH-<issue>/<time>` tag, or the issue's
   leftover `devorg/<issue>-…` branch. Skip an issue that is closed, and a
   branch whose only commit is "Keep unfinished work": the engine ran out of
   time, so the change is not finished.
2. Check it still applies: `git merge-tree --write-tree origin/main <ref>`.
   A conflict of the third kind above ends the rescue.
3. In a worktree from main, cherry-pick the work: `git cherry-pick <base>..<ref>`
   with `<base>` from `git merge-base origin/main <ref>`.
4. Run every gate **with the settings a delivery uses**, or a fault that
   only shows inside a delivery stays hidden: `DEVORG_STATE_DIR` and
   `DEVORG_CONFIG_DIR` set to a scratch folder, and `TMPDIR` out of a full
   `/tmp`. Then `ruff`, `mypy` and the whole suite in parallel
   (`pytest -n 5`). Fix only what the gates name; a one-line type fix is a
   rescue, a redesign is not.
5. Never force-push over a branch the loop has pushed since. Push the rescue
   to a branch of its own (`rescue/<issue>`) and open one pull request per
   issue, ending with `Closes #<issue>` and saying which draft or branch it
   rescues and how it was checked.
6. Ask GitHub to merge it the moment it is green, in the same step:
   `gh pr merge <n> --auto --rebase --delete-branch`. Close the draft it
   replaces at once, pointing to it. Do not leave a green rescue waiting
   for your next look: on 15 December three green rescues sat for up to an
   hour while the supervisor did other work. Skip this only for a change to
   continuous integration itself, which waits for the owner.

## What dev-org should do itself

Each rescue is a lesson, not only a repair. Write in the issue or pull
request what dev-org should have done, and make it a criterion or a test.
The open ones from 14 December: #863 (a failed draft stays open and the
retry fixes it), #868 (dev-org resolves the conflicts that need no
judgement), #851 (every delivery that ends without a pull request says why).
