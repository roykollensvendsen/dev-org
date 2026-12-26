# Independent code review: a trial on 20 past changes

Issue #4483 asks whether a reader who did not write a change finds its
faults. In dev-org the session that writes a change also writes its tests,
and nobody else reads the code before the merge. This trial gives a fresh
engine session one past change at a time and counts what it finds, on
changes whose answer is already known.

## How a review runs

`scripts/review_trial.py` reads one merged pull request and gives a new
Claude Code session only the issue it delivers, its diff, and the
repository checked out at the pull request's base. The writer's report and
the pull request's own text are left out. The session may only read, and
names at most three faults, each with a way to show it. The script reads
GitHub and changes nothing there.

## The choice, written before the runs

The choice was made on 26.12 from merged pull requests between PR #2400 and
PR #3700, with 40 to 800 changed lines, using the rule of issue #4480: a
later `fix` or `revert` within 7 days that names the change.

Ten changes a later change had to repair, each with the pull request that
repaired it:

| Change | Repaired by |
|---|---|
| PR #2427 | PR #2442 |
| PR #3022 | PR #3048 |
| PR #3067 | PR #3085 |
| PR #3141 | PR #3157 |
| PR #3302 | PR #3658 |
| PR #3533 | PR #3548 |
| PR #3540 | PR #3553 |
| PR #3562 | PR #3592 |
| PR #3616 | PR #3660 |
| PR #3657 | PR #3716 |

Ten changes nobody repaired: no later `fix` or `revert` names them. They
were taken at even steps through the same span, in number order:
PR #2905, PR #2979, PR #3077, PR #3139, PR #3224, PR #3313, PR #3411,
PR #3480, PR #3527, PR #3585.

A fault counts as found when one of the reported faults names the same
behaviour the repairing pull request fixed. A report on an unrepaired change
counts as right only when reading the code at that change shows it.

## Results so far

The runs started on 26.12 with the `sonnet` model, five changes at a time
in four rows. When the delivery's time ran out, 12 of the 20 had finished.
No finding has yet been checked against the repairing pull request, so the
counts below are reports, not hits.

| Change | Kind | Faults reported | Seconds | Cost (USD) |
|---|---|---|---|---|
| PR #2427 | repaired | 2 | 30 | 0.23 |
| PR #3022 | repaired | 2 | 91 | 0.36 |
| PR #3533 | repaired | 0 | 28 | 0.20 |
| PR #3540 | repaired | 3 | 24 | 0.23 |
| PR #3562 | repaired | 3 | 24 | 0.21 |
| PR #3616 | repaired | 0 | 38 | 0.25 |
| PR #2905 | held | 0 | 21 | 0.18 |
| PR #2979 | held | 0 | 24 | 0.21 |
| PR #3313 | held | 3 | 23 | 0.21 |
| PR #3411 | held | 1 | 19 | 0.19 |
| PR #3480 | held | 3 | 28 | 0.20 |
| PR #3527 | held | 3 | 26 | 0.22 |

A review took 19 to 91 seconds and about 0.2 US dollars, reading 100,000 to
350,000 input tokens, most of them cached, and writing 1,200 to 9,800.

## Still to do before a recommendation

- Finish the eight remaining runs.
- Read each repairing pull request and mark whether a reported fault names
  what it fixed.
- Check each report on a held change by reading the code at that change.

No recommendation is given until those counts exist.
