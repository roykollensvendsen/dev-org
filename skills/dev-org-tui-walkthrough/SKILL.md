---
name: dev-org-tui-walkthrough
description: Use `dev-org top` the way a person does, in a real terminal, and look at pictures of the screen to find what tests and code reading miss — misleading words, empty screens with no explanation, wrong numbers, cut text, a slow start, keys you cannot find. Use after a change to src/dev_org/entries/tui/ lands, before telling the owner a view change is ready to try, when the owner says the view is confusing, and on a schedule for the product goal. Findings become issues labelled ux-walk, and their PRs wait for the owner.
last_reviewed: 2026-12-17 (first walk: help, empty screens, running time, board order, 80x24, start-up)
---

# Walk through the terminal view like a person

Tests prove the view does not crash and answers in time. They cannot say
whether a person understands what they see. On 17 December the first walk
took fifteen minutes and found six things that 100 passing tests and a key
sweep had missed: a help screen describing the demo, an empty screen with no
word on why, every running delivery showing "0m", a "next 1" that was an
epic, a phone-sized terminal that hid the way to quit, and a seven-second
start that in-process timing measured as two.

The sister skill [dev-org-tui-responsiveness](../dev-org-tui-responsiveness/SKILL.md)
covers speed and crashes. This one covers whether the view tells the truth
and can be used.

## How to walk

`scripts/walk.sh` runs `dev-org top` in a tmux server of its own,
`-L dev-org-ux-walk`. Never use the loop's tmux, and stop only this server.

```
cd <checkout to try>            # the rig, or a PR's worktree with its venv on PATH
W=skills/dev-org-tui-walkthrough/scripts/walk.sh
WALK_DIR=/tmp/walk $W start 120 35     # prints the seconds to the first text
WALK_DIR=/tmp/walk $W shot 01-org 120  # prints the picture's path
$W keys Enter                          # then shot again
$W size 80 24                          # a phone over SSH
$W stop
```

Look at each picture as an image, not the text capture. Colour, alignment,
cut columns and empty boxes show only in the picture.

Walk at least: the org screen; Enter into a project and Tab through every
tab; each of the keys 1 to 6; `?`; one Enter into an issue; and the org and
project screens again at 80x24. Note the start-up seconds.

## What to ask of every screen

1. **Is every number true?** Check one against the trace or GitHub: a time,
   a count, a state. "0m" on a delivery that has run 20 minutes is a bug.
2. **Does an empty screen say why?** Nothing waiting, still loading and
   broken must look different.
3. **Do the words fit the real view?** Help, hints and headings written for
   the demo must not appear on live data.
4. **Does the order mean what it says?** A column called "next" must hold
   what comes next.
5. **Can a newcomer find the way on and the way out** at 80x24: the screen
   keys, help and quit?
6. **Does text run together, get cut, or leave undrawn blocks?**
7. **Does what matters stand out?** A merge should not drown under repeated
   lines that say nothing new.

## What to do with a finding

- Check it once more before filing: take the picture again, or check the
  number against its source. Leave out anything you saw only once and
  cannot reproduce.
- One issue per fix, in the usual grammar, labelled `ux-walk`, with the
  screen, what you saw, and what a person would expect. Add to an existing
  issue instead of filing a duplicate.
- **The owner decides whether a change is better.** A walkthrough is one
  reader's judgement. When the PR for a `ux-walk` issue opens, add
  `needs:human` so the merge pass leaves it, and post before and after
  pictures with a command the owner can paste to try the branch. The owner
  approves by removing the label.
- A finding that is a crash or a slow key belongs to the sister skill and its
  tests, and needs no owner approval.
