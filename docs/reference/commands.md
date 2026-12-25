# Commands reference

The one place a command's contract is kept after the design notes that
proposed it. A command lives on in `dev-org <command> --help`; this page holds
the intent and the shape of the answer a newcomer should expect.

## `dev-org epics-file FILE`

File a new project's epics once, after a yes (GH-4339). The project-start
skill writes a project's epics and the owner approves them; this command files
them through the board contract so a session that stops halfway and starts
again does not double them.

- Reads `FILE`, one Markdown `## Epic:` heading per epic with its outcome and
  "Done when".
- Without `--yes` it only prints what it would file, and changes nothing.
- With `--yes` it files each epic with the `type:epic` label, and skips and
  names an epic whose title is already open, so a second run files nothing new.
- `--json` prints one document naming the epics filed and the ones skipped.
- `--repo local:<dir>` reads and writes a file-based board; otherwise it uses
  the GitHub repository and needs the App's credentials.

Options: `--repo`, `--yes`, `--json`. A worked example is in
[the project-start design note](../design/project-start.md).