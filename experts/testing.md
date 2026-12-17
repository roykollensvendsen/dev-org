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

## Does not cover

The continuous integration jobs that run the tests belong to
[ci-and-checks](ci-and-checks.md).
