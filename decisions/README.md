# Decision records

A decision that costs more to reverse than to take is written down here before
the code that rests on it. A decision that only implements one already taken
is not; it is a commit message.

## The form

Every record is `ADR-DEV-NNN-a-short-title.md`, with these sections in
this order:

| Section | Holds |
|---|---|
| Status | Accepted or Proposed, who decided, when; an objection returns it to Proposed |
| Context | what was true when the question arose, with sources where the facts are checkable |
| Options considered | every option weighed, including doing nothing, each with why it was not taken |
| Decision | what was chosen, in one paragraph |
| Consequences | what this costs, what it forecloses, and at least one thing that gets worse |
| Related | the pages it shapes |

Numbers are one sequence and never reused, and every record has a row in
the table below; `tests/test_decision_records.py` fails when either breaks. A record is superseded by a later
one, never edited into a different decision.

Record the process choices too, not only the artefact ones. How a change is
made, and why, is what costs time on every future contribution, and it is the
decision nobody writes down.

## The records

| Id | Decides | Status |
|---|---|---|
| [ADR-DEV-001](ADR-DEV-001-small-integrable-changes.md) | Small changes, explicit contracts, and temporary interface ownership | Accepted |
| [ADR-DEV-002](ADR-DEV-002-network-copyleft-license.md) | AGPL-3.0-or-later to cover modified network deployments | Accepted |
| [ADR-DEV-003](ADR-DEV-003-use-opencode-first-engine.md) | Use OpenCode as the first agent engine | Accepted |
| [ADR-DEV-004](ADR-DEV-004-first-pilot-basis.md) | First pilot basis and verification definition | Accepted |
| [ADR-DEV-005](ADR-DEV-005-opencode-adapter-acp-http.md) | OpenCode adapter over ACP with an HTTP fallback | Accepted |
| [ADR-DEV-006](ADR-DEV-006-claude-code-second-engine-sdk.md) | Claude Code as the second agent engine, over its official SDK | Accepted |
| [ADR-DEV-007](ADR-DEV-007-codex-third-engine-early.md) | Codex as the third agent engine, qualified early | Accepted |
| [ADR-DEV-008](ADR-DEV-008-handover-through-checkpoint.md) | Handover goes through the organization's checkpoint | Accepted |
| [ADR-DEV-009](ADR-DEV-009-hermes-fourth-engine-acp.md) | Hermes as a documented fourth engine, over ACP | Accepted |
| [ADR-DEV-010](ADR-DEV-010-scheduler-classes-budgeted-throttling.md) | Scheduler classes and budgeted throttling, after the Linux kernel | Accepted |
| [ADR-DEV-011](ADR-DEV-011-module-placement-follows-responsibility.md) | Module placement follows responsibility, not issue grouping | Accepted |
| [ADR-DEV-012](ADR-DEV-012-core-depends-on-contracts-not-concretes.md) | The core depends on contracts, never on concrete adapters | Accepted |
| [ADR-DEV-013](ADR-DEV-013-mcp-server-composition.md) | The MCP server is a top-level composition root, not a gateway adapter | Accepted |
| [ADR-DEV-014](ADR-DEV-014-rest-shares-identity-and-use-cases.md) | The REST entry shares identity and use cases with MCP at the top level | Accepted |
| [ADR-DEV-015](ADR-DEV-015-insight-and-steering-through-engine-surfaces.md) | Insight and steering go through the engine's own supported surfaces, not through ACP | Accepted |
| [ADR-DEV-016](ADR-DEV-016-delivery-entry-durable-lease.md) | Ownership at the delivery entry is a durable per-issue lease | Accepted |
| [ADR-DEV-017](ADR-DEV-017-delivery-scaling-ordering-and-ownership.md) | Deliveries scale only after trustworthy storage and one proven replay | Accepted |
| [ADR-DEV-018](ADR-DEV-018-cli-subparsers-and-completion.md) | The CLI is per-command subparsers, with a single completion table | Accepted |
| [ADR-DEV-019](ADR-DEV-019-context-profiles.md) | Context profiles: one program, one contract, three scopes (hub/node/session) | Accepted |
| [ADR-DEV-020](ADR-DEV-020-parallel-delivery-worktrees.md) | Parallel delivery: one git worktree per delivery, independent by file set | Accepted |
| [ADR-DEV-021](ADR-DEV-021-ci-red-retry-policy-core-contract.md) | The CI red-retry/stuck policy lives in the core as a contract, not in a board adapter | Accepted |
| [ADR-DEV-022](ADR-DEV-022-risk-classes-from-paths-and-labels.md) | Risk classes are decided from paths and labels, in the core, raise-only, without a human gate | Accepted |
| [ADR-DEV-023](ADR-DEV-023-delivery-scheduler-kernel-principles.md) | The delivery scheduler borrows the kernel scheduler's principles (work conservation, fresh eligibility, readiness with reasons, classes), not its mechanics | Accepted |
| [ADR-DEV-024](ADR-DEV-024-rented-machine-sandbox-bundle-transport.md) | Work in a rented machine goes in and out as a git bundle, trust stays on the hub, and a sandbox is not a worker node (amends ADR-DEV-037) | Proposed |
| [ADR-DEV-025](ADR-DEV-025-two-delivery-lanes-in-one-loop.md) | The loop runs two delivery lanes in parallel inside one process, bounded by its file-overlap gate and the durable lease | Accepted |
| [ADR-DEV-026](ADR-DEV-026-audit-repairs-only-the-mechanically-safe-classes.md) | The audit auto-repairs only the mechanically certain classes and leaves the rest as comments | Accepted |
| [ADR-DEV-027](ADR-DEV-027-delivery-work-measured-from-the-pr.md) | Delivered work is measured per delivery from the PR, in the loop's caller | Accepted |
| [ADR-DEV-028](ADR-DEV-028-restart-and-update-as-proven-commands.md) | Restart and update dev-org's engine as proven commands | Proposed |
| [ADR-DEV-029](ADR-DEV-029-propose-split-offered-once.md) | dev-org offers a split itself, once, never again after the operator keeps it whole | Accepted |
| [ADR-DEV-030](ADR-DEV-030-project-hubs-under-a-parent-org.md) | One hub per project under a small parent, places the owner chooses, moving at four levels, and one core behind thin interfaces (amends ADR-DEV-024) | Proposed |
| [ADR-DEV-031](ADR-DEV-031-shorten-a-long-title-instead-of-splitting.md) | An over-long title is shortened through an engine seam, and split only when the engine cannot | Accepted |
| [ADR-DEV-032](ADR-DEV-032-stale-partial-draft-release-bound.md) | A stale partial draft is released after a no-advancement bound | Accepted |
| [ADR-DEV-033](ADR-DEV-033-merge-gate-runs-the-whole-suite.md) | The merge gate runs the whole suite; speed comes from parallelism, never from selecting tests | Accepted |
| [ADR-DEV-034](ADR-DEV-034-pinned-known-good-delivery.md) | Deliveries run a pinned known-good dev-org, adopted only after a green trial delivery | Accepted |
| [ADR-DEV-035](ADR-DEV-035-complexity-falls-never-rises.md) | Complexity and file length may fall but never rise, held by a recorded baseline | Accepted |
| [ADR-DEV-036](ADR-DEV-036-modules-own-their-folder.md) | A module owns its folder (code, tests, specification, agent file), and an agent works inside one | Accepted |
| [ADR-DEV-037](ADR-DEV-037-remote-node-dispatch.md) | Remote-node dispatch is an engine concern, not a new lease | Accepted |
| [ADR-DEV-038](ADR-DEV-038-interference-gate-one-way.md) | The interference gate is one-way: ownership decides, declarations never block | Accepted |
| [ADR-DEV-039](ADR-DEV-039-engine-platform-key-from-settings.md) | The delivery engine authenticates with the settings' platform key, never an ambient one | Accepted |
| [ADR-DEV-040](ADR-DEV-040-quality-measured-through-adapters-and-a-profile.md) | Code quality is measured through language adapters and graded by a profile | Accepted |
| [ADR-DEV-041](ADR-DEV-041-rented-machines-are-shared-by-deliveries.md) | Deliveries on a rented place share its machines, and a pool on the hub owns them | Superseded by ADR-DEV-042 |
| [ADR-DEV-042](ADR-DEV-042-each-rented-delivery-has-its-own-machine.md) | Each delivery on a rented place rents its own machine, through the one path that delivers there (supersedes ADR-DEV-041) | Proposed |
| [ADR-DEV-043](ADR-DEV-043-core-owns-adapter-contracts.md) | The core owns the contracts its adapters fulfil, in a folder of its own (amends ADR-DEV-012) | Accepted |
| [ADR-DEV-044](ADR-DEV-044-adapters-plug-in-through-the-core-contracts.md) | Built-in and plugin adapters plug in through the same contracts, and only plugins switched on in the settings load | Proposed |
| [ADR-DEV-045](ADR-DEV-045-coupling-graded-by-propagation-cost.md) | The system's coupling grade comes from propagation cost, capped at D by any upward import or cycle | Accepted |
| [ADR-DEV-046](ADR-DEV-046-dev-org-owns-its-backlog.md) | dev-org's database owns the tasks, trackers show copies, and issues from outside wait in an inbox | Accepted |
| [ADR-DEV-047](ADR-DEV-047-folder-path-shows-layer.md) | The folder path shows the layer and what a module may import; the move runs in one go with the loop drained | Accepted |

What is deliberately left undone, and what would make each worth doing, is
[`deferred.md`](deferred.md). A thing left undone with no trigger is a thing
forgotten.
