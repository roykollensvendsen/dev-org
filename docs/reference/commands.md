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

## `dev-org init --write`

`dev-org init --write` fills what it can before it maps. A missing issue form
is written to `.github/ISSUE_TEMPLATE/slice.md` and a missing CI workflow to
`.github/workflows/checks.yml`, each from a template kept in dev-org, and the
line for it names the path written. A piece already there is left byte for byte
as it was and its line says `kept`. The map that follows is the plain one, so a
second run writes nothing and prints `kept` for both before the same map.

## `dev-org init --hub DIR`

`dev-org init --hub DIR` sets one project hub up in `DIR`: its own two dev-org
folders and its project settings. It prints the two environment settings that
point a dev-org at that hub. A folder that already holds a hub refuses a second
project and exits `1`. Plain `dev-org init` leaves this form untouched.
# The `dev-org epics-file` command

`dev-org epics-file FILE` reads a new project's epics from one Markdown file,
with a `## Epic: <title>` heading per epic and its outcome and "Done when"
below it. Without `--yes` it only prints what it would file and changes
nothing. With `--yes` it files each epic on the board through the board
contract, labelled `type:epic`. An epic whose title is already open on the
board is skipped and named, so running it again files nothing new. `--json`
prints one `dev-org.epics-file.v1` document with the epics filed and skipped,
and `--repo` chooses the board (`local:<dir>` for a file board).
