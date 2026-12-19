---
id: stall-filed-by-hand
date: 2026-12-18
found_by: supervisor
category: stall-between-rules
cost: unknown
issues: [1149, 1678]
fixed_by: [1683]
---

## What happened

A merge-side stall or a fall in the merge rate was diagnosed and filed by
hand, because nothing turned it into a lesson issue.

## How it was found

The supervisor filed the cause by hand on 16 Dec (issue #1149) and again
for a broken stall rule (issue #1678).

## What it cost

Supervisor time for every stall.

## What changed

Issue #1149 made a merge-rate fall file its own lessons; PR #1683 made a
broken stall rule file one prio:1 lesson issue.

## Did it work

Yes for the merge rate: every "Lesson:" issue above was filed by the loop.
