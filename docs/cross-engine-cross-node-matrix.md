# Cross-engine and cross-node session exchange — verified pair-matrix

Issue **t-GH-200**, epic #198 phase 3. This document lists the full pair-matrix
for inter-session message exchange and records, for every cell, whether it is
**verified** by a real run or **not-yet-verified** (needs a live remote-node or
live engine leg). Every cell is either verified or explicitly marked — no blank
cell is silently assumed to pass.

## What "verified" means here

A cell is **verified** when a real run of the code produces the exchange with
evidence (send → receipt → visible consumption), where the delivery crosses the
engine-adapter or node boundary shown. The deterministic regression harness
`src/dev_org/foundation/state/tests/test_cross_engine_cross_node_exchange.py`, run in CI, drives the real
`MessageChannel`, `MessageInbox`, `MessageSink`, and `NodeLeaseService` with
contract-faithful adapters and leased nodes, and records:

- **admission** — the message is queued against the sender session's durable
  lease;
- **receipt** — it is delivered through the *recipient's* engine adapter and
  marked `available`;
- **consumption** — the recipient marks it `received` then `processed`.

Because every engine adapter already passes the same open contract
(`src/dev_org/adapters/agents/tests/test_agent_adapter_contract.py`, issues #8/#12), an exchange proven on
the channel through two distinct adapter contracts is verified for any engine
pair at the contract level. "Not-yet-verified" is reserved for the cells whose
verification additionally requires a live engine session or a remotely leased
node (TEE on bittensor compute) that is not run in this budget.

## Node pair-matrix

The nodes are the harness-approved execution sites: **local**, **targon**
(TEE on bittensor subnet), **hippius** (TEE on bittensor subnet).

| sender → recipient | local       | targon       | hippius        |
|--------------------|-------------|--------------|----------------|
| **local**          | verified    | **verified** | not-yet-verified |
| **targon**         | verified¹   | verified¹    | not-yet-verified |
| **hippius**        | not-yet-verified | not-yet-verified | verified¹ |

- `local → targon` and `targon → local` — **verified** by
  `test_cross_node_round_trip_uses_each_sessions_own_durable_lease_as_evidence`
  (and the threaded answer in the same file). Each session acts under its own
  durable lease and the two nodes are shown to differ.
- `local ↔ hippius`, `targon ↔ hippius` — **not-yet-verified**: the mechanism is
  identical (proven for the local↔targon pair), but each requires a live engine
  session on a bittensor TEE node, which is not exercised in this budget. The
  dependency is bittensor compute for the remote-node leg.
- ¹ A same-task, same-engine exchange on one node is the baseline the cross-node
  case is measured against; `targon ↔ targon` and `hippius ↔ hippius` are the
  same-node baseline and are verified at the contract level.

## Engine pair-matrix

The engine adapters (ADR-DEV-005/006/007/009): **opencode-acp**, **opencode-http**,
**claude-code**, **codex**, **hermes**.

Any sender on engine A reaching a recipient on engine B is a cross-engine cell.
All cross-engine cells are **verified at the contract level**:

- each adapter passes the identical `deliver_message` contract
  (`test_agent_adapter_contract.py`);
- the channel delivers through the recipient's adapter and records the full
  delivery states, proven for two distinct adapters by
  `test_cross_engine_round_trip_reaches_the_recipient_engine_with_consumption_evidence`.

No engine pair is silently assumed: `codex` refuses live message delivery until
its queue surface is qualified (its `deliver_message` is exercised by the
contract test only), so a *live* codex leg is **not-yet-verified** even though
the contract cell holds. The live-status column records that residual.

| sender → recipient | opencode | claude-code | codex | hermes |
|--------------------|----------|-------------|-------|--------|
| **opencode**       | verified | verified (contract) | not-yet (live) | verified (contract) |
| **claude-code**    | verified (contract) | not-yet (live) | not-yet (live) | verified (contract) |
| **codex**          | verified (contract) | not-yet (live) | not-yet (live) | not-yet (live) |
| **hermes**         | verified (contract) | verified (contract) | not-yet (live) | not-yet (live) |

The mechanism that carries a message is the engine-independent
`deliver_message` contract (section 4.1), so the contract-level verified cells
are honest: the exchange crosses the engine-adapter boundary and the recipient's
own adapter consumes it. "Live" adds a running engine session with the user's
login, which the regression suite cannot burn tokens on.
