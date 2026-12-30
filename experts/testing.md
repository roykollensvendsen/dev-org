# Domain expert: testing

A domain expert works across modules (MOD-R8 in the
[specification](../dev-org-specification.md)). It is thin: it says what it
owns and which skills it loads, and the skills hold the steps.

## Covers

- Which tests a change runs while it is made (MOD-R4), and the full suite
  before a merge.
- Tests that prove a delivery works, not only that it lints: documented
  commands, wiring, and a test named for each acceptance criterion.
- Tests that need isolated state, such as a throwaway tmux server.
- Areas: `tests/` and each module's own `tests/` folder.

## Skills

- dev-org-delivery-verification: the tests that catch what lint misses.
- dev-org-command-wiring: a test that starts the program as the command
  line does.
- dev-org-tui-responsiveness: measuring the terminal view's keys.

## Running every command in one test

`tests/test_no_command_traceback.py` (issue #5895) runs every command in the
command table inside the test process. Its `clean_room` fixture is the one
place that keeps those runs off the operator's real folders and repository.
What the first version missed, and what cost a red CI run and a second
attempt:

- Setting the `XDG_*` and `DEVORG_*` folders is not enough. A path a module
  works out when it is imported is fixed before the fixture runs, so it
  still points at real state. Two exist today:
  `health_gather.MERGE_PASS_HEARTBEAT` and `doctor_checks.DEFAULT_WORKSPACE`.
  The fixture patches both. A new module-level path must either be added
  there, or better, be read from `forms` when it is used.
- Commands that scan dev-org's own code (through `maintainers.default_root`)
  took up to a minute each on a busy machine. The fixture points them at an
  empty folder. A crash that only happens on the real code is not caught
  here.
- A command that acts on a checkout by default (`upgrade`) is given a target
  inside the room in `_AIMED_AT_THE_ROOM`. Bare, it would fetch and move the
  checkout the suite runs from. A new command with a real-world default
  belongs in that table.
- The file failed three of six runs after these fixes, for reasons nobody
  found. If it goes red again, read which command and fault it names before
  rerunning it.

## Does not cover

The continuous integration jobs that run the tests belong to
[ci-and-checks](ci-and-checks.md).
