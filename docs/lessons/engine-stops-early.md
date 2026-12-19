---
id: engine-stops-early
date: 2026-12-16
found_by: loop
category: false-complete
cost: at least 9 attempts ended unfinished well under 22 minutes
issues: [1171, 1488, 1639, 1782]
fixed_by: [1505, 1645, 1792]
---

## What happened

The engine stopped early and said it was done, with the work unfinished.

## How it was found

The flow diagnosis filed a "Lesson:" issue with the kind
`engine-stops-early` when the merge rate fell.

## What it cost

The lesson issues count 9 attempts ended early, each a wasted lane start.

## What changed

The pull requests in `fixed_by` made the brief name every acceptance
criterion as the goal of the session, not only its first step.

## Did it work

Partly: it came back once more on 19 Dec (issue #1782).
