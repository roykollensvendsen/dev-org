---
id: rule-refuses-own-branch
date: 2026-12-19
found_by: supervisor
category: quality
cost: about 51 lane minutes in two hours, 9 attempts in all
issues: [1738, 1771]
fixed_by: []
---

## What happened

Issue #1738 added a phrase rule to the pull request body check. Any body
that described the delivery or quoted the issue's title held the phrase,
so the new rule on the branch refused the body of the branch that added it.
No retry could pass.

## How it was found

The flow diagnosis by hand, issue #1771 (cause B), read the six refusals in
the trace. The automatic diagnosis had filed the streak as
`ran-out-of-time` (issue #1757).

## What it cost

3 attempts and about 51 lane minutes in one window, each after the full
checks had passed. Attempt 9 was refused the same way.

## What changed

The supervisor dropped the phrase criterion and renamed the issue on 19 Dec
([comment](https://github.com/roykollensvendsen/dev-org/issues/1738#issuecomment-7862840757)).
Only the import check of criterion 1 stays.

## Did it work

Not yet known: issue #1738 is still open when this was written.
