---
id: repicked-with-ready-pr
date: 2026-12-16
found_by: loop
category: merge-flow
cost: unknown
issues: [1173, 1489, 1648, 1770, 1783]
fixed_by: [1507, 1655, 1777, 1794]
---

## What happened

The loop picked an issue again although a ready pull request for it was
already open (issue #779, issue #282, issue #1550).

## How it was found

The flow diagnosis filed a "Lesson:" issue with the kind
`repicked-with-ready-pr`.

## What it cost

Lane time spent on work already done, and the ready pull request stayed
unmerged.

## What changed

The pull requests in `fixed_by` made the pick skip an issue with a ready
pull request.

## Did it work

Not fully: issue #1550 was picked again three times (issue #1648,
issue #1770, issue #1783).
