# One attempt's beginning and end

Read this file, the [delivery guide](../AGENTS.md) and the repository's
[AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

What holds one attempt on an issue together: the claim that keeps a second
delivery out, what the next attempt is told, when a retry may start, and how
an attempt that ran out of time ends. The rules of the claim file itself are
in the delivery guide's section on the issue claim.

## What is here

- `__init__.py`: the attempts part of core/delivery (ADR-DEV-047).
- `aborted_work.py`: keeps the uncommitted work an aborted delivery left.
- `attempt_claim.py`: only one live attempt may hold an issue at a time.
- `carry_over.py`: what the next attempt is told about the one before.
- `delivery_door.py`: the one door the commands reach the delivery area through.
- `delivery_hooks.py`: what runs after a delivery opened or updated its pull request.
- `escalation.py`: calls in a stronger engine when dev-org is stuck.
- `fetch_retry.py`: retries a fetch that lost a ref-lock race in the shared clone.
- `handover.py`: another engine continues from the organization's checkpoint.
- `partial_end.py`: how an attempt that used its engine time ends.
- `retry_failures.py`: tells a retry which checks failed last time.
- `retry_gate.py`: nothing is retried until its last failure is understood.
- `delivery_upkeep/`: the delivery's housekeeping, with a guide of its own.

## Only the one scheduler claims an issue

Every delivery, one started by hand too, goes through the one scheduler, and
the loop is the only place that claims an issue (RUN-R4). A claim is taken
with `attempt_claim.take`. The test
`attempts/tests/test_one_scheduler_claims.py` fails when a source file
outside its short list calls it, and names the file and the line.

A new way to start a delivery must be a request to the scheduler, never a
second scheduler. Never add a new caller to that list to get around the
test: send the request through the scheduler instead. An entry on the list
says in one sentence why it is a way into the one scheduler.

## Running its tests

`uv run pytest src/dev_org/core/delivery/attempts/tests`

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../../skills/dev-org-delivery-verification/SKILL.md)
