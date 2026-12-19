---
id: guard-ended-delivery
date: 2026-12-16
found_by: loop
category: quality
cost: 2 deliveries
issues: [1180]
fixed_by: []
---

## What happened

Two deliveries of issue #697 ended on a refusal by the credential guard.

## How it was found

The flow diagnosis filed issue #1180 with the kind `guard-ended-delivery`.

## What it cost

Two attempts on issue #697.

## What changed

The brief now says that a refused command must not be retried in another
form; no pull request is linked to issue #1180.

## Did it work

Unknown: the kind has not been filed again since 16 Dec.
