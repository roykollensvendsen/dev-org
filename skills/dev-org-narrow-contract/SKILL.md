---
name: dev-org-narrow-contract
description: Narrow a wide contract, a protocol with many operations that most of its users take whole while using only a few. Decide whether it is worth narrowing, split it into small shared contracts, move the users over in steps of one file group each, and guard the gain with a list of exceptions that shrinks until it is empty. Use when many modules take one large protocol, when changes to it reach code that does not use the changed part, or when writing the issues of such an epic.
last_reviewed: 2026-12-22 (written for issue #3007, from the work of epic #2917)
---

# Narrowing a wide contract

A contract here is a Python `Protocol`: the operations a part of dev-org
asks for. A wide one covers several kinds of thing, so a change to one kind
reaches every holder, and a reader must go through all of it to use a little.

The worked example is epic #2917. `Store` in `src/dev_org/foundation/state/store.py` had
26 operations over seven kinds of record, and 32 modules took all of it. Read
the epic and its steps with `gh issue view <number>` when a rule is unclear.

Where a contract belongs is the
[architecture skill](../dev-org-architecture/SKILL.md). A module that asks a
higher layer for something is the
[upward import skill](../dev-org-fix-upward-import/SKILL.md).

## 1. Find one worth narrowing

1. List the protocols: `git grep -nE "^class .*Protocol" -- src`.
2. For a long one, list its holders: `git grep -nw "Store" -- src`, with its
   own name for `Store`. Check the hits by hand: drop those in comments, and
   keep imports made for types only.
3. For each holder, write down the operations it calls, including those of
   any function it hands the object on to. This table is the plan's basis.
4. See how often it changes:
   `git log --oneline --since="1 month ago" -- <its file>`.

Narrow it when all three hold: its operations fall into separate kinds, most
holders use one or two kinds, and it changes often. Leave it alone when most
holders use most of it, or when it has only a few holders. Say so and stop.

## 2. Choose how to write a small contract

Two styles grew side by side in epic #2917. Use the first for new work.

- **Use this: shared contracts, one per kind, beside the wide one.** The wide
  contract inherits them all and adds nothing of its own. A holder of one kind
  takes that contract directly (`TaskStore` in `core/run/machines/snapshot.py`). A holder of
  several names the combination beside its own code, with no operations in it:
  `class HandoverRecords(AttemptStore, EventStore, Protocol)` in
  `core/delivery/attempts/handover.py`.
- **Not this: a contract of its own in each holder**, which writes the
  operations out again (`ReadyTasks` in `core/board/loop/scheduler.py`). It is narrower,
  but every copy must follow when a signature changes, and each has only one
  user (specification 3.3). Leave the existing ones; do not add more.

If a shared contract is still too wide for most of its holders, split that one
where it is defined. Do not work around it in a holder.

## 3. Cut the work into steps

File an epic, then one issue per step, each with `Part of epic #N`. The form
of an issue is in the [backlog skill](../dev-org-backlog/SKILL.md).

1. **The small contracts first** (issue #2916). Every operation keeps its name
   and types, so no caller changes. A test proves that each real
   implementation satisfies every small contract.
2. **The guard next** (issue #2932), described in section 4.
3. **Then one step per file group.** All these steps depend on step 1, so
   write its number under `## Depends on`. Steps that started before it was
   merged had to write contracts of their own (issue #2935).
4. **The list's removal last**, depending on every step before it.

A file group is the files that must change together: a holder and those it
hands the object on to. Rules for the groups:

- Each file from the table in section 1 is in exactly one group, so two lanes
  never edit the same file. Give each step its own new test file as well.
- At most 8 expected files. Include `module.toml` when a module's `uses`
  line will change, never `docs/design/module-map.md`: main redraws its
  list (issue #4315), so steps need not wait for each other over it.
- **Look for a duplicate before filing.** Read every open issue and pull
  request, and compare expected files, not titles. If one open issue already
  names the step's source files, do not file it. If the board cannot be read,
  wait. Three steps of the epic were filed twice, and a repeat costs a whole
  delivery (issue #3001).
- Before starting a step, check main again: the file may be narrowed already.

In each step, change only what the holder asks for, never behaviour or what
is stored. Prove it with a test double that offers only the operations of the
small contracts: a call to anything else then fails. Existing tests pass
unedited.

## 4. Guard it with a list that shrinks

The guard is a test that reads the source and refuses any file that takes the
wide contract. `src/dev_org/foundation/state/tests/test_architecture_store_contracts.py` is the example. It
finds imports for types only, renamed imports and use through a module, and
its message gives the file, the line and what to take instead.

It starts with two separate lists of exceptions:

- **Composition roots**: the few places that build the object and hand it on.
  Each has a reason in words. These stay.
- **Still to narrow**: every other holder on the day the guard is written.
  Nothing is ever added. This list must become empty.

Shrink the second list like this:

1. While steps run in parallel, a listed file that is already narrowed still
   passes. No step edits the list, so the lanes do not collide in it.
2. A narrowed file still on the list can slip back unseen. When a batch of
   steps has merged, one issue takes all its files off (issue #2985).
3. The guard's own tests use made-up files and lists, never a real entry.
   Otherwise removing that entry breaks them.
4. When the list is empty, delete the list and the code that reads it
   (issue #3010). An empty list is an invitation to add to it.
5. Then add a test that fails when a composition root no longer takes the wide
   contract, so an exception that is not needed goes too.
6. When the list of composition roots is empty too, delete it and its code. Then
   guard all files but those that define and carry out the contract (issue #3136).

The epic is done when every step's issue is closed, the guard has no other
list, and only the composition roots take the wide contract, or, with no root
left, only the contract's own files take the whole contract.
