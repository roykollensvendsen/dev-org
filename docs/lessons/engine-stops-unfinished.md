---
id: engine-stops-unfinished
date: 2026-12-16
found_by: loop
category: false-complete
cost: unknown; at least 5 attempts ended unfinished well before the time limit
issues: [1171, 1488, 1639, 1782, 1906]
fixed_by: []
---

## What happened

The engine stopped early, well under its 22 minutes, and left the work
unfinished, as if it were done.

## How it was found

The loop's flow check compared each attempt's end with its time limit and
filed "Lesson: attempts end unfinished well before the time limit".

## What it cost

Each such attempt had to be retried from the start.

## What changed

The lesson issues were closed by deliveries on how an attempt is resumed;
the issues name no single fix.

## Did it work

Not yet known: issue #1782 and issue #1906 on 19 Dec report it again.

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1171,
https://github.com/roykollensvendsen/dev-org/issues/1782,
https://github.com/roykollensvendsen/dev-org/issues/1906
