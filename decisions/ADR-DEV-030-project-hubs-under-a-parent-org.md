# ADR-DEV-030: One hub per project under a small parent, places the owner chooses, moving at four levels, and one core behind thin interfaces

How it is enforced: the rule that the terminal view is built on Textual with
Rich is held by
`tests/test_architecture.py::test_the_terminal_view_is_a_textual_app_and_reads_no_keys_by_hand`,
which refuses hand-read keys in the view and an app without Textual; the old
key loop of `dev-org top` stays its one listed exception until issue #1239.
Its declared imports are held by
`tests/test_architecture.py::test_the_terminal_view_declares_its_uses_and_keeps_to_them`.
The hubs, places and moves are not built yet; each slice names its own test
here when it lands.

## Status

Proposed. Written on 13 December 2026 from the owner's wishes of that day.
Nothing here is built. The owner will try a manual demo of the terminal view
against made-up data before any slice is picked; the backlog issues that
carry this record wait for that.

It amends [ADR-DEV-024](ADR-DEV-024-rented-machine-sandbox-bundle-transport.md)
where that record keeps all trust on the one hub: a hub may now itself run on
a rented machine the owner allows.

## Context

Today dev-org is one loop on the owner's laptop, working on one project:
dev-org itself. The loop, its watch, the log store and the working copy all
live there. When the laptop sleeps or fails, the whole organisation stops,
and that has happened several nights running.

On 13 December the owner asked for four things:

- dev-org should work on several other projects, not only on itself and its
  next generation.
- The organisation should grow to hundreds of machines over time.
- It should not all go down when something happens to the laptop. A part of
  the organisation should be able to run on its own machine in the cloud,
  "more independent, and probably more robust".
- Sessions, groups of sessions and whole organisations should be easy to
  move between the machines available. Where each part runs is the owner's
  choice: a machine on the home network, a TEE machine with Intel TDX at
  TrajRL, a Cathedral room, or anywhere else. TrajRL and Cathedral are
  places that run machines, not machines.

The owner also asked that agents and scripts can do everything a person can
do in the planned terminal view, through plain commands and through an MCP
server, which is the protocol agents use to call tools.

## Decision

### A parent and one hub per project

- **The parent** is small. It holds the list of hubs and where each runs,
  shares out budgets and caps, decides which version of dev-org each hub
  runs, and gathers what waits on the owner into one view. It never steers
  the work inside a hub.
- **A project hub** serves exactly one project, as DEL-R9 already demands of
  a hub. It has its own loop, log, board, keys and money caps. When the
  parent is down, a hub works on inside the caps it last received and
  reports later.
- **dev-org is a hub like the others.** So is its next generation, built
  beside it until the owner switches (OD-GEN-3).

### Places are equal, and the owner decides

- A place is anywhere machines run. No place is fixed to one role.
- For each place the owner sets what it may run: hubs, sessions, or both.
  A move that breaks the owner's setting is refused, with the reason.
- A hub's keys go to a TEE machine only after dev-org has checked its TDX
  attestation, the machine's proof of what it runs. On a place the owner
  marks trusted, such as the home network, no attestation is asked.
- A hub is never ended to hold a money cap the way a session is. Near the
  cap it is moved, or the owner is told.
- A hub's log is copied to another place as it is written, so a machine
  that vanishes does not take the log with it.

This changes DEL-R57, which today keeps secrets off every rented machine.

### Moving at four levels, with one mechanism

- **A session** stops between two engine turns, commits and pushes its
  work, writes a handover note, and starts again elsewhere from the branch
  and the note.
- **A group** is the same move for each session that matches one rule, such
  as "every session of one project on one place".
- **A hub** stops at a cycle boundary; its log is moved; it starts on the
  new machine and goes on from its log.
- **The whole organisation** is every hub moved, and the parent last.
- **One copy at a time.** Every session and every hub holds a lease with a
  time limit, the same kind ADR-DEV-016 gives a delivery. The old copy
  gives the lease up before the new one starts.
- **Moving and rescue are the same mechanism.** When a machine stops
  answering, its leases run out, and the parent starts its hubs and
  sessions elsewhere from their logs and checkpoints. The view says what
  was lost.

### Versions per hub

Each hub runs a released version of dev-org, never what was just merged. A
new release reaches one hub first, and the rest once it has held. Any hub
can go back at once. This is where #731 and DEL-R58 lead.

### One core, three thin interfaces

- **Commands with `--json` come first.** Every screen of the terminal view
  is a command whose JSON has a fixed, versioned format, as the log has
  `dev-org.event.v1`. Exit codes are fixed. A command never asks a question:
  `--dry-run` shows, `--yes` acts, and an action only the owner may take is
  never done by `--yes`.
- **The MCP server** gives agents the same commands as tools, and the views
  as resources they can subscribe to. dev-org already has one, with its own
  identity check and access levels by role (epic #84); this extends it
  rather than starting a second. Its new tools start read-only. A tool that
  changes something is switched on per agent and per project. It calls the
  core the way the commands do, and the core never knows it exists
  (ADR-DEV-011, ADR-DEV-012). A test checks that every command has a tool.
- **The terminal view, `dev-org top`,** is built on Textual with Rich. Every
  key runs a command and shows which. It reads the same view models as
  `status`, the JSON and the voice bridge, so they cannot disagree.

### Scale

Views summarise per place and per project, and list what needs attention
first. A machine's sign of life is one time per machine, never a line in
the log.

## Alternatives considered

- **One dev-org for every project.** One scheduler shares machines and
  caps, and there is one place to look. But one fault stops every project,
  a bad merge into dev-org reaches every project at once, and the laptop
  stays a single point of failure.
- **One independent dev-org per project.** A fault stays in one project.
  But the instances compete for the same rented machines and caps without
  knowing of each other, and the owner watches many loops and many watches.
- **Several projects on one hub** (the alternative of OD-BOX-2). Kept out:
  it brings the first alternative's single point of failure back.

## Consequences

- More parts to keep running, at least one server to pay for, and keys to
  share out with care.
- In return no single machine can stop the organisation, and it can grow
  to many projects and hundreds of machines.
- OD-BOX-2 is settled on its default, one project per hub, with several
  hubs under a parent. OD-LOG-6 is settled as both: a hub's views show one
  project, and the parent's views write each issue as `shop#13`.
- OD-DEL-12 stays open. If the owner chooses levels of autonomy, each hub
  holds its own.
- The design principles of the views join the principles of the
  specification (P11 to P15), and the design draft is cited from there.

## Order

Each step can be proved on its own, and the cheapest proof comes first.

1. The commands and their JSON format.
2. Read-only tools for every command in the MCP server.
3. `dev-org top` for one hub.
4. MCP tools that change things, with limits per agent and project.
5. A hub for a test project on another machine, with its own log.
6. Leases, so one copy runs.
7. Moving one session, then a group, then a hub.
8. The parent's view of every hub.
9. Versions per hub, one hub first.

The board holds these as issues; this list is not kept up to date here.
