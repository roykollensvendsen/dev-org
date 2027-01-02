# System diagrams

These diagrams show the system that runs today, named as its modules are, and mark plainly what [the system specification](../../dev-org-specification.md) still asks for but nobody has built. They are views, not a replacement for the specification, the module contracts or the [module map](../design/module-map.md). Update a diagram in the same change as the code or the specification that moves what it shows. Each diagram makes one flow clear; the detail is in the prose beside it.

The drawings on this page are made by hand. [The layer and import diagram](layers-and-imports.md) is written from the code by `uv run python scripts/layer_diagram.py`: the layers of the quality profile, the packages in each, and the imports between them, with the imports that break a layer rule drawn apart. A test fails when the committed diagram differs from the code.

## Components and responsibilities

![Component overview of the running loop, its lanes, the engines, GitHub and the watches](system-overview.svg)

[Editable PlantUML source](system-overview.puml)

One long-running process, `dev-org work --loop`, does the work. Inside it:

- The **board loop** (`core/board/loop/board_loop`) looks at the board each cycle, picks the next ready issue (`selection.py`) and starts a delivery on a free **lane** (`lanes.py`). Each engine has its own number of lanes (`engine_lanes.py`).
- The **delivery runner** (`core/delivery`) carries one issue to one pull request: a worktree per issue, an engine session, the **delivery checks** (`core/delivery/steps/delivery/checks.py`), the push and the PR (`open_pr.py`).
- The engine is chosen by name in the **engine registry** (`adapters/agents/registry.py`): **Claude Code** (`adapters/agents/claude_code.py`) or **OpenCode** over the agent client protocol (`adapters/agents/acp`). The core knows only the engine contract (`model/contracts/adapter_contracts/engine.py`), never which engine runs (ADR-DEV-012).
- Each delivery runs in its own window of dev-org's own tmux server (`core/run/sessions/tmux`), where the operator can watch it.
- Between looks the loop runs its slow steps (`core/board/loop/board_loop/transit.py`): the **merge pass** (`core/merge`, wired in `service/loop/loop_wiring/merge_pass.py`), the **CI hand-back** of a red PR (`core/merge/ci/ci_handback.py`), the **backlog groomer** on an idle lane (`model/backlog/backlog_groom.py`) and the **flow watch** (`core/observe/flow/flow`).
- Every GitHub read and write goes through the **GitHub gateway** (`adapters/gateway/github`): the board, the pull requests and the CI runs of GitHub Actions.
- Every step writes an event to the **trace**, `follow.jsonl` in the state folder (`foundation/state/trace_file.py`). The terminal view (`tui`), the voice entry (`voice`) and the MCP tools (`mcp`) read it.

Outside the loop, the **night watch** (`scripts/night-watch.sh`) starts the loop again when it is gone. It no longer merges: the merge pass moved into the loop.

## Sequence: GitHub issue to verified PR

The normal flow of one issue. A failed delivery goes to `accounting.py`, which decides between a retry, a parked issue and a pause; that branch is left out here.

```mermaid
sequenceDiagram
    autonumber
    actor Human as Operator
    participant GH as GitHub issues and board
    participant Loop as Board loop
    participant Lane as Lane
    participant Runner as Delivery runner
    participant Engine as Engine session
    participant Checks as Delivery checks
    participant Gateway as GitHub gateway
    participant CI as GitHub Actions CI
    participant Hand as CI hand-back
    participant Merge as Merge pass

    Human->>GH: Writes a slice issue and labels it ready
    Loop->>Gateway: Read the board
    Gateway-->>Loop: Ready issues
    Loop->>Lane: Pick one issue into a free lane
    Lane->>Runner: Start the delivery
    Runner->>Runner: Claim the issue and make its worktree
    Runner->>Engine: Brief with the issue in a tmux window
    Engine-->>Runner: Commits and the engine report
    Runner->>Checks: Run the local checks on the branch
    Checks-->>Runner: Passed
    Runner->>Gateway: Push the branch and open the PR
    Gateway->>CI: CI starts on the PR
    Lane-->>Loop: Lane free again
    CI-->>Gateway: Red run
    Loop->>Hand: The PR has a red run
    Hand->>Engine: One more turn with the failed log
    Engine-->>Gateway: Fix pushed to the PR
    CI-->>Gateway: Green run
    Loop->>Merge: Merge pass
    Merge->>Gateway: Gates pass, arm auto-merge
    Gateway->>GH: PR merged and issue closed
```

- **Claim and worktree** (`core/delivery/steps/delivery/claim.py`, `workspace.py`): the issue is marked as taken, and the engine works in a worktree of its own, never the main checkout.
- **Delivery checks** (`core/delivery/steps/delivery/checks.py`): the same fast checks CI runs, on the changed files. A failure goes back to the engine once through `core/delivery/checks/checks_handback.py` before the PR opens.
- **CI hand-back** (`core/merge/ci/ci_handback.py`): a red run on the PR's current head gives the engine a turn with the failed job's log tail, at most `MAX_TURNS` times per PR. After that the PR becomes a `partial` draft and the issue is free to be picked again.
- **Merge pass** (`core/merge`): the gates (`gates.py`) decide whether a PR may be armed for GitHub's auto-merge; `arm_every.py` arms every PR that passes. A clean, green PR that GitHub leaves unmerged is merged directly after a bound (`core/merge/gate/merge_pass.py`). Protected PRs wait for the operator.

## Sequence: the backlog groomer prepares a stuck issue

When no issue is eligible and a lane is free, the loop spends that lane on the board's own gaps instead of waiting.

```mermaid
sequenceDiagram
    autonumber
    participant Loop as Board loop
    participant Groom as Backlog groomer
    participant Engine as Engine
    participant Gateway as GitHub gateway

    Loop->>Groom: Idle lane, no eligible issue
    Groom->>Gateway: Read the skipped issues and their reasons
    Groom->>Engine: Propose a split or a missing section
    Engine-->>Gateway: Proposal comment on the issue
    Loop->>Groom: A later idle pass
    Groom->>Gateway: Carry out the proposal and label ready
```

The groomer (`model/backlog/backlog_groom.py`) decides only which issue and what is missing: a split for an issue that must be split first, or a missing `## Why`, `## Expected files` or `## Depends on` section. Writing the comment and carrying it out are callables the caller hands in (`adapters/agents/groom/proposer.py`). It never touches an issue labelled `needs:human` or `needs:decision`, or an epic.

## Sequence: the night watch starts the loop again

```mermaid
sequenceDiagram
    autonumber
    participant Watch as Night watch
    participant Loop as Delivery loop
    participant Trace as Trace

    loop every 20 seconds
        Watch->>Loop: Is the loop process alive
        alt the loop is gone
            Watch->>Loop: Start dev-org work --loop
        else alive but no event for the stuck window
            Watch->>Trace: Read the last event and live sessions
            Watch->>Loop: Restart the stuck loop
        end
    end
```

The night watch (`scripts/night-watch.sh`) is a thin shell loop the operator starts once. It keeps the delivery loop alive and logs each action to its own log, which the Upkeep view reads (`entries/cli/upkeep.py`). A loop whose trace stayed silent past the bound with no live engine session is quiet (`loop_quiet`): the watch logs that once and leaves it running, since silence alone never ends an attempt (DEL-R18). A loop whose process is gone is started again, and the lease on a claim lets the new loop take the old one's work safely. A loop the operator stopped with `dev-org stop` stays held: the run state in `loop_control` holds merging and board reads, even in a loop the watch started again.

## Sequence: the flow watch notices a falling merge rate

```mermaid
sequenceDiagram
    autonumber
    participant Loop as Board loop
    participant Flow as Flow watch
    participant Trace as Trace
    participant Gateway as GitHub gateway

    Loop->>Flow: Once per cycle
    Flow->>Trace: Read merges and attempt ends
    Trace-->>Flow: Merges per hour, draft share
    alt two low cycles in a row
        Flow->>Trace: flow.rate_dropped
        Flow->>Gateway: File a lesson issue for the cause
    else clear of the line again
        Flow->>Trace: flow.rate_recovered
    end
```

The flow watch (`core/observe/flow/flow`, wired beside the blockage check in `commands/work.py`) measures merges per hour over two hours against the last day (`rate.py`), and lanes standing idle (`lanes.py`). A fall is diagnosed from the trace (`diagnosis.py`), and each finding files or comments on a lesson issue (`response.py`). It only reads what is recorded; it never changes a check or a PR to raise the rate.

## Planned, not built

The specification still asks for these parts. Nothing in the running system offers them, so no diagram above draws them.

| Part | What it would do | Specification section that asks for it |
|---|---|---|
| Worker API | Workers on other machines fetch tasks, renew a lease and deliver checkpoints over a network API. Today the loop runs every lane on its own machine. | 7.1 Control plane and worker nodes; 10.1 Technology stack and operating model |
| GitHub webhooks | Issue and CI events pushed to dev-org. Today the loop polls the board and the CI runs through the gateway each cycle. | 3.1 Module boundaries; 10.1, the row "Queue and reliable delivery" |
| Rootless Podman sandbox | One container per attempt. Today each attempt runs in a worktree, guarded by the credential guard (`adapters/agents/credential_guard.py`). | 3.3 Execution environment and sandbox; 10.2 Integrations and first delivery |
| A2A adapter | External agent systems send tasks and messages. | Human and agent interfaces in part 3; 4 Startup and swappable integrations; acceptance test A71 |

The sections below draw rules from the specification that hold whatever runs them. Where they name a worker, a control plane or PostgreSQL, they show the specified design, not the running loop.

## Sequence: a human asks a voice app for insight

```mermaid
sequenceDiagram
    autonumber
    actor Human as Human
    participant Voice as ChatGPT Voice / Claude app
    participant MCP as dev-org MCP server
    participant API as API v1
    participant Auth as Identity and policy
    participant Query as Status and insight queries
    participant DB as Persistence / PostgreSQL

    Human->>Voice: "Why is the work stalled?"
    Voice->>MCP: Call relevant insight tool
    MCP->>API: Tool call with user identity and scoping
    API->>Auth: Check identity, role, and project access
    Auth-->>API: Allow read / deny
    API->>Query: Fetch status, timeline, and metrics
    Query->>DB: Read authorized data for project and time period
    DB-->>Query: Results with event and metric references
    Query-->>API: Structured insight and source references
    API-->>MCP: Result within the user's access
    MCP-->>Voice: Structured response with sources and data period
    Voice-->>Human: Explained response with source links
```

## Task life cycle

The diagram shows the authoritative operational states of a task as defined in part 5 of the specification. A wait condition can for example be a user response, an approval, a resource, or an external result. Resume creates at most one continuation for the same event and state.

```mermaid
stateDiagram-v2
    direction TB
    [*] --> Ready

    Ready --> In_progress: Assign and reserve (no open dependency, no file overlap)
    In_progress --> Waiting: Store condition and checkpoint
    Waiting --> Ready_for_reprocessing: Condition met
    Ready_for_reprocessing --> In_progress: Create one continuation

    In_progress --> Completed: Criteria verified
    In_progress --> Ready_for_reprocessing: Abort or retry after reconciliation

    Ready --> Paused_or_ended: Pause or end
    In_progress --> Paused_or_ended: Pause or end
    Waiting --> Paused_or_ended: Pause or end
    Ready_for_reprocessing --> Paused_or_ended: Pause or end
    Paused_or_ended --> Ready: Authorized resume
```

**Interpretation:** `In progress` means that one attempt has one active owner with a time-limited reservation and fencing token. The attempt and the reservation have their own life cycles; an expired lease is not a new task state. Before a new attempt or a continuation is started, uncertain external operations are reconciled and the old owner must be stopped or cut off from writing. The engine's conversation ID does not change the task state.

## Authorization flow

The tool profile determines what the client can discover, but does not by itself grant permission. Every call is assessed with verified identity and the concrete action and resource. An approval applies only to the original, unchanged basis.

```mermaid
flowchart TD
    A[Client call] --> B[Verify actor and context]
    B --> C{Identity valid?}
    C -- No --> X[Deny and log]
    C -- Yes --> D[Filter tool catalog]
    D --> E[Call with action and resource]
    E --> F[Check role, scope, and mandate]
    F --> G{Decision}
    G -- Deny --> X
    G -- Approval required --> H[Store scoped request]
    H --> I[Wait for response]
    I --> J{Approved and still valid?}
    J -- No --> X
    J -- Yes --> K[Re-evaluate with approval]
    K --> G
    G -- Allow --> L{External side effect?}
    L -- No --> M[Perform read or local action]
    L -- Yes --> N[Gateway checks mandate, lease, and evidence]
    N --> O{Check passed?}
    O -- No --> X
    O -- Yes --> P[Execute via adapter and log result]
```

## Access insight

Access insight is a read-only use case over identity and policy. One's own access can be inspected by the actor; insight into others requires special mandate. An advance assessment shows what the policy answers now, but does not grant permission for a later execution.

```mermaid
flowchart TD
    A[User or agent] --> B[REST, dashboard, or MCP]
    B --> C[Verify identity and context]
    C --> D[Read-only access request]
    D --> E{Own identity?}
    E -- Yes --> G[Fetch effective access]
    E -- No --> F{Has insight mandate?}
    F -- No --> X[Deny without revealing target]
    F -- Yes --> G
    G --> H[Evaluate with current policy]
    H --> I[Collect scope, conditions, and explanation]
    I --> J[Log insight and policy version]
    J --> K[Return readable response]
    K -. Advance assessment is not permission .-> L[Actual action is re-assessed]
```

The response can show action classes, resource scope, conditions, rationale, policy version, and evaluation time. It never shows credentials or secrets. Insight into other identities cannot be used to bypass project scoping.

## Lease and handover between nodes (planned)

This flow needs the worker API and worker nodes of the table above, so it is planned, not built. The sequence shows controlled movement between workers. The same fencing check applies when a lease expires or an old node returns after a network failure.

```mermaid
sequenceDiagram
    autonumber
    participant Old as Worker A / old owner
    participant CP as Control plane
    participant Store as Persistence and operations journal
    participant Gateway as Integration gateway
    participant Artifacts as Git / artifact store
    participant New as Worker B / new owner

    Old->>CP: Renew lease
    CP->>Store: Check lease
    Store-->>CP: Lease still valid
    CP-->>Old: Renewed
    Old->>CP: Request stop/checkpoint
    CP-->>Old: Stop safely
    Old->>Artifacts: Store work and checkpoint
    Old->>CP: Confirm stop and send link
    CP->>Store: Reconcile operations
    Store-->>CP: Result or waiting status
    alt Operations are safe to take over
        CP->>Store: Swap lease and token atomically
        Store-->>CP: New owner registered atomically
        CP-->>New: Task, checkpoint, token
        New->>Artifacts: Fetch and verify checkpoint
        New->>CP: Confirm takeover
        CP->>Store: Check owner/token
        Store-->>CP: Takeover valid
        CP-->>New: Continue the work
        New->>Gateway: Request side effect
        Gateway->>Store: Check mandate and token
        Store-->>Gateway: Allow or deny
        Gateway-->>New: Result or denial
    else Unknown outcome requires reconciliation
        CP->>Store: Invalidate token and set on hold
        Store-->>CP: No new owner or repeated submission yet
    end

    Old->>Gateway: Delayed call with old token
    Gateway->>Store: Check old token
    Store-->>Gateway: Rejected, owner has been replaced
    Gateway-->>Old: Denial, diagnostics only
```

## Self-improvement loop

The candidate runs with separate state and low-priority, interruptible capacity. Only an independent promotion service can activate changes within the standing framework; ordinary work continues under the active version.

```mermaid
flowchart TD
    A[Operational evidence] --> B[Change proposal and goal]
    B --> C[Check against external framework]
    C --> D{Within mandate?}
    D -- No or unknown --> E[Own decision queue]
    D -- Yes --> F[Isolated candidate]
    F --> G[Independent tests]
    G --> H{Invariants passed?}
    H -- No --> I[Reject candidate, active version continues]
    H -- Yes --> J[Replay historical and synthetic data]
    J --> K[Shadow mode]
    K --> L[Canary with security and flow measurement]
    L --> M{Criteria passed?}
    M -- No --> I
    M -- Yes --> N[Promotion service]
    N --> O[Blue/green, transfer lease]
    O --> P{Health check passed?}
    P -- No --> Q[Rollback, old version continues]
    P -- Yes --> R[Activate new version and log result]
    R --> A
```

## Diagram scope and remaining contracts

The diagrams show selected normal flows. Retry, expired lease, CI reconciliation, and unresolved external calls follow the normative rules in parts 3.2 and 5–7 of [the specification](../../dev-org-specification.md); they should not be copied in here as parallel rules.

The architecture decision for external mutations is closed: the core owns the use case and asks the gateway to perform the change; only the gateway calls mutating adapter operations. The GitHub issue sequence shows this flow.

The following versioned contract artifacts must be finalized before the corresponding planned adapter is implemented. The spec fixes the semantics; the routes, serialized schemas, and adapter-specific configuration values belong in these contracts.

| Contract artifact | Already fixed | To concretize before |
|---|---|---|
| Worker API (planned) | Claim, lease/fencing, checkpoint, result, stop, and handover rules in parts 5 and 7. | Worker adapter: operations, payloads, errors, authentication, idempotency, and retry response. |
| `Task`, `Attempt` and `Reservation` | Task, attempt, and reservation are separate concepts; life cycle and ownership rules are described in part 5. | Persistence and worker adapter: versioned fields, IDs, relations, and migration rules. They must not be merged into one state machine. |
| Checkpoint and artifact reference | Required checkpoint content, integrity check, and move principles in parts 5 and 7. | Artifact/worker adapter: reference schema, upload/download, retention, and error handling. |
| MCP tool catalog | Versioned groups, access rules, and use cases are described in parts 3.2 and 4. | MCP adapter: exact tool names, input/output schema, errors, and pagination where needed. |
| Board status mapping | Common statuses are `Ready`, `In progress`, `Blocked`, `In review`, and `Done`; unknown status automatically stops assignment. | Project setup/board adapter: concrete GitHub field IDs and alternate IDs, validated against the chosen project before activation. |

Availability of custom MCP servers in a particular voice app is a client/vendor limitation, not an open architecture decision. It is discussed in part 4; other compatible MCP clients use the same entry point.
