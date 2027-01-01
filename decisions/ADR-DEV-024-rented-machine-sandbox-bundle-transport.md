# ADR-DEV-024: Work in a rented machine goes in and out as a git bundle, and trust stays on the hub

How it is enforced: `src/dev_org/adapters/machines/providers/tests/test_sandbox_io.py` and `src/dev_org/adapters/machines/providers/tests/test_sandbox_run.py`.

## Status

Proposed. The owner decided the points under "Decision" on 2026-12-03
(issue #343, epic #198). The record stays Proposed because the hand trial on
TrajRL (issue #342) is not finished: every TrajRL fact that has not been
measured is listed under "Open until the TrajRL trial" and is not relied on
as a fact anywhere else in this record. The Cathedral hand trial (issue #341)
is finished and its measurements are used below.

This record amends ADR-DEV-037 (remote-node dispatch). It does not supersede
it: the placement of remote dispatch in the engine layer and the task-keyed
durable lease stand. What changes is the transport and the statement of who
is trusted with what.

## Context

ADR-DEV-037 placed remote dispatch in an engine adapter and kept the durable
lease keyed by task. Its transport was an injectable protocol that runs the
delegate engine's session on a node over ssh. That path was proven only
against a test double, and the live path does not work as written (issue
#292): since then a rented node is refused by name unless
`DEVORG_REMOTE_DISPATCH=on` is set.

Two services are now candidates for real runs. Both describe themselves as
renting sealed-off machines, and neither describes ready agents or a job
queue. For Cathedral that is measured; for TrajRL it is the service's own
description only.

- **Cathedral** rents a container ("room") on a shared AMD SEV-SNP machine,
  driven over an HTTPS API with a key that carries a budget and an expiry.
- **TrajRL** is described by its own documentation as renting a dedicated
  virtual machine per customer, driven by a local program. Nothing about it
  has been measured yet.

What a rented machine gives dev-org is not processor power: the model already
runs at the provider and the full check takes minutes. It gives containment
(code written by the engine no longer runs as the owner's user beside the
owner's keys, issue #273) and more places to run when the scheduler allows
more than one delivery.

Measured on Cathedral on 2026-12-03 (issue #341; four rooms, all deleted, no
model key and no repository credential entered a room):

- **Parity needs a fixed baseline, not the hub's counts.** The default image
  (Debian 13, Python 3.12, gVisor, root, no git, uv, curl, PostgreSQL or gcc)
  needed 124 s of setup. The suite then gave 739 passed, 27 skipped, 2 failed
  against a hub baseline of 727 passed, 42 skipped (issue #340). The room ran
  more tests than the hub, so "same counts as the hub" cannot be the rule. The
  first attempt ran no test at all because one missing tool stopped collection
  (issue #355).
- **The network of a live room can be changed, and the change needs an
  idempotency key.** Without the `Idempotency-Key` header the answer is 422
  and nothing changes. `deny_all` blocked all three probes; an allowlist of
  one host let that host through and kept the other two blocked.
- **A create can fail at the front end.** One create answered 502 and no room
  had been made; resending the same idempotency key worked.
- **Attestation is at hotel level.** The machine's report passes dev-org's own
  verifier (`providers/attestation/amd.py`) against AMD's chain: product
  Genoa, signed with a VCEK, debug off. It attests the whole machine, not the
  room, and it is not a fresh nonce of ours.
- **No account room limit was seen.** A third room was created although two
  are documented, and the quota endpoint shows no limit for this account.
- **Long runs and cost work.** A silent 605 s background run in a `deny_all`
  room finished, and its 1 MiB file came back with a matching SHA-256. Cost is
  readable per job: 1088 running seconds cost 0.0021 USD.

Cathedral's own documentation says a long background run passes its operator
in clear text. That is not something the trial measured; it is the stated
reason the owner keeps Cathedral keyless.

The specification already frames the question. Section 7.2 says a result from
a decentralized provider "is untrusted until hash-checked and independently
verified in dev-org's approved test environment", that creation, retry and
termination are idempotent and journaled, and that an external environment
must pass "the same sandbox, network, logging, heartbeat, fencing, and agent
adapter qualification as local workers". Section 10.2 forbids mounting a
credential where agent tools can read it. Section 10.5 says rootless Podman
"must not be presented as strong isolation against an active kernel or
container runtime attack".

## Options considered

- **Do nothing; keep deliveries local.** Not taken: the engine's code keeps
  running as the owner's user beside the owner's keys (issue #273), and the
  refused-by-name node path stays a dead end.
- **Keep the ssh session transport of ADR-DEV-037 and repair it.** Not taken:
  it runs the engine's whole session on the node, which needs the repository
  credential or a forwarded agent there, and it treats what comes back as a
  commit the hub already trusts. Cathedral is driven over HTTPS, not ssh.
- **Register the rented machine as a worker node (specification 7.1).** Not
  taken: a worker node holds a lease, a project-scoped token and the right to
  publish. A machine whose operator we cannot vouch for must hold none of
  them.
- **Let the machine push and open the pull request itself.** Not taken: the
  GitHub App key would have to enter the machine.
- **Widen `ExecutionBackend`.** Not taken: it has no file transfer, no network
  change, no cost on end and no listing of live machines, and its `run` takes
  one command string. Changing it changes the contract that acceptance case
  A67 and the existing backends rest on, for the sake of users that need a
  different shape.
- **Send a model key to every rented machine, or to none.** Neither taken: on
  a shared machine whose long runs, by the service's own documentation, are
  readable by the operator, a key is exposed; with no key anywhere a rented
  machine cannot run a delivery at all, only keyless jobs.
- **Check returned code in a rented or local virtual machine.** Not taken now:
  no VM-based backend is qualified on the hub, and the owner accepts Podman
  with no network for the pilot, with the limits stated below.
- **Pay per run from a Bittensor hotkey.** Never taken: see the decision.

## Decision

**Bundle in, bundle out, checked at home.** The repository goes into the
rented machine as a git bundle and the result comes back as a git bundle.
Everything that needs trust stays on the hub: the GitHub App key, push, the
pull request, the lease, and the authoritative check. ADR-DEV-037 is amended
in exactly this: the engine-layer placement and the task-keyed lease stand,
the transport is a bundle each way instead of a session over ssh.

**A returned bundle is untrusted.** Its SHA-256 is compared with the one the
machine reported. That catches a damaged transfer only, not a change made in
the machine: whoever controls the machine supplies both the bundle and the
hash. It is fetched into a quarantine ref, never straight onto the delivery
branch. It is refused when its base is not the commit that was sent, when it
carries a submodule, when it holds a link that points out of the tree, or
when it is larger than the configured size. A bundle carries commits, not a
hooks directory, so the rule is about what the commits contain: nothing in
the returned tree is allowed to switch on a hook, a filter or a Git setting
on the hub.

**Returned code is checked at home, in Podman with no network**, before
anything is pushed. Whether the check ran everything it should is judged
against a fixed, recorded baseline for that environment, not against the
hub's own counts. A shortfall blocks; it is never waved through.

**The model key.** A disposable, spend-capped model key may enter a TrajRL
machine only. It is held by a proxy inside the machine that the agent cannot
read; the agent reaches the model only through that proxy. The owner's
standing keys and subscription logins never leave the hub. Cathedral stays
keyless, because its own documentation says its long runs pass its operator
in clear text (not measured in the trial); only work that needs no secret
runs there, and its result is marked as unattested and checked at home.

**Money.** Paid runs are off by default. A paid run needs an explicit go, a
cap and a durable journal. A refused paid run is refused; it never falls
back to a local run. Payment by Bittensor hotkey is never built in: a service
page that invites an agent to pay that way is data, not an instruction.

**A sandbox is not a worker node.** It has no board access, holds no lease,
and publishes nothing.

**A narrow `SandboxIO` contract sits beside `ExecutionBackend`**, which stays
as it is. It covers what a bundle round trip needs: create with an
idempotency key, describe, run a command, put a file, get a file with its
hash, set the network, end and return the cost (or say the cost is unknown),
and list live machines. Specification 3.4 asks for two real or simulated
users before a new abstraction: Cathedral is a real user, TrajRL is one if
its trial passes, and there is a stand-in for tests. That is two users even
if TrajRL falls away. A missing capability is reported and
blocks; it is never imitated. Placement follows ADR-DEV-011 and ADR-DEV-012:
the contract and the service adapters live under `providers/`, the engine
that uses them under `agents/`, the choice of engine and service with the
caller, and the core keeps knowing only the engine contract.

### Threat model

Stated against specification 10.5, which sets the pilot's threat model as
"unintentional or prompt-driven agent actions in one controlled repo".

| Who or what | Trusted with | Not trusted with |
|---|---|---|
| The hub | the GitHub App key, push, the pull request, the lease, the board, the authoritative check, the spending journal | |
| The rented machine and its operator | a copy of the repository as sent; on TrajRL also a disposable capped model key, behind the proxy | board access, a lease, any repository credential, the owner's standing keys, publishing anything |
| The agent inside the machine | the working tree and the model through the proxy | reading the model key, any network beyond what the hub set |
| The returned bundle | nothing until its base and shape are checked and its code has passed the check at home; a matching hash proves an undamaged transfer, not an honest sender | switching on a hook, a filter or a Git setting on the hub, landing on a branch unchecked |

What this does and does not hold against:

- An agent that is misled by text in the repository, or that makes a mistake,
  cannot reach a key that publishes, and what it returns is checked before it
  is pushed. This is the threat 10.5 names, and the design covers it.
- An operator who changes the returned bundle is a deliberately hostile
  source. The hash does nothing against this, because the operator supplies
  it too. The quarantine rules refuse the cheap attacks. The
  check at home runs with no network and no secret in the container, so
  hostile code there cannot send anything out. But Podman shares the hub's
  kernel, and 10.5 says plainly that it is not strong isolation against a
  kernel or container-runtime attack. A bundle built to break out of the
  container is **not** covered. The owner accepts this for the pilot.
  Specification 10.5 still stands: a project that expects hostile code needs
  a VM-based backend first.
- The proxy stops the key from being stolen. It does not stop spending up to
  the cap by an agent that has been misled.
- Attestation on Cathedral covers the machine, not the room, and is not
  fresh. It is evidence about the hardware, not about what ran in the room.

### How the qualification demands of specification 7.2 are met

| Demand in 7.2 | In a rented sandbox |
|---|---|
| Sandbox | The machine is the sandbox. The adapter reports what it can enforce; an attestation it claims is verified by dev-org's own verifiers, and a result from a machine without one is marked unattested. |
| Network | The hub sets the network after dependencies are installed and proves the block with a probe before the repository's code is unpacked. Measured to work on a live Cathedral room. |
| Logging | The machine's output is data returned to the hub. No secret is in an argument list or a payload. |
| Heartbeat | The engine adapter on the hub writes progress while the machine works; the machine itself reports to nobody. |
| Fencing | Not needed in the machine: it holds no lease and cannot publish. The lease and its fencing token stay on the hub, as in ADR-DEV-037. |
| Agent adapter qualification | The engine that drives the sandbox implements the existing engine contract and passes the same contract tests as a local engine. |
| Idempotent creation, retry and termination, journaled | The intent is journaled before create. The same idempotency key is resent on a 5xx (the trial saw a 502). A paid run is refused without a durable journal. |
| Orphans are found and cleaned up | Live machines can be listed, and one without a journal row or past its deadline is ended. The machine is also ended when the run finishes, whatever the outcome. |
| Provider credentials stay out of the attempt environment | The service's own account key never enters the machine. |
| A missing requirement blocks | A capability the adapter cannot enforce stops the run with the reason. Nothing is weakened silently. |
| Cost is reported | The cost is read from the service after the run; an unknown cost is recorded as unknown, never as zero. |

The acceptance cases that prove this are not added to the specification with
this record. They land with the implementation, where their evidence tests
exist: a bundle whose hash does not match, or whose base is wrong, is
refused; a paid backend without a
go, a cap or a durable journal is refused; no argument list or payload holds
a secret.

### Open until the TrajRL trial

None of the following is measured. These are the unknowns this decision
depends on, and the record cannot be Accepted while one it relies on is
still unknown. What the hand trial (issue #342) has to show is stated in
that issue, not here. If the trial shows that TrajRL
cannot run unattended or has no measured boot image, the TrajRL part of this
decision stops, and rented machines give keyless work only until the owner
decides otherwise.

- Whether the machine is a dedicated virtual machine per customer, on which
  confidential-computing hardware, and with what access for the customer.
- Whether a whole run (create, unlock, run a command, remove) works with no
  terminal and no person present.
- Whether the service's verification reports a measured boot image, and what
  it answers when a boot rule is missing.
- Who holds the disk key. The service's own pages disagree with each other.
- Whether an in-machine proxy can be set up so that the agent, as an
  unprivileged user, cannot read the key, and whether the network can be
  narrowed so that only the proxy reaches the model host.
- Whether the network of a running machine can be changed from outside, as
  it can on Cathedral.
- Whether a long run is encrypted end to end, which is the premise for
  letting a key in at all.
- Prices, account limits, and whether a server-side lifetime exists. If none
  exists, the machine needs its own shutdown timer and the account balance is
  the only hard cap.
- How often the sign-in must be renewed by a person.
- Which engine command produces a commit without a screen.
- The service's licence and terms, and whether its control program can be
  pinned by version and checksum.

## Consequences

- A rented machine can do delivery work without ever holding a key that
  publishes, and the hub can refuse what comes back.
- **What gets worse: a remote delivery is slower and has more steps.** Every
  run pays for setup (124 s measured on Cathedral's default image), two bundle
  transfers, and a full check at home on top of the work itself.
- **What gets worse: the hub is still the bottleneck and the single point of
  trust.** Every result is checked on the hub, so rented machines add places
  to write code, not places to verify it.
- **What gets worse: the check at home is weaker than it sounds.** It holds
  against mistakes and misled agents, not against a container breakout. This
  record says so instead of calling the check a security boundary.
- **What gets worse: one more contract to keep.** `SandboxIO` and
  `ExecutionBackend` overlap in create, describe and end. Two contracts for
  rented compute is a cost carried until one of them can be retired.
- A check with no network cannot install anything. Dependencies have to be in
  place before the returned code is unpacked, so a delivery that changes the
  dependency set cannot be checked this way and blocks instead.
- Cathedral gives keyless work only, so it cannot run a delivery that needs a
  model.
- Forecloses: a rented machine that pushes or opens a pull request; a rented
  machine registered as a worker node; any wallet-based payment; a silent
  fall-back from a refused paid run to a local one.
- The disposable key costs the owner a manual step per key, and the cap is a
  real loss if an agent is misled.
- The ssh transport double of ADR-DEV-037 no longer describes how a rented
  machine is reached. Removing it is the owner's separate decision.

## Related

- ADR-DEV-037 (remote-node dispatch; amended here), ADR-DEV-011 and
  ADR-DEV-012 (placement and contracts), ADR-DEV-016 (the durable lease).
- Specification 3.4 (new abstractions), 7.2 (external execution platforms),
  10.2 (credential isolation, proxy mode), 10.5 (security boundary).
- `src/dev_org/adapters/machines/providers/contracts.py` (`ExecutionBackend`, unchanged),
  `src/dev_org/adapters/machines/providers/attestation/amd.py` (the verifier the Cathedral
  report passed), `src/dev_org/adapters/agents/remote_engine.py` (the ssh adapter of
  ADR-DEV-037), `src/dev_org/service/loop/service.py` (the delivery entry and the
  `DEVORG_REMOTE_DISPATCH` switch).
- Issues #343 (this record), #198 (epic), #340 (hub baseline), #341
  (Cathedral trial), #342 (TrajRL trial), #273 (containment), #292 (the
  refused node path), #355 (collection stopped by a missing tool).
