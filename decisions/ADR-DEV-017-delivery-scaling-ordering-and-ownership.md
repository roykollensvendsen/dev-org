# ADR-DEV-017: Deliveries scale only after trustworthy storage and one proven replay

How it is enforced: `tests/test_db_isolation.py`, `tests/test_check_trace.py`
and `tests/test_restart_recovery.py`.

## Status

Accepted. Decided by the project owner on 2026-12-01, as review
architecture/workflow recommendation S2 from the operator-insight review.

## Context

The operator-insight review recommended a strict order for the next pass:
restore trustworthy storage first (a disposable test database so verification
cannot destroy operational history), then prove one observable delivery and
its replay across a control-plane restart, and only then add a second
concurrent delivery — once both can be distinguished across restart.

The current state before this record supports that order:

- **Trustworthy storage landed first (C1).** The disposable PostgreSQL
  database for verification is merged (issue #166, tests pinned in
  `tests/test_db_isolation.py`): destructive setup refuses the operational
  `devorg` database by name, and each PostgreSQL test module provisions its
  own disposable database. `dev-org check` can no longer lose a live
  delivery's trace rows (issue #167, `tests/test_check_trace.py`), and the
  delivery entry takes a durable per-issue lease so a restart or a concurrent
  worker cannot start a second delivery for the same issue (issue #168, the
  durable operations journal, `tests/test_delivery_entry.py` and
  `tests/test_restart_recovery.py`).
- **The board loop already delivers one eligible issue at a time**
  (`BoardLoop.run_once`), so there is not yet a second concurrent delivery to
  anchor. This record makes the point at which that becomes safe explicit.
- **The modular-monolith ownership map is followed in the code that exists:**
  the scheduler owns assignment and fencing (`Scheduler.next_ready`,
  ADR-DEV-010/016), the runner owns attempt transitions
  (`DeliveryRunner.deliver`), the engine adapter owns engine-specific session
  access (`agents/session_history.py`, ADR-DEV-015), and the state layer owns
  ordered events and queries (`state/store.py`). The terminal (`follow`,
  `work-view`) and the insight interfaces (`queue_insight`, MCP) both consume
  that same projection through the store protocol.

## Options considered

- **Add a second concurrent delivery now, while the order is unproven.**
  Rejected: the review's whole point is that a second concurrent delivery
  must not be attempted before (a) storage is trustworthy and (b) one
  delivery's observable journey plus its restart replay is proven. Doing it
  first would make features #167-#170 hard to attribute and would reintroduce
  the concurrency the review warns about before its precondition holds.
- **Treat "one delivery proven" as a code review alone.** Rejected: the
  acceptance needs an observable journey — a real delivery seen in tmux and
  its same-attempt history recovered after a control-plane restart — not just
  green tests. Recording the ordering as a decision, rather than promising it
  in prose, pins the sequence and the ownership so later fixes land in it.
- **Defer the whole recommendation.** Rejected: the risk is that a second
  worker or a concurrent loop lands before the storage/or replay guarantee is
  in place. Recording the ordering and ownership now costs little and makes
  that regression visible and reviewable.

## Decision

Delivery scaling is ordered by the review's S2, and recorded as a constraint
rather than left to whoever writes the next loop:

1. **Trustworthy storage before concurrency.** A second concurrent delivery
   is not attempted until the disposable-database isolation of issue #166 is
   merged and run by both `dev-org check` and CI. That is the gate.
2. **One delivery, then replay, then a second.** Before a second concurrent
   delivery is added, one real delivery must be observed (its engine session
   and event rows visible in tmux/`follow`) and its same-attempt history
   recovered after a control-plane restart, matching issues #167-#170 and the
   review's H2/H3 outcomes.
3. **A second concurrent delivery only once both can be distinguished across
   restart.** The second delivery is added only when the durable store can
   tell the two attempts apart after a restart — not by process-local state.
4. **The ownership map is fixed.** The scheduler owns assignment and fencing;
   the runner owns attempt transitions; the engine adapter owns
   engine-specific session access; the state layer owns ordered events and
   queries. Both the terminal and the insight interfaces consume the same
   projection through the store protocol.
5. **Discipline while this runs:** serialize changes to the event schema,
   give each delivery its own worktree and each integration-test worker its
   own database, configuration directory, and tmux socket, run the combined
   pilot on the exact revision intended for merge, and label simulated,
   locally observed, and CI results separately in any report.

## Consequences

- A future change that starts two deliveries, or that moves an ownership
  responsibility between layers, now has a recorded gate it must satisfy and
  a map it must not violate. `tests/test_architecture.py` enforces the
  placement half; this record makes the *ordering* half explicit.
- Recording as a decision means the ordering is stable to review, not an
  aside in a changelog.
- What gets worse: the project is deliberately single-delivery for now. A
  second concurrent delivery is delayed until its trust and replay
  preconditions are met, which postpones higher throughput until the
  observable journey is proven.

## Related

- `decisions/ADR-DEV-010-scheduler-classes-budgeted-throttling.md`,
  `decisions/ADR-DEV-011-module-placement-follows-responsibility.md`,
  `decisions/ADR-DEV-012-core-depends-on-contracts-not-concretes.md`,
  `decisions/ADR-DEV-015-insight-and-steering-through-engine-surfaces.md`,
  `decisions/ADR-DEV-016-delivery-entry-durable-lease.md`.
- `src/dev_org/core/board/loop/scheduler.py`, `src/dev_org/core/delivery.py`,
  `src/dev_org/core/board_loop.py`, `src/dev_org/adapters/agents/session_history.py`,
  `src/dev_org/foundation/state/store.py`.
- `tests/test_db_isolation.py`, `tests/test_check_trace.py`,
  `tests/test_delivery_entry.py`, `tests/test_restart_recovery.py`.
- Issues #166-#170 and the operator-insight review.
