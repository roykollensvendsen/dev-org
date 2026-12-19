# Lessons

Every lesson the organization has learnt is written down here, one file per
lesson, in one fixed shape, so lessons can be counted, compared and checked
later by later generations and by the research papers.

`dev-org lessons` lists them by category with counts. `tests/test_lessons.py`
fails a file without the front matter or with an unknown category, and
`dev-org doctor` names a closed "Lesson:" issue that no lesson file lists.

```console
$ dev-org lessons
8 lessons in docs/lessons/
false-complete: 2
  engine-stops-unfinished
  first-part-closes-issue
stall-between-rules: 1
  lanes-idle-no-place
resource: 2
  engine-time-runs-out
  github-burst-limit-parks-issues
merge-flow: 1
  ready-pr-picked-again
engine: 1
  guard-refusal-ends-delivery
quality: 1
  skipped-tests-count-missing
```

A new lesson file changes this output, so add it to the example above too.

## The shape

A lesson file is named `<id>.md` and opens with a front matter:

```
---
id: engine-time-runs-out
date: 2026-12-16
found_by: loop
category: resource
cost: 9 attempts ran to the engine's time limit
issues: [1172, 1393]
fixed_by: [1200]
---
```

- `id`: the file's name without `.md`.
- `date`: the day the lesson was first seen, as `YYYY-MM-DD`.
- `found_by`: who found it: `loop`, `supervisor` or `owner`.
- `category`: one of the categories below.
- `cost`: lane minutes or hours stalled, when known; `unknown` otherwise.
- `issues`: every issue the lesson came from, duplicates included.
- `fixed_by`: the pull requests that carried the fix; `[]` when none is known.

The body has these sections, in this order:

- `## What happened`
- `## How it was found`
- `## What it cost`
- `## What changed`
- `## Did it work`

## Categories

- `false-complete`: work reported done, or stopped, while it was unfinished.
- `stall-between-rules`: lanes idle because no rule covered the case.
- `resource`: time, disk, memory or a limit ran out.
- `merge-flow`: picking, merging or re-picking went wrong around a pull request.
- `engine`: the coding engine itself failed, hung or refused.
- `quality`: a delivery passed its checks but was wrong or hard to read.
