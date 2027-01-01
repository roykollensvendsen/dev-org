# Domain expert: the terminal view's usability

A domain expert works across modules (MOD-R8 in the
[specification](../dev-org-specification.md)). It is thin: it says what it
owns and which skills it loads, and the skills hold the steps.

## Covers

- How `dev-org top` and the other terminal output read to the person who
  uses them: speed of every key, what each screen says, what misleads.
- Modules: `src/dev_org/entries/tui/` (its module expert is that folder's
  `AGENTS.md`), and `src/dev_org/entries/cli/cli_view.py` for widths and colour.
- The wording of a command error, built in `src/dev_org/service/loop/cli_errors.py`.

## Command errors fit three lines of 80 columns

- `tests/test_error_three_lines.py` prints every refusal that
  `cli_errors` builds, the same way the shell prints it to stderr. It fails
  on a fourth line (CLI-R7) or on a line wider than 80 columns (CLI-R14).
  When you add a refusal builder, also add it to `REFUSALS` in that test.
  Pass it the longest arguments a real caller passes, not short samples.
- When you shorten a refusal to fit, keep every fact the reader acts on.
  Drop only words that repeat what another line already says (a rule name,
  "denied by default"). The first attempt at issue #5870 dropped the refused
  role from the `why:` line, and the delivery needed another commit to bring
  it back.
- Other tests pin the wording of a refusal, for example
  `src/dev_org/service/delivery/steer/tests/test_cli_errors.py` and `src/dev_org/service/delivery/steer/tests/test_cli_session.py`. Before you
  change the words, search `tests/` for the old phrase and change those
  tests in the same commit, so CI does not go red on a wording change.

## Skills

- dev-org-tui-responsiveness: every key answers within 0.2 seconds.
- dev-org-tui-walkthrough: use the view in a real terminal and file what
  misleads.
- dev-org-architecture: the view reads documents, never another module's
  inside.

## Does not cover

What the documents the view reads contain; that is their own module's
contract.
