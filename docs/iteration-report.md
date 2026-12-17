# An iteration's report

An iteration is a GitHub milestone named `Iteration <n>`. When it ends,
its report says what was delivered, how the work flowed, its quality and
its cost, and what waits on you. `dev-org iteration report <n>` reads the
milestone's issues from the board and their events from the log, and
prints that report. It writes nothing: no file, no pull request, no tag.

<!-- not run: it reads the live board, whose milestones differ from day to day -->
```
dev-org iteration report 3
```

A milestone that holds no issue is no iteration, and the command says so
and exits 1. Without a number it says how to give one:

```console
$ dev-org iteration report
error: say which iteration: dev-org iteration report <n>
  why:  the iteration is the number of its milestone, as in Iteration 3
  next: dev-org iteration --help
```

See also `dev-org log` for the events one report is built from, and
`dev-org needs` for what waits on you right now.
