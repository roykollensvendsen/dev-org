---
name: Slice
about: One piece of work dev-org can deliver, in the grammar it reads
title: ""
labels: ["type:delivery"]
---
Part of epic #
Short name:

## Why

<!-- What is wrong or missing, in words a stranger can follow. A word a
     newcomer would not know gets a few words of explanation, or a link to
     its entry in spec/vocabulary.md. -->

## Source

<!-- Where the need was seen, and the rule or rules it moves, by identifier,
     such as BOARD-R16. When no rule says it yet, write a line that starts
     No rule yet: followed by a short proposal for one. A source outside this
     repository is quoted, never named by path. -->

## Requirement

<!-- For an issue filed for a project: the id of each requirement of that
     project's specification this issue serves, one per line, as - ABC-R1.
     dev-org refuses an id the specification does not have. -->

## Acceptance criteria

- [ ]

## How to try it

<!-- Optional. The one command a person runs to try the change, alone on a
     line in backticks: `dev-org status`. dev-org runs it after its own checks
     and shows it, with the first lines it printed, in the pull request.
     Leave this part out when there is no such command. -->

## Out of scope

<!-- What this slice deliberately leaves to another issue. -->

## Expected files

- 

## Depends on

<!-- Issues only, never a pull request: - #<number>, or the single item
     - nothing. This list is the only place an order between issues is read;
     a "blocked by" line anywhere else is ignored. -->

- nothing

<!--
dev-org reads this template strictly. A body that breaks the grammar is
reported with these words, in this order, and never guessed at:

    no_type: not exactly one type label
    no_priority: not exactly one priority
    two_priorities: more than one priority
    long_title: title over 60 characters
    bad_epic: #10 is not an epic
    twice: a section stands twice
    no_why: does not say why
    no_criteria: no acceptance criteria
    criteria_count: 4 criteria, not 2 or 3
    no_files: no list of files
    bad_file: a file line is not a path
    too_many_files: 9 files, at most 8
    no_depends: no Depends on list
    bad_depends: #99 is not an issue here
    circle: a circle of dependencies
    no_rule: names no rule it moves
-->
