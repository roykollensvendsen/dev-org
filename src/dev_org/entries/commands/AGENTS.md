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

## Where the time of `dev-org status` goes (issue #6750)

Status waits on two things: the trace on disk and GitHub for the board. Once the
trace read was made fast (issue #6718), GitHub was most of the wait, not the trace
that the issue's profile and expected files pointed at. Before you make status
faster, time the whole command on the real trace, then each of the two reads alone.

- `_read_side_by_side` in `status/__init__.py` starts the board read in a thread
  and hands it to `read_overview` as `board=lambda _repo: future.result()`. The
  future raises the board's error again, so `read_overview` still sets
  `board_ok=False`. Never catch the error inside the thread; a board read that
  fails would then show as an empty board that was read.
- The `--json` path and any other caller that calls `read_overview` without
  `board=` still read the board and the trace one after the other.
- The `## Depends on` states come from one GraphQL query per 100 numbers
  (`adapters/gateway/dependency_batch.py`). It returns None when an answer cannot
  be read, and only then does the older way run: the newest 500 closed issues,
  then one call for each number left. A number with no clear answer stays
  unreadable and is never counted as done.
