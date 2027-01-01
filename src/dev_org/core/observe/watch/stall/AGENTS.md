# The stall watch

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

The stall watch notices work that has stopped moving on the merge side. It
looks for a green pull request nobody armed, a red one nobody handed back, a ready one
whose required checks never finish (issue #2723), a ready one left in
conflict with main (issue #2763), an issue skipped for the same reason again and again, or a green pull request waiting
behind one that cannot merge (epic #1605). It checks its rules on every merge
pass over what the pass already knows, records a stall once a rule stays
broken past its limit, and never changes a pull request on GitHub itself.
A green pull request whose reviewer was asked to look again waits for that
person, so it is not named as one nobody armed (issue #3043). Neither is one
on a branch dev-org did not open: the merge gate never arms it (issue #3122).
Nor is a green one waiting for a person, such as for its first review, blamed
on a blocker ahead of it (issue #3397).
A pass that arms a pull request ends its wait behind a blocker, so that pass does
not name it; the wait starts afresh from there (issue #4562).
A red pull request in conflict with main is named by the conflict rule alone,
since only a rebase can move it (issue #3590).
An issue still open 15 minutes after its pull request merged is named too, unless
the pull request was partial or somebody reopened the issue (issue #5683).
The idle watch, which names the item most waiting issues wait on when lanes
stand idle (issue #3613), moved to `core/observe/watch/idle_watch/` (issue #4724).
It moved into this folder in issue #2021 (ADR-DEV-036).

## What is here

- `__init__.py`: says what each file holds and re-exports nothing; callers
  import the file they need, so loading one part never loads the others.
- `watch.py`: the rules that name a stuck pull request or issue; its memory
  and rule names live in `core/observe/watch/stall_memory.py` (issue #4259).
- `merged_open.py`: says whether a merge left its issue open by mistake.
- `relief.py`: for the next merge pass, moves the green pull requests behind
  a blocker to the front, so the pass arms them instead of waiting.
- `lesson.py`: files one lesson issue for a stall that stayed broken, comments
  on the open one, or reopens a lately closed one, so the cause gets a test.
- `module.toml`: the module's name and the modules its code may import.

## What it may use

Only the modules listed under `uses` in `module.toml`.
`tests/test_architecture.py` refuses an import from this folder into any
other dev_org module. Add a module to the list in the same change that first
imports it, and say why.

## Rules

- No file here passes 800 lines; new code goes in a new small file.
- The watch never changes a pull request; the only thing it writes on GitHub
  is a lesson issue or a comment on one, and a failure there never stops
  the merge pass.
- Behaviour changes need their own issue; a move changes no behaviour.

## Skills it loads

- [dev-org-flow-diagnosis](../../../../../../skills/dev-org-flow-diagnosis/SKILL.md)
- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
