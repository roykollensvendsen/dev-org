# core/delivery

## What it is for

One issue's attempt, from its start to its pull request.

A domain folder of the core layer (ADR-DEV-047). Its `module.toml` lists the
sibling domains and lower layers its code may import; each folder inside it keeps
its own guide.

## The issue claim (attempts/attempt_claim.py)

The claim file is what keeps a second delivery of an issue out (DEL-R8). While
the log store is down, it is the only thing that does, because each process
then keeps its operations-journal lease only in its own memory. Never make
taking or giving back a claim depend on the store.

- The claim folder holds three kinds of file: `<issue>.json` (the claim),
  `<issue>.lock` (an empty lock file that is never removed), and sometimes
  `<issue>.json.<pid>.draft` (left behind when a write failed). Anything that
  lists the folder must match `*.json` only, as `outside_holders` does.
- The lock is a kernel `flock`, so it holds on one hub machine only. It does
  not hold across machines that share the folder over a network. Do not move
  the claim folder onto shared storage and expect the claim to still hold.
- A claim is given back when the delivery's pull request opens, not when the
  pull request is merged. A closed pull request or a removed ready label
  reaches the claim only through the existing stop path (`release_stopped`).
- The refusal comes after the engine is set up, so a refused delivery still
  runs its earlier setup steps. Moving the check earlier is a real change in
  behaviour, not a cleanup.
- The race tests in `attempts/tests/test_claim_without_store.py` would most
  likely also pass without the lock, because the race is narrow. Those tests
  do not prove a change to the locking. Reason about it, or add a test that
  forces the interleaving.
- Those tests borrow fake objects from `test_delivery`, so a change to the
  fakes there can break them.
