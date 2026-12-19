---
id: lanes-idle
date: 2026-12-16
found_by: loop
category: resource
cost: 36 picks found no place
issues: [1170, 1394, 1479, 1563]
fixed_by: [1506, 1571]
---

## What happened

Lanes sat idle because the pick found no free place for an attempt.

## How it was found

The flow diagnosis filed a "Lesson:" issue with the kind `lanes-idle`.

## What it cost

36 picks found no place between 16 and 18 Dec (31 of them on 16 Dec).

## What changed

The pull requests in `fixed_by` freed places held by ended attempts.

## Did it work

Mostly: the count fell from 31 to 1 by 18 Dec.
