# Every read view as text and as JSON

A person reads dev-org's screens as text; a script or an agent reads the same
screens as JSON. Each read command prints its text by default and, with
`--json`, one document in the format `dev-org.view.v1` (principle P14 of the
specification). Every document names that format in its `format` field and
the screen in its `view` field, so a reader can tell the shape before it reads
further. The schema is checked in at `src/dev_org/schemas/dev-org.view.v1.json`.

| Command | `view` | What it holds |
| --- | --- | --- |
| `dev-org status --json` | `status` | the overview: loop, sources, every block and what needs you |
| `dev-org show <issue> --json` | `issue` | the `dev-org.issue.v1` object, with the format named beside it |
| `dev-org needs --json` | `needs` | what waits on you, each item with the command that answers it |
| `dev-org places --json` | `places` | where work runs, the lanes busy there, and spend against the cap |

The text and the JSON of a screen are drawn from one view model, so the two
never disagree.

## The command line itself

An agent learns what dev-org can do without reading `--help`:
`dev-org commands --json` prints one document in the format
`dev-org.commands.v1`. It lists every command with its one-line purpose, its
positional words, and its options, each option with its name, its help text,
and whether it is required. It is read from the same parser `--help` prints,
so the two never disagree. The first lines of the document:

```console
$ dev-org commands --json | head -n 3
{
  "format": "dev-org.commands.v1",
  "program": "dev-org",
```

Without `--json`, `dev-org commands` prints one line per command: its name and
its purpose.

## What needs you

`dev-org needs` prints the NEEDS YOU block of the overview on its own. The
items depend on the live board, so the count below is only an example:

```console
$ dev-org needs
NEEDS YOU 2
```

## Where work runs

A place is anywhere machines run. `dev-org places` names the hub as `hub`
and a machine elsewhere as `place›machine`, with the lanes busy there and the
spend in the current five-hour window against the cap:

```console
$ dev-org places
PLACES 1
hub  1 of 2 lanes busy  #777
  spent 3.50 USD in 5h, cap 20.00 USD
```
