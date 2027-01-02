# The merge-rate measure and its diagnosis
## What it is for
This folder measures how fast work merges, finds the cause of a fall, and files a lesson issue (epic #1146). It never changes a check or a PR to raise the rate. Its own tests are in `tests/`, its rules in [SPEC.md](SPEC.md), and a design note of its own goes in `docs/` here. Read this file, SPEC.md and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What is here
- `__init__.py`: re-exports the names of `events.py`, and nothing else.
- `rate.py`: merges per hour and the draft share, over two hours and a day; the fall watch; the status line.
- `lanes.py`: lane use, the best-day baseline, skip reasons, the supply finding.
- `diagnosis.py`: runs the diagnosis steps over a window, the most minutes lost first.
- `ends.py`: reads one finished attempt out of a trace record, judging nothing.
- `engine_time.py`: tells an engine that finished inside its own time from one that ran out of it (issue #4642).
- `step_failures.py`: tells a failed dev-org step from an engine that stopped.
- `model_calls.py`: finds the attempts that a failed model call ended.
- `merge_stalls.py`: reads merge-side stalls, such as a conflict at the queue's head, from the trace (issue #4259).
- `merge_findings.py`: turns the merge pass's stalls into findings with their age.
- `merge_side_findings.py`: sorts findings into merge, supply and engine side (issue #4131).
- `merge_side.py`: a finished diagnosis as one row per stalled PR, for `dev-org diagnose`.
- `response.py`: files, reopens or comments on a lesson per finding, or starts an investigation.
- `lesson_returns.py`: reopens a lesson closed within 14 days when its problem returns (issue #4481).
- `unexplained_idle.py`: one lesson issue per idle spell no rule explains, or a comment on the open one (epic #3611).
- `relief_effect.py`: a relief the next round finds left its blocker on top, and its one lesson (issue #4072).
- `lesson.py`: decides, from one idle spell's records, to file a lesson, comment, or do nothing.
- `unexplained.py`: the rule that explains an idle spell, if any, and the spell's skip reasons.
- `events.py`: the queue, lead time, check and conflict totals `dev-org flow` prints.
- `issue_cost.py`: the median cost of a merged issue and the cost of each phase, for `dev-org flow` (issue #5668).
- `issue_flow.py`: each started issue's way through queue, work, checks, merge and main, with its moves back and their reasons (issue #1824).
- `hourly.py`: merges and attempt ends per hour or half hour, drawn as bars.
- `pace.py`: issues started, merges, lead time, load, lanes per hour, implied work in progress.
- `check_gates.py`: the median and p90 of each local check gate's seconds, of the whole check, and its timeouts (issue #5862).
- `idle_relief.py`: lets a free lane rework a sent-back PR that only a split held.
- `last_look.py`: the rule that acts at the last look inside a limit, shared with the idle watch (issues #4725 and #4726).
- `relief.py`: words that release as one `release-rework` action naming the PR and issue.
- `hold_failing_split.py`: holds an issue whose split keeps failing (issues #3638 and #3726).
- `lift_held_split.py`: lifts that hold once the issue's body or labels change (issues #3688 and #3726).
- `hold_and_move_on.py`: holds a top blocker whose split keeps failing for six hours (issue #3955).
- `same_test_hold.py`: sends an issue whose last three attempts failed one test to the groomer's last round, and asks for the test's double to be fixed when its failing number moved (issues #3794, #4810, #5286).
- `rule_check.py`: counts, per watched rule, the situations it met and the times it acted over a day (issue #4446).
- `losses.py`: adds up the last 14 days' stops by cause, with hours, change and examples (issue #4500).
- `repairs.py`: says which merged changes a later fix or revert repaired within 7 days, per day (issue #4480).
- `fix_effect.py`: a week after a lesson for a cause of loss closed, reopens it unless its stops per attempt halved (issue #4502).
- `losses_daily.py`: records that sum once a day as `flow.losses`.
- `set_aside_report.py`: the issues set aside by cause, their daily count, and a lesson when it grows three days (issue #4498).
- `self_questions.py`: has one session a day question the largest cause no open issue covers (issue #4501).
- `silent_rule.py`: one lesson a day for a rule that met its situations and never acted (issue #4446).
- `top_blocker.py`: names the one item an idle spell's waiting issues wait on most, followed to the end of its chain of waits.
- `owner_blocker.py`: says when an idle spell's top blocker waits on the owner alone (issue #3990).
- `stopped_count.py`: counts the `stopped` issues, and raises a lesson when they grow two hours (issue #4109).
- `stale_quality.py`: names a quality history two hours and a merge behind main (issue #3748).
- `ready_blocker_relief.py`: a groomer's `ready` on a blocker as a relief, and its undo.
- `ready_top_blocker.py`: labels an idle spell's top blocker `ready` when it is a clean slice (issue #3889).
- `unrecorded.py`: finds pull requests that ended unrecorded, by the first merge pass that drops them.

## The order a falling rate passes through
`FlowWatch` in `rate.py` writes one `flow.rate_dropped` after two low passes in a row; `commands/flow_lessons.py`, outside this folder, hands it to `FlowResponse` in `response.py`. That runs `diagnose` (`diagnosis.py`) over two hours, then files lessons or one investigation; once the rate is clearly back, `rate.py` writes one `flow.rate_recovered`.

## What it may use
Only what `uses` in `module.toml` lists (`tests/test_architecture.py`); the caller hands in trace and board.
## Skills it loads
- [dev-org-flow-diagnosis](../../../../../../skills/dev-org-flow-diagnosis/SKILL.md) and [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
