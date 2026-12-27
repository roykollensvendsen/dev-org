# The first project start: the trial note

Issue #4400, part of epic #4310. The epic's first "Done when" line asks for one
real, small project of the owner's to go from an idea to a delivered first
epic with the tools built in issues #4311, #4320, #4339 and #4379. This note
records that trial: what the owner chose, how many questions were asked,
which pull requests delivered the first epic, and every step that still had
to be done by hand.

## Status

| Part | State on 27.12 |
| --- | --- |
| Rehearsal of the tools on a sample project | Done, recorded below |
| The owner chooses the project | Waiting for the owner |
| Conversation, specification and epics on the project's board | Not started |
| First epic delivered by the loop | Not started |

The trial itself needs the owner in a conversation, so an unattended delivery
cannot run it. What it could do was rehearse every command the skill names on
a small sample specification, so that the owner's trial does not stop on a
tool that cannot read the skill's own form. That rehearsal found four gaps,
each filed below. Issue #4400 stays open until the owner's trial fills in the
empty parts of this note.

## The owner's project

- **Project:** not yet chosen. The design proposes a real, small one the owner
  wants for themselves (`docs/design/project-start.md`, open question 2).
- **Repository and board:** not yet made. The owner creates the repository and
  `dev-org init --hub` fills it (open question 5).
- **Questions asked back:** not yet counted. Count every message to the owner
  that ends in a question, from the first topic to the written approval of the
  specification, and write the number here. Count separately the questions in
  the specification's hole search (step 4.2 of the skill), at most five.

## The first epic's pull requests

None yet. For each child issue of the first epic, write one line:
`issue #N, closed by PR #M (merged DD.MM)`. A child closed by hand rather than
by the loop counts as a manual step below.

## The rehearsal, 27.12

A sample project, the tool shed from `docs/design/project-start.md`, written
in the form the skill gives: two requirements with one example each, one
limit, and two epics naming them. The commands were run against a file-based
board (`--repo local:<dir>`), in the order of the skill's steps 4 and 5.

| Command | What it should do | What it did |
| --- | --- | --- |
| `dev-org spec-check --file spec/README.md` | No holes | No holes once each example was written `E1 (R1)`; the skill never shows that link form |
| `dev-org epics-file --dry-run epics.md` | Show both epics and what they cover | Showed one epic named "Epics", covering nothing |
| `dev-org epics-file --spec spec/README.md --yes epics.md` | File both epics | Skipped both: no requirement number it could read |
| The same, with numbers written `SHED-R1` | File both epics | Filed both; but now `spec-check` refuses the specification |
| `dev-org coverage --spec ...` | List uncovered requirements and limits | Counted the example links as extra requirements, and ignored the limit |
| `dev-org project requirements --spec ...` | Fail when a requirement is not covered | Passed on a specification in which it read no requirement at all |

## Manual steps still needed

Each gap is a step the owner or a session would have had to do by hand. Each
is filed under epic #4310.

1. **Rewriting requirement numbers between two tools.** `spec-check` reads
   only `R1`, `epics-file --spec` reads only `SHED-R1`, so no specification
   passes both. Filed as issue #4973.
2. **Ignoring the first look.** The dry run reads a different epic layout from
   the filing, so the owner's last look before the yes is wrong. Filed as
   issue #4974.
3. **Checking coverage by eye.** `dev-org project requirements` passes when it
   finds no requirement, so its yes cannot be trusted. Filed as issue #4975.
4. **Checking limits by eye.** `dev-org coverage` ignores limits and counts
   example links as requirements. Filed as issue #4976.

Steps the design gives to the owner on purpose are not gaps and are not
filed: creating the repository, approving the specification in writing, and
marking the first epic's issues ready. Gaps the owner's trial finds are added
to this list, each with its issue, in the pull request that records the trial.
