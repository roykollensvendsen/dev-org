# Command reference: epics-file

`dev-org epics-file` files a project's epics from one Markdown file, through
the board contract, without making doubles (part of the project-start work,
epic #4310). The project-start skill (issue #4311) writes a project's epics
for the owner to approve; this command is the step that puts them on the
board.

The file holds one `## Epic:` heading per epic, with its `### Outcome` sentence
and `### Done when` bullets:

```markdown
## Epic: The keeper sees what is late

### Outcome

The keeper sees at a glance which tools are late.

### Done when

- A tool past its return day is shown as late.
```

Each epic is filed with the `type:epic` label and nothing else (BOARD-R32).

## Showing what it would file

Without `--yes`, `epics-file` reads the file, tells what it would file and what
it would skip, and changes nothing. An epic whose title is already open on the
board is skipped and named, so the plan is honest before anything is written:

```console
$ dev-org epics-file docs/example/epics-file/epics.md --repo local:docs/example/epics-file/board
dev-org epics-file: docs/example/epics-file/epics.md holds 2 epics
dev-org epics-file: would file 1:
  The keeper sees what is late
dev-org epics-file: would skip 1 (already open):
  A borrower takes and returns a tool
dev-org epics-file: nothing was filed (run again with --yes to file them)
```

`docs/example/epics-file/board/1.json` already carries one of the two epics,
which is why the dry run above names it as skipped.

## Filing, and running again without doubles

`--yes` files each new epic and skips the ones already open, so a second run
files nothing new:

<!-- not run: --yes writes to the example board, so the suite runs only the read-only dry run above -->
```text
$ dev-org epics-file docs/example/epics-file/epics.md --repo local:docs/example/epics-file/board --yes
dev-org epics-file: filed 1:
  #2 The keeper sees what is late
dev-org epics-file: skipped 1 (already open):
  A borrower takes and returns a tool
```

## Machine-readable report

`--json` prints one document naming the epics it filed and the ones it
skipped:

<!-- not run: --json --yes writes to the example board, so the suite runs only the read-only dry run above -->
```text
$ dev-org epics-file docs/example/epics-file/epics.md --repo local:docs/example/epics-file/board --yes --json
{"schema": "dev-org.epics-file.v1", "file": "docs/example/epics-file/epics.md", "dry_run": false, "filed": [{"number": "2", "title": "The keeper sees what is late"}], "skipped": [{"title": "A borrower takes and returns a tool"}]}
```