# Lessons

Every lesson dev-org has learnt is one file in this folder, in one fixed
shape, so lessons can be counted, compared and checked later (issue #1797).
`dev-org lessons` lists them by category with counts, and
`tests/test_lessons.py` fails a file that breaks the shape.

## Front matter

```yaml
---
id: ran-out-of-time            # the file name without .md
date: 2026-12-18               # when the lesson was first seen
found_by: loop                 # loop, supervisor or owner
category: engine               # one of the categories below
cost: 5 attempts to the limit  # lane minutes or hours stalled, when known
issues: [1172, 1478]           # every issue the lesson covers
fixed_by: [1501]               # the pull requests that changed something
---
```

## Categories

- `false-complete`: work reported done that was not.
- `stall-between-rules`: work waited because no rule covered the case.
- `resource`: a lane, a disk, a time budget or a credential ran short.
- `merge-flow`: a ready pull request did not reach main.
- `engine`: the coding engine stopped, hung or ran out of time.
- `quality`: a check, a guard or a review caught or missed something.

## Body

Each lesson has these sections, in this order: `## What happened`,
`## How it was found`, `## What it cost`, `## What changed`, `## Did it work`.

A closed issue titled "Lesson: ..." that no lesson file names is shown by
`dev-org doctor`.
