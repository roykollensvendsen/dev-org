---
id: ready-pr-picked-again
date: 2026-12-16
found_by: loop
category: merge-flow
cost: unknown; at least six attempts repeated work already in a ready pull request
issues: [1173, 1489, 1648, 1770, 1783, 1841, 1771]
fixed_by: []
---

## What happened

The loop picked an issue again although a pull request for it was already
ready (issue #779, issue #282, issue #1550 among them), so a lane redid
work that only needed merging.

## How it was found

The loop's flow check filed "Lesson: issue #N picked again with a ready PR".
A merge-rate diagnosis found the same cause (issue #1771).

## What it cost

One lane attempt per re-pick, and a second pull request to tell apart from
the first.

## What changed

The lesson issues were closed by deliveries on the picking rule; the issues
name no single fix.

## Did it work

Not fully: issue #1841 on 19 Dec reports the same failure again.

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1173,
https://github.com/roykollensvendsen/dev-org/issues/1771
