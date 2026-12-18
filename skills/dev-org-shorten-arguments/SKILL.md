---
name: dev-org-shorten-arguments
description: Shorten the argument list of a function that takes too many parameters or a true/false flag. Find the function and what its arguments travel with, then group the ones that always go together into a parameter object, or split a flag argument into two functions with clear names. Make the move without changing behaviour and show the count fell. Use when a lint limit for too many arguments (PLR0913, PLR0917) or a boolean argument (FBT001) is switched off on a function, a call site passes a row of positional values or a bare True, or a cleanup issue names this skill.
last_reviewed: 2026-12-18 (written for issue #1692, part of epic #1608)
---

# Shortening a function's arguments

The ideal number of arguments is zero, then one, then two; three needs a
reason and more needs a very good one (Robert C. Martin, *Clean Code*,
chapter 3). Every argument is something the reader must hold and every
caller must get right in order. A flag argument says out loud that the
function does two things, one for true and one for false.

A function that is too complex inside is the
[complexity skill](../dev-org-reduce-complexity/SKILL.md); a module with
several jobs is the [splitting skill](../dev-org-responsibility-split/SKILL.md).

## 1. Find the function and what its arguments travel with

1. List the functions over the limit: `uv run ruff check --isolated
   --ignore-noqa --select PLR0913,PLR0917,FBT001 <files>` shows them even
   where a `noqa` or the project's settings switch the limit off. The
   limit is five arguments, or five positional ones.
2. Pick one function. Count its parameters, not counting `self` or `cls`.
3. Read every call site (`grep -rn "name(" src tests`). Write down which
   arguments always arrive together from the same source (the same
   object's fields, the same settings, the same parsed input), and which
   argument is a `bool` the caller passes as a literal `True` or `False`.

## 2. Choose the move

- **Three or more arguments that travel together** and mean one thing
  together (a repository's owner, name and branch; a time window's start
  and end): **a parameter object.** A frozen `dataclass` named for that
  thing holds them. If such a type already exists in the lower layer, use
  it rather than making a new one.
- **A `bool` argument that picks between two behaviours**: **split the
  function in two**, each named for what it does (`render_short` and
  `render_full`, not `render(full=True)`). The shared part becomes a
  private helper both call.
- **A `bool` that only tunes one detail** and that callers pass by name:
  make it keyword-only (`*, dry_run: bool = False`) when splitting would
  duplicate the whole body. This lowers the positional count; say why in
  the pull request.
- **Arguments the function only passes on** to one callee: let the caller
  build that callee's input instead, or pass the object the values came
  from.

## 3. Make the move without changing behaviour

One function per pull request.

- The parameter object lives next to the function's layer, never in a
  higher one. Fields keep the parameters' names and types and defaults.
- Update every caller in the same pull request. Callers that already hold
  the grouped values in an object pass that object, or build the new one
  once, near where the values come from.
- For a split, each new function keeps the old docstring's part that
  applies to it. Callers that passed a literal `True` or `False` call the
  matching function; a caller that passed a variable keeps one `if` at
  its own site, where the reason for the choice is known.
- Remove the `noqa` the function needed. Do not add one to the new code.
- Keep behaviour and return values as they were. A rename beyond the
  split is a separate pull request.

## 4. Show it worked

In the pull request:

- The tests that passed before pass unchanged.
- The function's argument count before and after, and the `ruff` line of
  step 1 run on the changed files with the limit on: the function no
  longer appears.
- The number of switched-off argument limits in the file fell by the ones
  removed; `uv run pytest tests/test_complexity_ratchet.py` is green.

## Do not

- Hide arguments in `**kwargs`, a plain `dict`, or a tuple. The count
  falls but the reader knows less.
- Make a parameter object of arguments that do not belong together just to
  reach the limit. Name it in one noun; if you cannot, it is not one thing.
- Give the parameter object behaviour in the same pull request.
- Raise the lint limit or add a `noqa`.
