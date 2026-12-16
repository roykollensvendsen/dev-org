# ADR-DEV-035: Complexity and file length may fall but never rise

How it is enforced: `tests/test_complexity_ratchet.py`.

## Status

Accepted. Decided on 2026-12-15 (t-GH-1022).

## Context

The linter already stops a function from getting too complex, but a delivery
can switch a limit off for one line, and nothing counts those. On 15 December
the code switched the complexity limits off 138 times (too many arguments 76,
too complex 23, too many branches 18, too many returns 12, too many
statements 9), and nothing limits a file's length: eighteen source files pass
800 lines, the biggest 6,580. Big files slow every delivery: an engine must
read them, most issues touch them, and two deliveries collide in them. The
owner asked for a ratchet, as in Claude Code: a measure that may fall but
never rise.

A "switched-off" complexity limit is a per-line code-comment naming one of
the five complexity rules: too many arguments `PLR0913`, too complex `C901`,
too many branches `PLR0912`, too many returns `PLR0911`, too many statements
`PLR0915` (`PLR0917`, the argument-count split, counts too). That is the per
line kind a delivery can slip in silently; a whole-file `per-file-ignore` in
`pyproject.toml` is a deliberate, coarse off-switch and is not part of the
measure.

## Options considered

- **Survey the switched-off limits and the long files, report them, and stop.
  ** Naming the problem does not prevent a delivery from adding the next
  suppressed limit or the next long file, so the rot resumes. **Rejected.**
- **Refuse a raise in either measure, and drop a file that grows past 800
  lines by testing against constants.** A constant cap would one day be raised
  by hand to excuse a long file, and it would give no floor: a file could be
  trimmed to make way and then grow back to the cap with nothing recorded.
  **Rejected.**
- **A recorded baseline that holds both numbers for every file, read by a
  test that refuses any rise and asks for the baseline to be lowered on any
  fall.** The measure may fall but must rise, the cap bites only a brand-new
  file over 800 lines, and a gain is locked in as the new floor by an edit to
  the record. This is the ratchet the owner asked for. **Chosen.**

## Decision

`tests/complexity-baseline.json` records, for every file under
`src/dev_org`, its line count and its number of switched-off complexity
limits (the per-line code-comments naming the five rules). A test in
`tests/test_complexity_ratchet.py` measures the live source the same way and
compares it to the record. A change that raises either number for any file is
refused and the failure names the file and both numbers; a brand-new file
over 800 lines is refused; when a change lowers a number, the test tells the
delivery to write the lower number into the record, so the gain is kept as
the new floor. A file removed from the source is dropped from the record the
same way. The source `src/dev_org` is the measure's scope, not the tests,
because the delivery engine reads the source and the supervisor's counts were
of the source.

## Consequences

- Every delivery is now measured against the floor and must either stay at or
  improve on it, so the trend the owner asked for is enforced mechanically
  rather than by review.
- A delivery that improves a number must edit the baseline file in the same
  change, a new small step for a delivery that wanted to reduce complexity or
  length.
- A brand-new file over 800 lines cannot be added even once; the existing
  eighteen long files are grandfathered by their recorded counts. Splitting
  those files is out of scope here and is its own work.
- The measure records what was true on the day it was made (`off` total 138,
  matching the supervisor's count), so it documents the starting point as well
  as policing it.

## Related

- The complexity ratchet replaces nothing; it adds a floor to the existing
  `[limits]` reading (t-GH-696) and the linter's own complexity rules.
- The baseline and its test live at `tests/complexity-baseline.json` and
  `tests/test_complexity_ratchet.py`.

## Amended 2026-12-15 (t-GH-1044)

The shared record `tests/complexity-baseline.json` is gone. Main does not
require a branch to be up to date before a merge, and every change that
shrank a file had to edit that one record, so on 15 December two pull
requests that each passed broke main together through it. The test now
compares each changed file under `src/dev_org` with the same file on the main
the branch started from (`git merge-base HEAD origin/main`). A rise is still
refused and named, a new file over 800 lines is still refused, and a fall
needs no edit: the next branch starts from it. Two pull requests can no longer
break each other through the ratchet, because neither touches a shared file
for it. A checkout with no main to compare with skips the test.
