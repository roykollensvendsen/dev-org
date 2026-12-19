---
id: first-part-closes-issue
date: 2026-12-19
found_by: supervisor
category: false-complete
cost: unknown; issue #1729 was closed and reopened twice in one night
issues: [1729, 1738]
fixed_by: []
---

## What happened

Two pull requests for issue #1729 each delivered only a first part. PR #1734
added settings that nothing called yet, and PR #1740 added one commit line
but reported "3 of 3 criteria met" and closed the issue.

## How it was found

The supervisor read the pull requests against the criteria on 19 Dec at
00.57 and 01.25, changed the first body to `Refs`, and reopened the issue
after the second.

## What it cost

The issue looked finished while no delivery ran on the second machine.
The lane time spent was not recorded.

## What changed

Issue #1738 asks that a delivery whose new code is not wired in is never
reported complete.

## Did it work

Not yet known: the delivery for issue #1738 was still in work when this
lesson was written.

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1729#issuecomment-7856706325,
https://github.com/roykollensvendsen/dev-org/issues/1729#issuecomment-7857240371,
https://github.com/roykollensvendsen/dev-org/issues/1738
