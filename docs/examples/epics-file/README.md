# A new project's epics are filed once, after a yes

`dev-org epics-file` reads a project's epics from one Markdown file and files
each as an issue labelled `type:epic` (issue #4339, epic #4310). Without
`--yes` it only shows what it would file.

This folder holds a made-up epics file, `epics.md`, with two epics, and a
file board, `board/`, where one of them is already open. The command would
file the new one and names the one it skips:

```console
$ dev-org epics-file docs/examples/epics-file/epics.md --repo local:docs/examples/epics-file/board
would file: Players can sign up
skipped, already open: Scores are kept
nothing filed; run again with --yes to file
```

With `--yes` it files `Players can sign up` and prints its number; a second
run then skips both.
