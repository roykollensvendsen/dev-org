# The `dev-org init` command

`dev-org init` is the engine-independent startup operation of [section 4 of
the specification](../../dev-org-specification.md): it maps a project's
repository before dev-org starts on it. It has two forms.

## Plain `dev-org init`

Run inside a repository, plain `dev-org init` looks the repository over and
names each of the pieces a project needs as found or missing:

- a licence
- a specification
- a CI workflow
- an issue form
- the project's check commands

Each missing piece comes with one plain sentence on what to do next. The
command writes nothing, so running it twice gives the same answer. It exits `0`
when nothing is missing and `1` otherwise. The worked example is in
[the README](../../README.md); a full report on this repository varies only in
the check-commands line, which lives in the operator's settings rather than in
the repository.

## `dev-org init --hub DIR`

`dev-org init --hub DIR` sets one project hub up in `DIR`: its own two dev-org
folders and its project settings. It prints the two environment settings that
point a dev-org at that hub. A folder that already holds a hub refuses a second
project and exits `1`. Plain `dev-org init` leaves this form untouched.

# The `dev-org project` command

`dev-org project` checks a new project's plan against its board, the step
[epic #4310](https://github.com/roykollensvendsen/dev-org/issues/4310) exists
to make sure nothing falls out between the specification and the board. It
has two forms, both of which read the specification and the open epics on the
board and write nothing.

## `dev-org project requirements`

`dev-org project requirements --spec <path>` lists each requirement of the
specification, such as `ABC-R1`, that no open epic names. It exits `0` when
every requirement belongs to an epic and `1` with the uncovered ids, one per
line, when some do not. It exits `2` without a readable specification and `3`
when the board cannot be read.

## `dev-org project overview`

`dev-org project overview --spec <path>` prints the one page the
[start-project skill](../../skills/dev-org-start-project/SKILL.md) promises the
owner: every requirement with the epics that name it, a requirement without an
epic marked uncovered, the number of epics, and the epics in an order where
each comes after those under its `## Depends on`. When the epics wait in a
circle, the circle is named instead of ordered. `--json` prints the same facts
as one `dev-org.project-overview.v1` document. It exits `0` when every
requirement belongs to an epic and no circle holds, `1` otherwise, `2` without
a readable specification, and `3` when the board cannot be read.