# The merge-rate measure and its diagnosis

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

This folder measures how fast work merges, notices when the rate falls, looks
for the cause in what dev-org already recorded, and files a lesson issue about
it (epic #1146). It never changes a check or a pull request to raise the rate.

## What is here

- `__init__.py`: re-exports the names of `events.py`, and nothing else.
- `rate.py`: merges per hour and the share of drafts, over two hours and over a
  day; the watch that reports a fall and a recovery; the status line.
- `lanes.py`: lane use, the best-day baseline, skip reasons, the supply finding.
- `diagnosis.py`: runs the diagnosis steps over a time window and returns the
  findings, the most minutes lost first. The four files below feed it.
- `ends.py`: reads one finished attempt out of a trace record, judging nothing.
- `step_failures.py`: tells a failed dev-org step from an engine that stopped.
- `model_calls.py`: finds the attempts that a failed model call ended.
- `merge_findings.py`: turns the merge pass's stalls into findings with their age.
- `merge_side.py`: a finished diagnosis as one row per stalled PR, for `dev-org diagnose`.
- `response.py`: files or comments on a lesson per finding, or starts an investigation.
- `idle_lesson.py`: one lesson issue per idle spell no relief rule explained.
- `events.py`: the queue, lead time, check and conflict totals `dev-org flow` prints.
- `hourly.py`: merges and attempt ends per hour or half hour, drawn as bars.
- `pace.py`: issues started, merges, lead time, load and lanes per hour, and the
  work in progress Little's law implies.
- `idle_relief.py`: lets a free lane rework a sent-back PR that only a split held.
- `hold_failing_split.py`: holds an issue whose split keeps failing (issues #3638 and #3726).
- `lift_held_split.py`: lifts that hold once the issue's body or labels change (issues #3688 and #3726).
- `top_blocker.py`: names the one item an idle spell's waiting issues wait on most; `stale_quality.py` names a quality history two hours and a merge behind main (issue #3748).
- `ready_blocker_relief.py`: a groomer's `ready` on a blocker as a relief, and its undo.
- `unrecorded.py`: finds pull requests that ended unrecorded, by the first merge pass that drops them.

## The order a falling rate passes through

1. Each pass of the loop, `FlowWatch` in `rate.py` measures the rate. Two low
   passes in a row write one `flow.rate_dropped` event.
2. `commands/flow_lessons.py`, outside this folder, hands that event to
   `FlowResponse` in `response.py`.
3. `response.py` calls `diagnose` in `diagnosis.py` over the last two hours,
   which asks `model_calls.py`, `merge_findings.py` and `step_failures.py`.
4. `response.py` files or comments on the lessons, or starts one investigation.
5. When the rate is clearly back, `rate.py` writes one `flow.rate_recovered`.

`merge_side.py`, `events.py`, `hourly.py`, `pace.py`, `unrecorded.py` serve views.

## What it may use

Only what `uses` in `module.toml` lists; `tests/test_architecture.py` refuses
any other import. The caller hands in the trace, the board and the start of an
investigation, so nothing here knows the loop, GitHub or an engine.
A step without data says so; it never guesses.

## Skills it loads

- [dev-org-flow-diagnosis](../../../../skills/dev-org-flow-diagnosis/SKILL.md)
- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
