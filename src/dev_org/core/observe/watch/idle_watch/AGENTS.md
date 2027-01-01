# The idle watch

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

The idle watch notices lanes that stand free while ready issues wait (issue
#3613). Once a pick pass has left a lane free with ready issues unpicked for
its limit, it names one idle spell, grouped by the item the waiting issues
wait on, largest first, and it ties a later relief to the spell it ends
(issue #3622). It only reads what the board loop already said and hands its
events back; it never changes the board.
It moved out of the stall watch in issue #4724, so that the board loop, which
runs only this part, no longer reaches the whole stall watch.

## What is here

- `__init__.py`: says what each file holds and re-exports nothing.
- `idle.py`: names an idle spell, when lanes stand free while ready issues
  wait, grouped by the item they wait on, largest first (issue #3613).
- `idle_sent_back.py`: keeps the sent-back pull requests an idle spell names.
- `idle_relief.py`: records one `flow.relieved` for a relief of an idle spell (issue #3622),
  including the groomer splitting an issue a spell waits on for a split (issue #6469).
- `module.toml`: the module's name and the modules its code may import.

## What it may use

Only the modules listed under `uses` in `module.toml`: the early-look rule
of `core/flow/last_look.py` and the send-back event names of
`core/sent_back.py`. `tests/test_architecture.py` refuses any other import.

## Rules

- No file here passes 800 lines; new code goes in a new small file.
- The watch never changes the board; it only hands events back to its caller.
- Behaviour changes need their own issue; a move changes no behaviour.

## Skills it loads

- [dev-org-flow-diagnosis](../../../../../../skills/dev-org-flow-diagnosis/SKILL.md)
- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
