# ADR-DEV-023: The delivery scheduler borrows the kernel scheduler's principles, not its mechanics

How it is enforced: `src/dev_org/foundation/state/tests/test_scheduler.py` and
`src/dev_org/core/board/loop/board_loop/tests/test_board_loop_fill_lanes.py`.

## Status

Accepted by implementation. Design for issue #335 (epic #198), informed by
the operator's observation that the sequencing questions resemble CPU
scheduling in the Linux kernel.

## Context

The delivery loop picks one eligible issue per cycle. The operator raised
three questions in sequence: (1) when the highest-priority issue is blocked,
should lower-priority independent work slip through? (2) should a
higher-priority issue that becomes startable jump the queue at the next
selection? (3) should dependencies and file interference between issues be
clarified before the organisation starts them? Each is a scheduling question
the Linux kernel has answered with forty years of field experience, so the
design should borrow the *principles* — while staying honest that a delivery
is not a runnable thread: minutes long, externally visible (PR, CI), and
expensive to interrupt.

The kernel facts this ADR draws on, as sources: the CFS/EEVDF scheduler
(kernel 6.6, Peter Zijlstra: "Earliest Eligible Virtual Deadline First" —
a task is eligible when its virtual time has reached its expected share, and
the scheduler picks the eligible task with the earliest virtual deadline),
the work-conserving property (when no higher-priority work is runnable, lower
work runs rather than idling), scheduling classes (RT/deadline/fair/idle as
separate bands, not one numeric scale), and priority-inheritance (a task
holding a lock a higher-priority task waits on is temporarily boosted so the
chain makes progress).

## Options considered

1. **Keep priority-only selection, add nothing.** Rejected: it starves
   lower-priority work behind an endless high-priority stream, checks neither
   dependencies nor interference, and gives the operator no reason for a
   waiting issue — the exact gaps the operator identified.
2. **Copy the kernel's mechanics literally** (preemption mid-delivery,
   virtual-time accounting, deadlines, per-delivery latency/throughput
   weights). Rejected: a delivery has strong external side effects and a
   safe-stop discipline (#225); preempting one would discard verified work or
   double external actions. The *mechanisms* are µs-class tuning; the
   *principles* are the transferable part.
3. **Borrow the principles, keep delivery-safe mechanics.** Chosen: work
   conservation (run lower-priority work when the higher band is blocked),
   fresh eligibility at every selection (a newly startable higher-priority
   issue wins the next choice, never interrupting a started delivery),
   readiness as computed-and-reasoned (dependencies and file overlap checked,
   reason shown), scheduling classes (policy/mandate issues form a separate
   band), plus two concrete borrowings the kernel's evolution proves: aging
   against starvation and priority inheritance over dependency chains.

## Decision

The delivery scheduler follows the kernel's principles, bounded by
delivery-safe mechanics:

- **Work-conserving selection**: when no issue in a higher priority band is
  startable, an eligible lower-priority issue is delivered instead of idling
  (acceptance case A87, landing with the readiness-gate implementation).
- **Fresh choice each cycle**: eligibility and priority are recomputed at
  every selection. An issue that becomes startable (dependency cleared,
  interference gone) is chosen at the next cycle and gets precedence over
  lower-priority work that has been running between cycles. A started
  delivery is never interrupted; the loop stops between cycles (#225), the
  kernel's cooperative-preemption analogue.
- **Readiness with reasons**: an issue starts only when its open
  dependencies are resolved and its expected files do not overlap a running
  delivery; each waiting issue shows the concrete reason (priority,
  dependency, interference, PR/branch, human decision). This is the analogue
  of the kernel's "eligible" being a computed property with a basis, and it
  is the readiness gate (acceptance case A86, landing with the
  implementation).
- **Scheduling classes, not one numeric scale** (borrowed, normative): a
  policy or mandate change is a separate scheduling band — it is never
  entangled with mechanical deliveries by a numeric priority. This extends
  the existing `eligible()` rule that policy/mandate issues need a human
  decision.
- **Anti-starvation aging** (borrowed, forward): a waiting issue's effective
  priority rises the longer it waits, so a high-priority stream cannot
  starve lower bands forever — the kernel's fairness lesson applied as
  aging, not virtual-time accounting. Landed with #335 or as an immediately
  following change.
- **Priority inheritance over dependency chains** (borrowed, forward): a
  delivery the highest-priority work depends on inherits that work's
  effective priority, so a dependency chain is not starved behind its own
  dependencies — the kernel's PI-boost applied to board dependencies. Landed
  with #335 or as an immediately following change.

## Consequences

- Costs: selection is no longer a pure numeric `min()`; it must read
  dependencies and expected files, maintain wait-age, and show reasons.
  That is deliberate: the extra state is what makes the ordering honest and
  observable. The two forward borrowings (aging, priority inheritance) add
  durable per-issue state and must be shipped with tests (#335).
- Forecloses: any design that preempts a started delivery, any flat numeric
  priority that ignores dependencies and interference, and treating policy
  changes as merely "high priority".
- Gets worse: without the aging and priority-inheritance follow-ups, the
  current strict-priority behaviour continues to be *correct but unfair* —
  exactly the starvation the kernel ecosystem learned to prevent. The
  readiness gate ships first and makes that unfairness visible per issue
  (each waits with a reason) before the fairness mechanisms land.
- The kernel analogy is bounded: no virtual-time accounting, no preemption
  granularity, no latency/throughput sub-weights — those are µs-class
  mechanics with no delivery analogue.

## Related

Issue #335 (readiness gate; ADR-DEV-023 is its design basis), spec §1
(points 1–3: fresh choice, idle, escalation), §5 Ready state (startability
gate), A86/A87 (readiness gate and synthetic local board, landing with the
readiness-gate implementation), ADR-DEV-020
(parallel delivery worktrees — the file-set independence the interference
check reads), #225 (graceful stop — the safe preemption point), #328
(process improvement priority).