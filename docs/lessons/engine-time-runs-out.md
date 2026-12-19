---
id: engine-time-runs-out
date: 2026-12-16
found_by: loop
category: resource
cost: unknown; at least 26 attempts ran to the engine's time limit from 16 to 19 Dec
issues: [1172, 1393, 1478, 1539, 1570, 1583, 1619, 1644, 1723, 1757, 1769, 1781, 1810, 1840, 1877, 1885, 1901, 1920]
fixed_by: []
---

## What happened

Attempts kept running until the engine's time limit cut them off, so their
work never reached a pull request. The same lesson was filed again almost
every day, under two titles: "N attempts ran to the engine's time" and
"attempts run out of their time".

## How it was found

The loop's flow check counted the attempts that ended at the time limit and
filed a "Lesson:" issue on its own (issue #1149, issue #1500).

## What it cost

Each attempt held a lane for the whole time limit and produced nothing.
The issues count 26 such attempts; the lane minutes were not recorded.

## What changed

Each lesson issue was closed by a delivery that worked on it; the issues
themselves name no single fix, so `fixed_by` is empty.

## Did it work

No: issue #1877 on 19 Dec still counts 3 attempts that ran to the time,
issue #1885 later that day counts 2 more, issue #1901 one more, and
issue #1920 three more, all on issue #1833.

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1172,
https://github.com/roykollensvendsen/dev-org/issues/1877,
https://github.com/roykollensvendsen/dev-org/issues/1885,
https://github.com/roykollensvendsen/dev-org/issues/1901,
https://github.com/roykollensvendsen/dev-org/issues/1920
