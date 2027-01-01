# entries/commands

## What it is for

One file or folder per command-line verb.

A domain folder of the entries layer (ADR-DEV-047). Its `module.toml` lists the
sibling domains and lower layers its code may import; each folder inside it keeps
its own guide.

## The closing count of what needs the operator (CLI-R25, BOX-R6)

A command that changes one issue ends with how many things need the operator now.
Look for the line in these places before you add or mend one:

- `approve` and `stop <issue>` get it in `src/dev_org/cli.py` (`_approve_then_count`,
  `_stop_then_count`), not in their own files. The status view is already wired in
  there, so neither command has to import it. A dry run prints no count.
- `answer` prints it itself, with `status.closing_line(status.issue_now(number))`;
  `approve` uses the same two functions.
- `stop <issue>` has its own line, `needs_you_after_stop` in `stop/stop_issue.py`,
  because it also counts the issue it just stopped. A change to the wording of
  `closing_line` does not reach it.

`read_overview` does not raise when the board cannot be read: it gives an overview
with no issues. A bare `len(blocks["needs_you"])` is then a false 0, and an `except`
around it catches nothing. Read `board_ok` and `log_ok` first, or take
`IssueNow.known_count`, which is None when no number can be trusted. Use it for
log records and JSON as well as for the printed line.

A test's stand-in overview must set `board_ok` and `log_ok`. Test the board unread,
the log unread with some found, and the log unread with none found. Run the verb
through the real command-line entry, since a test that calls `approve.approve`
alone never sees the count.
