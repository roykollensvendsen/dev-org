---
id: guard-refusal-ends-delivery
date: 2026-12-16
found_by: loop
category: engine
cost: 2 deliveries ended without a pull request
issues: [1180]
fixed_by: []
---

## What happened

Two deliveries ended on a refusal by the credential guard, so their work
never reached a pull request.

## How it was found

The loop's flow check filed "Lesson: 2 deliveries ended on a guard refusal".

## What it cost

Two lane attempts.

## What changed

The engine's brief now says that a refused command must not be retried in
another form, and that a second refusal ends the delivery.

## Did it work

No later lesson issue reports a guard refusal from 17 to 19 Dec.

Evidence: https://github.com/roykollensvendsen/dev-org/issues/1180
