# Every requirement belongs to an epic

A new project's specification names its requirements by id, such as
`ABC-R1`, and each must be named in the body of an epic, an issue labelled
`type:epic`. `dev-org project requirements` lists each requirement no open
epic names (issue #4373, epic #4310).

This folder holds a made-up specification, `spec.md`, and a file board,
`board/`, whose one epic names `ABC-R1` and `ABC-R3`. The check finds the
requirement that dropped out and exits 1:

```console
$ dev-org project requirements --spec docs/examples/project-requirements/spec.md --repo local:docs/examples/project-requirements/board
ABC-R2
error: 1 requirement(s) belong to no epic
  why:  each requirement of the specification is named in the body of an open type:epic issue
  next: name each listed id in the epic that delivers it
```

When every requirement is named by an epic, it prints
`every requirement belongs to an epic` and exits 0.

`dev-org coverage` is the fuller look-up: it lists each requirement with the
epics that name it, and places the ones no epic names last with their count
(issue #4773). It reads the given files alone, so it runs on any project:

```console
$ dev-org coverage --spec docs/examples/project-requirements/spec.md --epic docs/examples/project-requirements/board/1.json
ABC-R1: docs/examples/project-requirements/board/1.json
ABC-R3: docs/examples/project-requirements/board/1.json
ABC-R2: no epic names it
1 of 3 requirements belong to no epic
```