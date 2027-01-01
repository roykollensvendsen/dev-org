# The merge-rate measure: its rules

This is the merge-rate module's part of the specification. The module
measures how fast work merges, finds the cause of a fall, and files a lesson
issue for it (epic #1146). The decision that gives a module a folder of its
own, with its rules in it, is
[ADR-DEV-036](../../../../../../decisions/ADR-DEV-036-modules-own-their-folder.md).

## Where its rules live

- **FLOW-0. The shared specification holds none of them.** `dev-org docs
  owners` gives this module no heading of
  [the shared specification](../../../../../../dev-org-specification.md) and no
  note under `docs/design/` (measured on 29.12, issue #5767). Its rules are
  on this page, and a design note of its own goes in `docs/` beside it.
  `src/dev_org/core/observe/flow/flow/tests/test_flow_spec_place.py::test_no_shared_heading_or_design_note_belongs_to_the_merge_rate_module`
  holds this rule.

## What the measure does

- **FLOW-1. One fall, one alarm.** The watch measures merges per hour and
  the share of drafts over two hours, against a day. It writes one
  `flow.rate_dropped` after two low passes in a row, never after one, and one
  `flow.rate_recovered` once the rate is clearly back.
  `src/dev_org/core/observe/flow/flow/tests/test_flow_rate.py::test_a_fall_and_a_recovery_write_one_event_each`
  and
  `src/dev_org/core/observe/flow/flow/tests/test_flow_rate.py::test_a_single_low_cycle_writes_nothing`
  hold this rule.
- **FLOW-2. A restart keeps the alarm.** A loop that starts again reads
  the last alarm from the trace, so it neither repeats a fall nor forgets it.
  `src/dev_org/core/observe/flow/flow/tests/test_flow_rate.py::test_a_restarted_loop_keeps_the_alarm_from_the_trace`
  holds this rule.
- **FLOW-3. One lesson per cause.** A finding that matches an open lesson
  issue comments on it instead of filing a second one.
  `src/dev_org/core/observe/flow/flow/tests/test_flow_lesson_dedupe.py::test_the_same_finding_comments_on_the_open_lesson`
  holds this rule.
- **FLOW-4. It never games the rate.** The module reads the trace and the
  board the caller hands in, and writes lessons. It never changes a check
  or a pull request to raise the rate.
