---
name: dev-org-responsibility-split
description: Split a module, class or large file into parts that each have one responsibility, one reason to change. Find the jobs from three signs (files that import each other, files that change together, methods and functions that share variables or call each other), name each job in one sentence, and move one job per pull request without changing behaviour. Use when a module shows extra jobs in the Quality view, a file passes 800 lines, an issue asks to split or break up a module, or a job sentence needs "and".
last_reviewed: 2026-12-18 (written from the Responsibility view of epic #1608)
---

# Splitting code so each part has one job

A module has one responsibility when one kind of need makes it change
(Robert C. Martin, *Clean Code*, chapter 10, and *Clean Architecture*,
chapter 7). The test is a sentence: say what the part does without "and",
"also", "handles" or "various". If you cannot, it holds more than one job.

This skill finds the jobs and moves them out one at a time. Where a part
should land across layers is the [architecture skill](../dev-org-architecture/SKILL.md);
how big one issue may be is the [issue splitting skill](../dev-org-issue-splitting/SKILL.md).

## 1. Count the jobs, three ways

Each sign groups the module's code. The module's **extra jobs** are the
largest of the three counts, less one. Zero means one job.

1. **By imports.** Files that import each other, directly or through
   others, form one group; the package's own `__init__.py` does not join
   them. Two groups that never import each other are two jobs.
2. **By changes.** Read `git log --first-parent --since=30.days --name-only`.
   Files changed together in at least two commits form one group. Leave out
   commits touching over 25 files (mass renames) and groups changed only
   once. Each group is one reason to change, which is what the principle
   counts.
3. **By shared variables, inside a class or a file.** Draw a line between
   two methods when they read or write the same field (`self.x`) or one
   calls the other; between two module-level functions when they share a
   module variable or one calls the other. The groups no line connects are
   separate jobs (*Clean Code* chapter 10: a class whose methods split into
   groups that share no variables should be split; the count is known as
   LCOM4). A field every method touches, such as a logger or a settings
   object, joins nothing: leave it out, or everything is one group. Leave
   out groups under 40 lines. Look at every class and at every file over
   800 lines.

Use the largest count, not the sum: the three signs see the same jobs from
three sides. Write the groups down with their files or functions; they are
the candidates in step 3.

## 2. Write the job sentence the module should have

Every module folder's `AGENTS.md` has a "What it is for" section, and a
one-file module has a docstring. Write the one sentence that is true of the
module once the extra jobs are gone. A group that does not fit that
sentence is what moves out.

When no sentence without "and" fits, the module itself is two modules:
say so in the issue and stop, since that is a decision for the
[architecture skill](../dev-org-architecture/SKILL.md), not a move.

## 3. Choose the first group to move

Pick in this order:

1. A group that all three signs agree on (its own imports, its own change
   history, its own variables). It is a real job.
2. Of those, the one with the fewest callers outside itself: least to
   update, least to break.
3. Never a group of fewer than about 40 lines, or one used by a single
   function: that is a helper, not a job.

Name it in one sentence, as in step 2. The sentence is the new file's
docstring and its line in the folder's `AGENTS.md`.

## 4. Move it, and only move it

One group per pull request. The pull request moves code; it does not change
what the code does.

- Move the functions or classes into one new file in the same folder,
  named for the job (`claim.py`, not `helpers2.py`).
- Update every caller to import from the new place in the same pull
  request. Leave no re-export behind unless callers outside the layer would
  break; then file an issue to remove it and link it.
- Keep names, signatures and behaviour as they were. A rename or a fix is a
  separate pull request.
- Move the tests that cover the group next to it only when they test the
  group alone.
- Update the folder's `AGENTS.md`: "What is here" lists the new file with
  its sentence.

## 5. Show it worked

In the pull request:

- The tests that passed before pass unchanged, and `tests/test_architecture.py`
  stays green (no new cycle, no upward import).
- The extra jobs of the module before and after, counted as in step 1. A
  move that does not lower the count moved the wrong thing, or moved half a
  job.
- The job sentence of the new file and the module's sentence, both without
  "and".

## Do not

- Split by size alone. A long file with one job stays one file; its length
  is a complexity matter.
- Create an interface, base class or protocol to make a split possible. A
  new abstraction needs two real users (specification 3.3).
- Move a group into another layer here. That is a placement decision.
- Move two groups in one pull request. Each move must be checkable alone.
