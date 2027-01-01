# ADR-DEV-025: Two delivery lanes run in parallel inside one loop

How it is enforced: `src/dev_org/core/board/loop/board_loop/tests/test_board_loop_fill_lanes.py` and
`src/dev_org/core/board/loop/board_loop/tests/test_restart_keeps_lanes_busy.py`.

## Status

Accepted, t-GH-463 (issue #463), 2026-12-09: the loop starts a second
delivery while the first is in flight, bounded to ``max_concurrent`` lanes
(two per DEL-R15).

## Context

The loop (``BoardLoop``) had delivered one issue to completion before
starting the next: each cycle ``run_once`` ran ``deliver`` synchronously and
returned only once the PR was open or the attempt failed. The rig has two
qualified engines and disk to spare, and the spec already allows two
deliveries to be ``running`` at once when their expected files do not overlap
(DEL-R15). The interference gate (issue #335) and the durable per-issue lease
(ADR-DEV-016) already stop two workers from touching one file or owning one
issue; the parallel worktrees (ADR-DEV-020) isolate each delivery's checkout.
What was missing was the loop actually starting a second delivery while the
first was still moving.

The design note on the issue records the deliberate decision: parallelism
lives *inside* one loop per program (so the interference gate and lease are
checked globally), there is no "max one loop" on purpose, and the real safety
is the per-issue durable lease. A per-machine loop lock is deliberately not
built until there is evidence a second loop can actually start.

The delivery runner's ``deliver`` contract is synchronous and blocking: the
loop cannot hold a delivery "running" across cycles without running the
worker off the selection thread. Only a lane thread makes a real second
delivery start while the first is in flight.

## Options considered

1. **Do nothing — keep one delivery at a time.** Rejected: DEL-R15 already
   permits two, the rig has idle capacity, and no code change was needed to
   make two deliveries independent (worktrees, lease, gate all existed); the
   miss was the loop's rhythm.
2. **A second, independent loop for the second delivery.** Rejected by the
   issue's design note: two loops over one program cannot globally guarantee
   that two deliveries never touch one file, and the note explicitly defers
   any per-machine loop lock.
3. **Run each started delivery on its own lane thread, selected by the one
   loop.** Chosen: the loop keeps a single selection head, applies the
   interference gate over every lane's files and the capacity bound, and
   starts each delivery on a lane thread. A lane finishing frees its files
   and its slot, so the next cycle can start a following delivery. The lone
   ``run_once`` surface (the one-pass ``work``/``start`` entries) stays
   synchronous; only the periodic ``run`` uses lanes.
4. **Run deliveries concurrently in-process from a worker pool.** Rejected as
   heavier than the lane model needs: the bound is small (DEL-R15's two), the
   loop already owns ``running_files``/``running_issues`` for the gate, and a
   general pool would add an abstraction without a second real user.

## Decision

``BoardLoop`` gains a ``max_concurrent`` bound (default 2). Its periodic
``run`` keeps one selection head but starts each chosen delivery on its own
lane thread, so a second delivery starts in parallel while the first is in
flight, exactly when the board holds a second eligible issue whose expected
files do not overlap the lanes in flight (issue #335). ``max_concurrent``,
the interference gate, and the durable per-issue lease together bound the
parallelism: never more than the bound in flight, no two deliveries touch one
file, no two owners of one issue, and a restart cannot double-start either
lane. The ``loop.picked`` and ``loop.delivered`` events name the lane. The
one-pass ``run_once`` surface keeps its synchronous, single-delivery
behaviour, untouched by concurrency.

## Consequences

- Cheaper: two independent deliveries ship at once on a machine with two
  engines, instead of serializing; the interference gate holds overlapping
  work and the capacity bound a third.
- Costs: deliveries now run on threads inside the loop process, so the
  `loop.failed` path runs on the lane thread and releases its files from a
  worker; the loop joins every lane before it returns, so a bounded one-shot
  still shows its deliveries done.
- Gets worse: the loop can now hold a lane busy for the full length of a
  delivery, so a job that needs all of the machine competes with a second
  lane; the declared-file gate remains best-effort against an engine that
  touches files the issue did not name (the worktree isolation remains the
  real protection, ADR-DEV-020).
- Does not build: a per-machine loop lock (the design note defers it until
  there is evidence a second loop can start), and any more than
  ``max_concurrent`` lanes.

## Related

DEL-R15 (two running deliveries, files disjoint), ADR-DEV-016 (the durable
per-issue lease, unchanged), ADR-DEV-020 (parallel worktrees, the isolation),
ADR-DEV-023 (the scheduler principles this lane is subject to), issue #335
(the interference gate), issue #225 (graceful stop — the loop still stops
between cycles and lets an in-flight delivery finish).
