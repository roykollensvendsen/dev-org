---
name: dev-org-flow-diagnosis
description: Find why dev-org's merge rate fell or why one issue keeps failing, by measuring the trace, the board and the engine transcripts before concluding, and turn each cause into a lesson issue. Use when merges per hour drop, drafts pile up, an issue has ended without a ready PR three times, or the owner asks why little is merged. Skip when main is red for a known reason already being fixed.
last_reviewed: 2026-12-16 (learned from the 16 December fall, epic #1146)
---

# Find why the merge rate fell

On 16 December the merge rate fell from 4-5 an hour to 1-2 an hour and stayed
low for hours before anyone looked. Every cause left clear traces. The first
guess was still wrong: the drafts said "ran out of time", but their durations
showed the engine had stopped by itself after one step. So the rule here is
**measure before concluding**, and never trust an end message over a duration
or a transcript.

This is the playbook dev-org's own diagnosis (epic #1146) formalises. Until
that is built, a supervisor runs it by hand; after, a Claude Code session the
loop starts runs it when the automatic steps find no cause.

## What the diagnosis may and may not do

- Read only what dev-org already records: the trace (`follow.jsonl`), the
  board, the pull requests and the engine transcripts.
- Never weaken, skip or remove a check to raise the rate.
- Turn each cause into a prio:1 lesson issue with its evidence, at most three
  acceptance criteria, delivered like any other issue. Fix nothing outside a
  pull request.
- Before filing, check that the fix does not already exist. On 16 December a
  proposed "ask the engine again for its report" already existed (#951).

## The eight steps, in order

Pick a window, usually the last two hours against the last 24 as baseline.

1. **Tally how attempts ended.** Count `delivery.ended` events by outcome:
   ready PR, draft, no PR, refused. The biggest group is where to look first.
   Set aside the attempts with a `session.engine_error` event whose `gave_up`
   is true: a failed model call ended them, not the engine. The diagnosis names
   them `model-calls-fail`, one finding per model and kind of failure, with the
   provider's words. An error that opens with "refused:" or "engine made no
   change" is dev-org's own end, so it stays with steps 4 and 6.
2. **Compare draft durations with the engine's time.** Out of time means the
   engine itself worked close to its budget. An attempt's whole length also
   holds dev-org's checks and reviews, so a long attempt whose engine finished
   in time is judged by its verdict instead (issue #4642). Most drafts far under it means the engine
   stopped early (step 4), whatever the end message says.
3. **Look for the same failing test across several issues.** When unrelated
   issues fail on one test, run that test on main. A failure there is a fault
   in the environment or the test, not in the issues. Seen: a test that leaked
   tmux servers, and two tests racing to write into the source tree.
4. **When engines stop early, read the transcripts.** Claude Code's sessions
   for a delivery are under
   `~/.claude/projects/-home-roy--local-state-dev-org-work-devorg-<n>-<slug>/`.
   Read the first prompt (the brief) and the last assistant message. Seen:
   "Issue #419 is only partly done" after 3 of 22 minutes, because the brief
   said "work in small steps" and nothing sent the session on (#1145).
5. **Look for issues picked again while their PR was ready or merged.** A PR
   body without "Closes #N" leaves the issue open, and the loop picks it
   again (#1116).
6. **Look for guard refusals that ended deliveries.** A refusal should be told
   to the engine, not end the attempt (#1144). Check whether the refusal was
   right: on 16 December the guard matched a credential file's name inside a
   script the engine used to edit code.
7. **Look at the lanes.** `loop.no_place` events, restart waits, lanes idle
   for long, too little disk for another lane, and a red main.
8. **Look at the merge side.** On 18 December the rate fell while every
   stall sat on the merge side, and the first lesson (#1583) still named an
   engine cause. Read the stall watch's `flow.stalled` records: each rule
   becomes a `merge-<rule>` finding (for example `merge-green-not-armed`)
   with the PRs or issues it covers and the minutes each stalled. The watch
   writes a stall once, so also read the stalls still open when the window
   starts: those with no `flow.unstalled` yet. A PR the
   merge pass (`loop.merge`) passed over for one reason on every pass is a
   `merge-skipped-again` finding that quotes the reason.

Rank every finding, delivery and merge side together, by the lane or merge
minutes it lost, so a merge-side cause is never left behind a delivery one.

## Writing the finding

For each cause, write down: the kind, the issues and attempts it covers, the
numbers (counts, durations), and one piece of direct evidence (a test name, a
transcript's last words, an event). Then file the lesson issue, or comment on
the open one for that kind. A cause no step explains goes to the owner as an
issue with everything measured so far, not as a guess.
