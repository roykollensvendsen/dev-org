---
id: work-already-on-main
date: 2026-12-19
found_by: supervisor
category: stall-between-rules
cost: about 123 lane minutes in two hours, 8 attempts
issues: [1550, 1586, 1771, 1801]
fixed_by: []
---

## What happened

Issue #1550 and issue #1586 duplicated issue #1637 and issue #1652, whose
work was already on main. Each attempt made an empty branch, and GitHub
refused the pull request with "No commits between main and ...". The loop
picked both issues again and again, and every restart cleared its memory
of them.

## How it was found

The merge rate fell to 2.0 an hour. The flow diagnosis by hand, issue #1771,
read the trace and found the refusal. The automatic diagnosis had filed it
as `ran-out-of-time` (issue #1757, issue #1769), which was wrong.

## What it cost

8 attempts and about 123 lane minutes in one two-hour window, about a third
of the lane time, plus 10 and 8 earlier attempts on the same issues.

## What changed

The supervisor closed both issues as duplicates on 19 Dec
([comment](https://github.com/roykollensvendsen/dev-org/issues/1771#issuecomment-7862405400)),
and filed issue #1801 so that an empty branch ends as "already on main".

## Did it work

Not yet known: issue #1801 has no merged pull request when this was written.
