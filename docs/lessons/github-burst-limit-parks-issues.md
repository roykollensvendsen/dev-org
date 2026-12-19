---
id: github-burst-limit-parks-issues
date: 2026-12-18
found_by: supervisor
category: resource
cost: both lanes idle at 14.35 on 19 Dec; 15 issues parked for a human between 10.27 and 14.18 Oslo time
issues: [1586, 1668, 1822]
fixed_by: []
---

## What happened

GitHub's burst limit answered three reads of a pull request with 403. The
loop took each 403 as an unreadable pull request and parked the issue with
`needs:human`, although the hourly rate limits had plenty left.

## How it was found

The supervisor read the parked issues and saw the same cause on each: on
18 Dec on issue #1668 and issue #1586, and on 19 Dec at scale on issue
#1822, where 15 issues were parked in four hours.

## What it cost

At 14.35 Oslo time on 19 Dec both lanes stood idle with no eligible issue.
The supervisor removed the label from all 15 issues by hand.

## What changed

Issue #1822 asks that an unreadable pull request never parks its issue for
a human; it was given the first place in the queue.

## Did it work

Not yet known: the fix was still open when this lesson was written.

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1822#issuecomment-7868072843,
https://github.com/roykollensvendsen/dev-org/issues/1668,
https://github.com/roykollensvendsen/dev-org/issues/1586
