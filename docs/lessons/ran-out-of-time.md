---
id: ran-out-of-time
date: 2026-12-16
found_by: loop
category: engine
cost: at least 25 attempts ran to the engine's time limit
issues: [1172, 1393, 1478, 1539, 1570, 1583, 1619, 1644, 1723, 1757, 1769, 1781, 1810, 1840]
fixed_by: [1501, 1546, 1574, 1584, 1626, 1653, 1726, 1760, 1776, 1787]
---

## What happened

Attempts kept running until the engine's time limit and ended with no
delivery, often several times on the same issue (issue #1512, issue #1668,
issue #1586).

## How it was found

The flow diagnosis saw the merge rate fall and filed a "Lesson:" issue
with the kind `ran-out-of-time` each time.

## What it cost

The lesson issues count 25 attempts to the limit between 16 and 19 Dec,
each one a lane's full time budget. Issue #1840 alone names four, of up to
31 minutes against a 22-minute budget.

## What changed

Each pull request in `fixed_by` split a too-large issue or gave the attempt
a shorter, sharper brief.

## Did it work

Not yet: the same kind came back on 19 Dec (issue #1769, issue #1781, issue #1840).
