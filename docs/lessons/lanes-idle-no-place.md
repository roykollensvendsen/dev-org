---
id: lanes-idle-no-place
date: 2026-12-16
found_by: loop
category: stall-between-rules
cost: unknown; 36 picks found no place to run from 16 to 18 Dec
issues: [1170, 1394, 1479, 1563]
fixed_by: []
---

## What happened

Lanes stood idle because a pick found no place to run the attempt, and no
rule covered what to do then. 31 such picks were counted on 16 Dec alone.

## How it was found

The loop's flow check filed "Lesson: lanes idle: N picks found no place".

## What it cost

Idle lanes while work waited; the minutes were not recorded.

## What changed

The lesson issues were closed by deliveries on the places rule (a
broken stall rule now files one prio:1 lesson, issue #1678).

## Did it work

Mostly: the count fell from 31 on 16 Dec to 1 on 18 Dec (issue #1563).

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1170,
https://github.com/roykollensvendsen/dev-org/issues/1563
