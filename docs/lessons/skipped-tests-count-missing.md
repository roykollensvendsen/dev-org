---
id: skipped-tests-count-missing
date: 2026-12-16
found_by: supervisor
category: quality
cost: unknown
issues: [1277, 1146]
fixed_by: []
---

## What happened

The merge rate fell with no clear reason. The diagnosis found that skipped
tests were counted as missing, so good deliveries were held back.

## How it was found

The supervisor's merge-rate diagnosis (issue #1146) filed issue #1277.

## What it cost

Held deliveries while the merge rate was low; the time was not recorded.

## What changed

Issue #1277 was closed by a delivery that counts skipped tests apart.

## Did it work

Not yet measured.

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1277
