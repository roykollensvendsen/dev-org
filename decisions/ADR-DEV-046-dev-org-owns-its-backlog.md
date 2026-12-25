# ADR-DEV-046: dev-org owns its backlog, and trackers show it

How it is enforced: not by a test of its behaviour yet, since nothing is built.
`tests/test_mandatory_step1_registry.py::test_evidence_keys_match_the_canonical_spec_set`
holds the acceptance cases A89 to A93, listed there as not delivered. The last
step removes that entry, and from then on each case needs its own test.

## Status

Accepted by the owner on 2026-12-25. The owner chose the direction that day:
dev-org is decoupled from the tracker, a tracker mostly shows the work, and
people outside can still add issues of their own.

## Context

A *tracker* is a tool that lists work: GitHub Issues, Redmine or Linear. A
*task* is one piece of work in dev-org's own database.

Today GitHub is the authority for what a task says, its priority and its
status. The loop reads the open issues at each look and picks from them. The
database holds the dependency graph, reservations and events. So dev-org
cannot work without GitHub, and moving to another tracker means moving the
work itself.

There is one contract for trackers, `BoardAdapter`. GitHub and local files fit
it. The Redmine adapter works on a store in memory, not on a real server, and
there is none for Linear.

Open decision OD-DEL-8 asks where the truth about work lives. Its default is
GitHub, git and the log, and no fourth place.

## Options considered

- **GitHub stays the authority, as today.** Nothing has to be built, and there
  is one place to look. Rejected: dev-org stays tied to one tracker, and stops
  when it cannot be read.
- **Each kind of data has its own owner.** The database would own the
  dependencies, and GitHub the text, priority and status. Rejected: it is less
  work, but a change of tracker still moves the work.
- **Two-way sync, where the last writer wins.** Rejected: an edit in one place
  can silently undo an edit in the other, and nobody can say which is right.
- **The database owns the tasks, and trackers show copies (chosen).**

## Decision

dev-org's database is the authority for every task: its text, priority, status
and dependencies. The tasks are kept as one graph: each task is a node that
carries its content, and an arrow says that one waits for another. A tracker
gets a copy of each task through its adapter, and the copy is made right again
when it differs. An issue somebody outside wrote waits in an inbox, and
becomes a task only when the owner accepts it; the task then holds its own
copy of the text. Code, pull requests and CI results stay with the code host,
which is chosen separately from the tracker. The whole history of tasks is
copied into the database, closed ones included, with a copy to read of each
pull request. For tasks, this takes the alternative in OD-DEL-8: a state store
is the authority. The plan is in
[docs/design/own-backlog.md](../docs/design/own-backlog.md).

## Consequences

- A change of tracker connects one more adapter, fills it, and lets go of the
  old one. The tasks stay where they are and keep their own ID.
- The loop can pick work while the tracker is down. It still needs the code
  host to open and merge pull requests.
- Text from outside reaches an engine only through the owner's yes, and an
  edit made afterwards does not change the task.
- Why something was done can be looked up without GitHub, and old issue and
  pull request numbers still lead somewhere.
- Worse: comments by many people come along. They are marked as untrusted, and
  every place that hands history to an engine must respect the mark.
- Worse: the database becomes the only full copy of the work. Losing it loses
  the backlog, so a tested backup must exist before it takes over.
- Worse: editing a task in the tracker no longer works. The edit is reported
  and written over. The owner changes tasks through an agent, a command or the
  terminal view.
- Worse: there is more to build and run than today: a queue for each tracker,
  a comparison and an inbox.
- Every agent that writes issues with GitHub's own tool must use a dev-org
  command instead, before the database takes over.
- The operator pages describe GitHub as the place that decides. BOARD-R1,
  BOARD-R13, BOARD-R20, BOARD-R39, BOARD-R42, BOARD-R43 and DEL-R39 must
  change, and so must DEL-R8, DEL-R27 and DEL-E15, which rest on OD-DEL-8.
  Each changes in the step that moves its behaviour, so the pages stay true.
- The step where the database takes over is hard to undo. Before it, GitHub
  still decides and the record can be dropped at little cost.

## Related

- [The specification](../dev-org-specification.md), sections 3, 4, 8 and 10.
- [The board, issues and slices](../spec/surfaces/board-and-issues.md) and
  [what one delivery promises](../spec/delivery.md).
- ADR-DEV-043, which gives the core the contracts its adapters fulfil.
- ADR-DEV-044, which lets a tracker adapter come from a plugin.
