---
name: dev-org-command-wiring
description: Check that a dev-org delivery's new or moved code is wired into the running program - a split command is listed, handled, helped and documented, and a new hook has a caller outside the core. Use when a delivery splits or moves a command, or adds a hook, port, or None-defaulted callable that the core calls.
last_reviewed: 2026-12-17 (split out of dev-org-delivery-verification, issue #1461)
---

# Check that a delivery is wired into the running program

One step of [dev-org-delivery-verification](../dev-org-delivery-verification/SKILL.md):
run it as part of that gate, not instead of it.

## Structure checks for a command split

When a delivery splits or moves commands (the cli.py split, #267), verify
the command is wired everywhere it was before, not just where the split
happened:

- `COMMANDS` in cli.py lists the verb.
- `_HANDLER` maps the verb to its module function (`_flow.flow`, not a name
  that no longer exists).
- `COMMAND_HELP` in completion.py and `COMMAND_OPTIONS` in
  command_options.py have the entry (a
  missing help key is a runtime `KeyError` at parser build).
- The historical `dev_org.cli` entry point is kept for callers and tests
  (`flow = _flow.flow`).
- A `tests/test_<command>.py` exists and passes; if the delivery removed an
  existing test file, the behaviour it pinned is covered elsewhere.
- The command works live: run it once (`dev-org flow`, `dev-org flow --json`)
  and read the output, including the durable-log-unreachable fallback.

## A new hook needs a caller in the running program

A step the core calls through a hook or port does nothing until the running
program hands it one. Issue #1224 merged an idle-lane groom step that no
caller ever set, so the live loop never groomed (issue #1243). For every new
hook, port, or `None`-defaulted callable the core calls, search for a caller
outside `core/` and outside the tests:

```sh
grep -rn "<hook_name>" src/dev_org --include='*.py' | grep -v '^src/dev_org/core/'
```

The search must show the command or factory that supplies the hook (for the
loop, `src/dev_org/entries/commands/work/__init__.py`). A hit only in `core/` or `tests/` means
the delivery is not done. Add a test that starts the program the way the
command line does, with stand-ins, and shows the hook running
(`tests/test_idle_groom_wired.py` is the pattern).

