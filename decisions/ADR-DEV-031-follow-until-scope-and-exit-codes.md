# ADR-DEV-031: follow waits on an issue; exit codes stay the six of CLI-R6

## Status

Proposed. Part of epic #776 (slice t-GH-778). Written on 14 December 2026, from
the slice's own acceptance criteria and the demo-gating note ADR-DEV-030
records. This slice is gated on the owner's manual demo of the terminal view,
per its body and epic #776; the interface decisions below hold until the demo
settles them.

## Context

An agent that waits for a pull request to merge polls again and again, as the
supervising session does every 15 minutes today. The slice asks for
`dev-org follow --json --until <state> <issue>`, one event per line, which
exits 0 when the issue reaches the state or a fixed non-zero code when it ends
in another (P7, P15). It also asks that every command exit 0 when it did what
was asked, 1 when it refused, and 2 when it waits on the owner.

The second demand collides with the built contract. `cli_shell.Exit` (CLI-R6,
`built`) is a closed set of six codes — 0 done, 1 failed, 2 usage, 3
unreachable, 4 not allowed, 5 not built — pinned by `checked()`, the spec
examples (exit 2 means "typed wrongly" in CLI-E13) and many tests. Collapsing
those five failure meanings into 1 and redefining exit 2 from "usage" to "waits
on the owner" is a destructive, cross-cutting change to every command's return
value that contradicts CLI-R6 and the current help epilog. The slice body and
epic #776 say no child is marked ready until the owner says the demo has
settled the design; the redesign of the whole exit-code surface is exactly the
kind of choice that costs more to reverse than to take.

## Options considered

- **Do nothing.** Leaves the supervising session polling every 15 minutes, and
  scripts still unable to wait on an issue. Rejected: the wait itself is easy
  to deliver and is the slice's point.
- **Rewrite the whole exit-code contract to 0/1/2 now.** Breaks the built,
  tested CLI-R6 contract, the spec's closed six-code table and the examples,
  and every command's help; reverses expensively and touches most commands.
  Rejected for this slice: it is the part the owner's demo is meant to settle.
- **Deliver `follow`'s wait-to-state within the six codes, keep the rest.**
  The wait returns 0 on reaching the state and a fixed non-zero (1) when the
  issue ends in another, both already members of the closed six-code set. A
  stored fixture proves the merge ending. No command outside `follow` changes.
  Chosen.

## Decision

`follow` gains a state-wait mode: with `--json` and `--until-state <state>` it
reads the issue's events, prints one `dev-org.event.v1` record per line, and
exits 0 when the issue reaches the state or 1 (a fixed non-zero, within the
six-code set) when the issue ends in another state before reaching it. The flag
is `--until-state`, distinct from the existing time-lookback `--until`, so the
two meanings do not overload one option. The six-code contract of CLI-R6 and
every other command stay untouched; a later slice that the owner's demo settles
may collapse the exit-code surface, and this record is the place it is noted.

## Consequences

- A script can now wait on an issue's merge: one process, one event stream, a
  clear exit code, no polling by the caller.
- The literal `--until <state>` spelling is not used; the state goal is its own
  `--until-state` flag until the demo settles the interface. The reported
  criterion is met in intent (state wait, exit 0/non-zero) rather than flag
  name, and this is flagged in the delivery.
- The global 0/1/2 exit-code redesign is left for the owner's decision. This
  slice does not roll it out.

## Related

- `spec/README.md` principles P7 and P15.
- `decisions/ADR-DEV-030-project-hubs-under-a-parent-org.md`.
- `spec/surfaces/command-line.md` CLI-R6 (six codes), CLI-R35 (JSON errors).