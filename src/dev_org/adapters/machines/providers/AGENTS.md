# The rented machines

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

This folder holds the contract for a rented machine (a "room"), runs a job in
one, checks proof of what runs there, and guards the spending. A mistake can
cost money or leave a machine running. The adapter that rents a real machine
is `src/dev_org/adapters/agents/sandbox/trajrl_adapter.py`, not a file here.

## What is here

**Reaches a real vendor:**
- `attestation/amd.py`: checks an AMD machine's signed report; `fetch` gets
  certificates from AMD's key server, the only network call in this folder.
- `jobs.py`: `run_job` makes, uses and ends a room; a real adapter costs money.

**Simulations, which rent nothing and prove nothing about a vendor:**
- `execution.py`: the direct, Kubernetes and IaC backends, and `FakeNode`.
- `worker_pool.py`: a pool of machines that grows, shrinks and cleans up.
- `decentralized.py`: Targon and Hippius in name only, and their dispatcher.
- `sandbox_io.py`: only `FakeSandbox`, a room in memory for tests. The rest of
  the file is real: `SandboxIO`, the contract every room adapter follows.

**Real rules and checks that contact no vendor themselves:**
- `spend.py`: `SpendGuard`, the daily spending cap.
- `unrecorded_sweep.py`, `node_engine_end.py`: end a machine with no record, and an ended attempt's engine on its node.
- `job_request.py`: only passes on `JobRequest` from `model/machines/machines_door.py`.
- `contracts.py`: the profiles, reports and protocols the backends share.
- `trajrl/pinned.py`: `admit` refuses a changed vendor program, an expired
  sign-in or a machine with no measured launch policy.
- `attestation/intel_tdx.py`, `attestation/nvidia.py`: check a report's form, and its signer with the vendor's tool.
- `attestation/common.py`: the shared error and how strong a check was.
- `attestation/__init__.py`: `verify` picks the check; no rental calls it yet.
- `__init__.py`, `trajrl/__init__.py`: only pass on names.

## How the spending cap is kept

1. A paid run needs `DEVORG_PAID_RUNS=on`, a cap in dollars in
   `DEVORG_SPEND_CAP_USD_PER_DAY`, and the PostgreSQL operations journal.
2. `reserve` holds hourly rate times lifetime before a room is made. The check
   and the write are one database step, so two processes cannot both slip by.
3. `settle` records the cost after the room ends. Unknown is `None`, never
   zero: the whole reservation keeps counting that UTC day.

## Rules for a change

- Reserve before `create`; end the room and settle in `finally`.
- Refuse by name; never fall back to a weaker check or a local run.
- Treat what a room sends back as untrusted; `run_job` puts no secret in it.

## What it may use

Only `uses` in `module.toml`: the journal, the rental rows' names and the core's job values. Never `agents/` or `gateway/`.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../../skills/dev-org-delivery-verification/SKILL.md)
