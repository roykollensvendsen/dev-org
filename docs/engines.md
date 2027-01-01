# Agent engines: capabilities and how they are enforced

Issue #12 (step 2) qualifies Claude Code against the same `AgentAdapter`
contract (section 4.1) as OpenCode. This page records what each engine
actually supports, emulates, or lacks, as reported by the adapters, and how
a capability that is not really enforceable is kept honest. The same
information is machine-readable from `report_capabilities()` and checked by
the contract tests.

## The engines

| Engine | Adapter | Auth model (section 10.3) |
|---|---|---|
| OpenCode | `OpenCodeApcAdapter` (ACP, primary), `OpenCodeHttpAdapter` (HTTP fallback) | the user's configured provider APIs (chutes, openrouter, anthropic) |
| Claude Code | `ClaudeCodeAdapter` (official Agent SDK over the unmodified CLI) | the user's native `claude.ai` subscription login; no `ANTHROPIC_API_KEY` (A51) |
| Codex | `CodexAdapter` (unmodified CLI over `codex exec --json`) | the user's qualified ChatGPT plan login; no `OPENAI_API_KEY` (A50) |
| Hermes | `HermesApcAdapter` (ACP stdio server) | the engine's own configured provider access; a documented fourth engine (ADR-DEV-009) |

## Which engine the loop runs for an issue

The loop that works the board runs the configured engine (`engine` in the
settings, OpenCode by default) for every issue, except when the evidence
sends the issue to Claude Code (issue #941):

- the issue carries the label `engine:claude-code`, so the operator sent it
  there directly (see the next section); or
- the issue's last attempt with the configured engine ended unfinished,
  because time ran out or criteria stayed unmet. The next attempt runs on the
  same issue branch, so it builds on the work that attempt kept. An attempt
  that failed on a fault shared with other deliveries, such as a refusal
  before the engine started, is not counted.

Claude Code runs on the operator's subscription, so its loop attempts are
counted per day against `[claude_code] attempts_per_day` in
`~/.config/dev-org/config.toml` (3 when not set). At the cap the loop runs
the configured engine instead. Each choice is traced as `loop.engine_chosen`,
naming the engine and why it was chosen. The attempts and their endings are
kept in `engine-attempts.jsonl` in the state folder.

When the configured engine is away, Claude Code can take its simple issues
on a cheaper model. The configured engine is away when `[lanes]` gives it no
lane, or when its provider account is out of credit (issue #5262). Set the
model in `~/.config/dev-org/config.toml`:

```toml
[claude_code]
simple_model = "haiku"
```

An issue that would have gone to the configured engine then starts in a
Claude Code lane on that model. Its `loop.engine_chosen` says why the
configured engine is away and names the model. A `model:<name>` label still
wins. When the configured engine has lanes and credit again, its issues go
back to it. Without `simple_model`, Claude Code runs them on its default
model (issue #5312).

## Send an issue to Codex

Codex runs on the operator's own ChatGPT plan login, the one
`codex login status` reports; dev-org never sets or reads `OPENAI_API_KEY`
(A50). To have Codex deliver an issue, put the label `engine:codex` on it.
The loop then delivers it the same way as an issue for Claude Code: Codex
commits its own work on the issue branch, and each commit names
`Engine: codex`. When the `[lanes]` table counts lanes per engine, give
Codex one too (`codex = 1`), or the label names an engine without lanes.

- **The cap.** Codex has its own attempts per day, counted apart from
  Claude Code's: `daily_attempts` in the `[codex]` table of
  `~/.config/dev-org/config.toml`, 20 when not set. At the cap the loop runs
  the configured engine instead, and `loop.engine_chosen` says so.
  Change the cap there, for example:

  ```toml
  [codex]
  daily_attempts = 10
  ```

- **The version.** The adapter is pinned to Codex CLI 0.180.0. A delivery
  refuses to start, saying both versions, when `codex --version` reports any
  other.
- **The usage.** The Codex CLI reports no billable count, so a delivery's
  usage shows as unknown, never as zero.
- **Escalation.** Codex is not where the loop escalates: an unfinished
  attempt still goes on to Claude Code.

## Send an issue to one engine with a label

The label `engine:<name>` on an issue says which engine must do it. It works
the same for every engine that has lanes, for example:

- `engine:opencode`: the issue starts only on an OpenCode lane, the engine
  DeepSeek runs on. An OpenCode lane on a rented place counts too.
- `engine:claude-code`: the issue starts only on a Claude Code lane.

While every lane of that engine is busy, the issue waits, and the trace says
which engine it waits for. An issue without such a label takes any lane.

The loop does not start an issue whose label it cannot follow: one that names
an engine without lanes, or two engine labels on one issue. The reason stands
in the trace as `loop.skipped`, and in `dev-org show <issue>` on the row
`engine`. Correct the labels, and the next look picks the issue.

The label wins over the limits in the next section, and over an earlier
attempt that engine left unfinished. It never wins over a daily cap. When
OpenCode has spent `[opencode] usd_per_day`, the issue waits until the next
day in Oslo.

When `[lanes]` counts no engine on the hub, the engines that can be named are
the configured one, `claude-code`, and any with lanes on a rented place. There
the cap `[claude_code] attempts_per_day` still sends an issue labelled
`engine:claude-code` to the configured engine once it is reached.

The label chooses an engine, not a model inside it. Only a person sets it to
choose; dev-org puts `engine:claude-code` on some issues it writes itself.

## Which issues an engine's lane may take

When `[lanes]` counts lanes for more than one engine, an issue without an
engine label takes a free lane of any engine, in the order the table names
them. A written rule can keep an engine to the work that suits it
(issue #4472). `[lane_rules.<engine>]` sets two limits for one engine:

- `highest_priority`: the most important priority it may take. `prio:0` is the
  most important, and an issue without a priority label counts as 9.
- `max_expected_files`: the most files an issue may name under its expected
  files. An issue that names none is of unknown size, so it is refused too.

This project gives `opencode` only priority 2 and lower, with at most 3
expected files:

```toml
[lanes]
claude-code = 4
opencode = 2

[lane_rules.opencode]
highest_priority = 2
max_expected_files = 3
```

An issue outside an engine's limits waits for a lane of another engine. An
engine whose own attempt at an issue ended unfinished or with failed checks
does not get that issue again while another engine that has not failed it has
lanes. A fault shared with other deliveries is not counted, as above. Without
`[lane_rules]` every engine may take every issue, as before.

The trace says `loop.engine_refused` once for each issue, engine and rule that
refused it, and `loop.engine_rule` names the rule that let the chosen engine
take the issue. The limits are a first guess from a small number of pull
requests, so change them here when the merge counts per engine say otherwise.

## Lanes on a rented place

A lane runs one delivery at a time. `[lanes]` counts the hub's own lanes per
engine, and `[lanes.trajrl]` asks for lanes on machines rented at TrajRL:

```toml
[lanes]
claude-code = 4

[lanes.trajrl]
opencode = 2

[trajrl]
program = "~/.local/bin/trajrl"
launch_policies = ["<a policy a person has measured>"]
sign_in_expires_at = 2027-01-31T00:00:00Z
passphrase_file = "~/<the file with the disk key's passphrase>"
usd_per_day = 10.0
size = "large"
```

A delivery on such a lane is the one `dev-org deliver --place trajrl` runs, with
the same `[trajrl]` settings and checks. It rents a machine of its own, delivers
there and gives the machine back. The loop makes the checks before it picks an
issue. A refused check closes the place for 10 minutes, and the trace says why
as `place.refused`. The work never moves to the hub instead.

The trace names each machine as `place.rented` and `place.returned`, and
`dev-org places` shows the lanes and the machines. A machine left running by a
process that died is given back when the next loop starts.

Before each merge pass, the loop also ends every machine that this dev-org made
but has no `place.rented` row for, and writes `place.returned` with the reason.
The start of a machine's name says which dev-org made it, so several hubs can
share one account. When TrajRL or the trace cannot be read, nothing is ended,
and `place.unread` says why, once.

The hub's memory still bounds the hub's own lanes. An engine that runs on the
owner's login, such as Claude Code, never gets a lane on a rented place.
Paid runs stay off until `DEVORG_PAID_RUNS=on` is set.

## Capability report (as enforced, not assumed)

`Capabilities` states one of `supported`, `emulated`, or `unavailable` per
capability; a missing capability leads to another qualified choice or a
concrete blockage, never a silent "supported" (section 4.1).

| Capability | OpenCode (ACP/HTTP) | Claude Code | Codex | Hermes (ACP) | Notes |
|---|---|---|---|---|---|
| start | supported | supported | supported | supported | a pinned session/thread per attempt; a repeated start cannot create a second owner |
| events (follow run) | supported (stream-json / SDK) | supported (transcript) | supported (JSONL exec events) | supported (ACP) | `follow_run` reads what the engine recorded; no model replay |
| interruption | supported | supported (SDK `interrupt`) | supported (CLI stop) | supported (ACP) | a received interrupt is not a confirmed termination; the adapter reports the stop |
| resume | supported | supported (SDK `resume` by session id) | supported (`codex exec resume <thread_id>`) | supported (ACP) | the conversation lives in the engine's own session store |
| approval flow | unavailable | unavailable | unavailable | unavailable | policy and the gateway decide approvals, not the engine (section 3.2) |
| delegation | unavailable | unavailable | unavailable | unavailable | internal subagents stay within the same mandate; organization tasks go through dev-org |
| usage measurement | unavailable | unavailable | unavailable | unavailable | the CLI exposes no billable count, so usage is shown as unknown, never as zero |

## How each claim is enforced

- **The same contract runs against every engine.** `test_agent_adapter_contract.py`
  parametrizes the capability, protocol-conformance, and message-delivery
  cases over all three adapters; `test_engine_independence.py` drives the
  same pilot-workflow line and the same mandate through each (A17,
  A19-A22).
- **A missing capability is never claimed as supported.** The contract test
  asserts `caps.something_unknown == "unavailable"`, so a capability that
  does not exist cannot be reported as present.
- **Usage is honest.** Every adapter reports `usage_measurement =
  "unavailable"`; the core must show unknown usage as unknown, per section
  4.1. A hard usage cap only starts work when the chosen combination can
  enforce it or an approved conservative limit applies.
- **Claude Code's A51 property is verified live.** The contract suite's
  live test runs a real turn under the native login (it skips when the
  engine is not reachable), asserts the environment carries no
  `ANTHROPIC_API_KEY`, and asserts the adapter holds no credential state.
- **Codex's A50 property is verified live.** The contract suite's live test
  removes `OPENAI_API_KEY` from the environment and runs a real turn, so
  only the ChatGPT plan login can have answered; it skips when the engine
  is not reachable or has no login (as in CI).
- **Hermes answers through its own ACP server.** The contract suite's live
  probe starts a real turn through the `hermes-acp` server and skips when
  the engine is not installed or reachable (as in CI).

## What is still live, and where it runs

- A real end-to-end delivery with each engine (A17's full loop) is the
  handover's job (#13) and runs against the qualified engine where it is
  installed; the deterministic contract and engine-independence tests run
  in CI.
- Codex message delivery into a live session uses the CLI's queue surface,
  which is not yet qualified; the adapter raises clearly rather than
  pretending a message was delivered.
- Rootless Podman sandbox probes (A20/A40) are `live`-marked and run where
  `podman` is installed, as in the step-1 registry.
