---
name: dev-org-decoupling-slice
description: File a dev-org issue that lowers coupling only after trying the whole change on the import graph. Use when choosing or writing a decoupling slice from `dev-org quality --edges`, or when a slice merged and the propagation cost did not fall.
last_reviewed: 2026-12-28 (split out of dev-org-backlog, issue #5384)
---

# File a decoupling slice

A decoupling slice is an issue that removes an import to lower the
propagation cost (how much of the system each module reaches through its
imports). The board rules are in [dev-org-backlog](../dev-org-backlog/SKILL.md).

`dev-org quality --edges` picks candidates, but its gain assumes the import
goes and nothing takes its place. On 28 December slice #5373 narrowed an
import inside one node, and the cost rose from 5.16 to 5.18 %.

- Before filing, try the whole change: `dev-org quality --try-cut A:B
  --add C:D`, with one `--add` for each import the change brings in its
  place. An import between two modules of the same node is not on the graph,
  and the trial refuses it.
- File the slice only with that trial's before and after numbers in its
  Why, and only when the after is lower than the before. A trial that does
  not lower the cost is no slice; leave it out.
- Ask for the gain as a check on the pull request, measured once against
  the main it started from. Never ask for a lasting test that pins a size of
  gain on the whole graph: later slices shrink every import's share. On
  29 December a test pinning 0.05 from slice #5696 failed slice #5716.
