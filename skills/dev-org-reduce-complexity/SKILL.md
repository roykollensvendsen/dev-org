---
name: dev-org-reduce-complexity
description: Lower the complexity of one function that has too many paths through it. Find the function and its count, then choose one move from Clean Code chapter 3 - extract a function for a block that does one thing, use guard clauses instead of nested branches, or a table instead of a branch chain - make it without changing behaviour, and show the count fell. Use when the Quality view shows functions over 10 or over 20, a lint limit for complexity, branches, returns or statements is switched off on a function, or a cleanup issue names this skill.
last_reviewed: 2026-12-18 (written for issue #1692, part of epic #1608)
---

# Reducing the complexity of a function

A function's complexity is the number of paths through it: one, plus one
for every `if`, loop, `except`, conditional expression, `assert`, and every
extra `and`/`or`. Above 10 a reader can no longer hold every path at once;
above 20 nobody tests them all. A function should do one thing, at one
level of abstraction, and be small (Robert C. Martin, *Clean Code*,
chapter 3).

A whole module with several jobs is the
[splitting skill](../dev-org-responsibility-split/SKILL.md); a function
with too many parameters is the
[argument skill](../dev-org-shorten-arguments/SKILL.md).

## 1. Find the function and its count

1. Run `uv run dev-org quality --json`. A module record shows `cc_max`,
   `over_10` and `over_20`. In the module's files, the functions to fix are
   those with a complexity above 10.
2. Get each function's own count: `uv run ruff check --isolated
   --ignore-noqa --select C901 --config "lint.mccabe.max-complexity = 10"
   <file>` lists every function above 10 with its number, even where a
   `noqa` or the project's settings switch the limit off.
3. Pick the highest. Read it once end to end and write down its steps in
   plain words, one line each. Every line that is not one step at the same
   level as the others is a candidate.

## 2. Choose the move

Read the shape of the branches; each shape has one move.

- **A block that does one nameable thing** (a loop that builds a list, a
  stretch that parses, a nested `if` that decides one value): **extract a
  function** named for what it does. Its branches leave the parent with
  it. Pass in what it reads, return what it sets.
- **Nesting caused by the special cases** (`if x: ... if y: ... else:
  return None` several levels deep): **use guard clauses.** Handle each
  special case first with an early `return`, `continue` or `raise`, and
  let the normal path run unindented at the end.
- **An `if`/`elif` chain that picks a value or a function by a key**
  (`if kind == "a": ... elif kind == "b": ...`): **use a table**, a dict
  from key to value or to function, and one lookup with a clear default
  for the missing key.
- **The same condition tested in many places**: extract it into one
  well-named predicate function.

Choose the move that removes the most paths for the least change. When a
function needs all of them, make them one at a time.

## 3. Make the move without changing behaviour

One function per pull request.

- Before touching it, make sure a test covers each path you will move; if
  one is missing, add it in a separate first commit, against the old code.
- Extracted functions live in the same file, private (`_name`), next to
  their caller. If the file is near or over 800 lines, put them in a new
  small module the old file imports instead; the file may not grow.
- Keep the order of side effects (writes, calls, logs) exactly as it was.
  A guard clause that returns early must not skip a side effect the old
  path ran.
- A table keeps every key the chain handled, and the chain's `else` is
  the table's default.
- Remove the `noqa` the function needed. Do not add one to a new function.
- Keep the public name, signature and behaviour. A fix is a separate pull
  request.

## 4. Show it worked

In the pull request:

- The tests that passed before pass unchanged.
- The function's count before and after from the `ruff` line in step 1,
  and every extracted function's count. None of them is above 10.
- The module's `over_10`, `over_20` and `cc_max` from
  `uv run dev-org quality --json` before and after: none rose, and the one
  you aimed at fell. `uv run pytest tests/test_complexity_ratchet.py` is
  green.

## Do not

- Raise a lint limit or add a `noqa` instead of reducing the count.
- Split a function into pieces that only make sense read together, such
  as `step_one` and `step_two` that pass ten values between them.
- Replace branches with tricks: a nested conditional expression, a
  boolean `and`/`or` chain, or `getattr` on a built name. The paths are
  still there, only harder to see.
- Change behaviour while restructuring, even to fix a bug you found; file
  it.
