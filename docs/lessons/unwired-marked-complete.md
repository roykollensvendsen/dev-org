---
id: unwired-marked-complete
date: 2026-12-19
found_by: supervisor
category: false-complete
cost: unknown
issues: [1729, 1738]
fixed_by: []
---

## What happened

PR #1734 for issue #1729 said "complete, 3 of 3 criteria met", while its
own intent said nothing called the new code yet. Each criterion was ticked
because a unit test of the new module passed. Merging it would have closed
issue #1729 with no delivery on a second machine. PR #1740 and PR #1795
had the same shape.

## How it was found

The supervisor read the pull request body and changed it by hand to
"Refs #1729", so the issue stayed open (issue #1738).

## What it cost

No lane time was lost, but an issue would have closed with its behaviour
missing.

## What changed

Issue #1738 makes a new source file that only tests import turn the status
`partial`. Delivery reports now name code that is not yet wired in.

## Did it work

Not yet known: issue #1738 is still open when this was written.
