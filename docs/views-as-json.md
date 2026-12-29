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

The terminal view, `dev-org top`, reads these documents and nothing else
(TUI-1). Its org and follow screens draw from a `follow` document: today's
events of the loop's trace and the deliveries still running, built by the
follow command. The view never opens the trace itself, so a hub elsewhere
can draw it from a recorded copy.

## The command line itself

An agent learns what dev-org can do without reading `--help`:
`dev-org commands --json` prints one document in the format
`dev-org.commands.v1`. It lists every command with its one-line purpose, its
positional words, and its options, each option with its name, its help text,
and whether it is required. Its `exit_codes` list holds each number the
command can answer with as `code`, and what it means in words as `meaning`,
so an agent can tell a refusal from a source it cannot reach. All of it is
read from the same place `--help` is, so the two never disagree. The first
lines of the document:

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

## What waits for what

`dev-org graph` draws the backlog's dependency graph: every open issue in
order, its state (waiting, in work, problem, circle or delivered) and the
issues it waits for. A circle of issues waiting on each other is drawn red,
with its members named. The issues come from the live board, so the page
shows the command's own help instead. `--detail` prints the card of one
issue: what it waits for, the delivery holding it, its last event and the
state of its pull request, with `none` or `unknown` where dev-org has no data.

```console
$ dev-org graph --help
usage: dev-org graph [-h] [--json] [--detail DETAIL]

Print the backlog's dependency graph; 3 when the board cannot be read.

options:
  -h, --help       show this help message and exit
  --json           print the graph as one dev-org.view.v1 document
  --detail DETAIL  print the detail card of one issue: why it waits, who holds
                   it, its pull request

the backlog's dependency graph: each open issue in order, its state and its waits

Examples
  dev-org graph
  dev-org graph --json
  dev-org graph --detail 13
Options
  --help  show these words and exit
Exit codes
  0 printed; 1 no such open issue; 3 the board cannot be read
See also: dev-org status, dev-org next
```

`dev-org stats` counts the merges in each hour of a window: the last 24
hours, 48 hours or 7 days. It reads the trace and the pull requests on
GitHub, so its numbers change by the hour, and the page shows its help
instead. `--json` prints the stats document that the project's Stats tab in
`dev-org top` draws.

The document's `repairs` part says how well the merged work held over the
last 14 days. Each day (UTC) gives `merged` and three counts:

- `repaired`: a later revert or fix, within 7 days, names the change or its issue.
- `maybe_repaired`: a later fix only removed lines the change wrote.
- `too_new`: nothing repaired it yet, and its 7 days have not passed.

While a repair can still come, a count that would be 0 is `null`. A fix can
name a change without repairing it, so read `repaired` as links to look at,
not as proven faults. Run the command from the project's checkout: the lines
come from its history. When a source cannot be read, `unread` says why and
`days` is empty.

```console
$ dev-org stats --help
usage: dev-org stats [-h] [--window WINDOW] [--json]

Merges per hour over a window of 24 hours, 48 hours or 7 days.

``--json`` prints the series as one ``dev-org.view.v1`` stats document.

options:
  -h, --help       show this help message and exit
  --window WINDOW  the window: 24h, 48h or 7d (default 24h)
  --json           print the series as one dev-org.view.v1 stats document

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

`dev-org losses` adds up what stopped work over the last 14 days, by cause:
the stops, the hours the work stood still, the change since the 14 days
before, and example messages. It reads the trace, so its numbers change by
the hour, and the page shows its help instead. `--json` prints the same sum
that the loop records once a day as `flow.losses`.

```console
$ dev-org losses --help
usage: dev-org losses [-h] [--json]

What stopped work over the last 14 days, by cause; ``--json`` prints the sum as JSON.

options:
  -h, --help  show this help message and exit
  --json      print the sum flow.losses records, as JSON

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

`dev-org set-aside` lists the issues the machinery gave up on, by cause, each
with its number, title, days set aside and what brings it back. It reads the
board and the trace, so the page shows its help instead.

```console
$ dev-org set-aside --help
usage: dev-org set-aside [-h] [--repo REPO] [--json]

List the issues set aside by cause; ``--json`` prints the same as JSON.

options:
  -h, --help   show this help message and exit
  --repo REPO  the GitHub repository to read or deliver on, or local:<dir> for
               the file-based board
  --json       print the same report as JSON

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```
