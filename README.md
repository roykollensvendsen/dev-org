# dev-org

dev-org is a modular framework for autonomous organizations of coding agents.
It runs today: a loop reads the ready issues on a GitHub board, hands each to
a coding agent in its own working copy, checks the result, and opens a pull
request. dev-org delivers its own backlog this way every night, and the
operator follows the work with `dev-org status` and answers what waits on
them.

The authoritative requirements are in the
[system specification](dev-org-specification.md). Start with the
[architecture diagrams](docs/architecture/system-diagrams.md) for the
details.

The status below is rewritten by the pull request of each iteration's
report, from the report's own counts; edit nothing between its two marks.

<!-- devorg:status -->
No iteration report has rewritten this status yet.
<!-- /devorg:status -->

## From a fresh clone to a first dry run

These four steps take a newcomer from nothing to a safe first run. The dry run
names the issue the loop would pick and opens no pull request:

<!-- not run: clones the repository and installs every dependency; the documented-commands test runs `dev-org check` and `dev-org work --dry-run` below -->
```bash
git clone https://github.com/roykollensvendsen/dev-org.git && cd dev-org
uv sync
uv run dev-org check
uv run dev-org work --dry-run
```

`uv` is the Python package manager the project uses; `uv sync` installs the
pinned dependencies into `.venv`. A real delivery needs GitHub App
credentials and an engine key; `dev-org doctor` names what is missing.

## Development

dev-org runs on Python 3.14 with Pydantic 2 for its contracts. It keeps its
durable operations journal, the log of every delivery event, in PostgreSQL
(through psycopg 3). The coding agents it drives are engines behind one
contract: OpenCode, Claude Code and Codex, each in a session of its own.

The command line runs the fast checks the same way CI does:

```console
$ dev-org check
All checks passed!
```

`dev-org status` is the overview, and `dev-org` alone runs it; it counts what
needs the operator, names the blocks, and ends with what waits, each item
with the command that answers it:

```console
$ dev-org status
2 need you
roykollensvendsen/dev-org, read 09:31 CET
loop running; board, log ok

RUNNING 1 of 2
● #394 status and next: what waits and why
  running 9m 58s of 30m

CHECKING 0
NEXT 1 ready, 1 waiting
○ #395 The next slice
  ready, priority 3, next to be picked
… #396 A blocked slice
  waiting for #395
TODAY 1 merged, 0 failed, 0 partial
✓ #393 A view at any width
  done: 09:20

NEEDS YOU 2
? #397 A question waits
  needs you: a question waits
  dev-org answer 397 "<your answer>"
◐ #398 A split is proposed
  needs you: partial, must be split
  dev-org show 398
  dev-org approve 398
```

`dev-org next` names what the loop would pick, and why:

```console
$ dev-org next
next is #395
roykollensvendsen/dev-org, read 09:31 CET

○ #395 The next slice
  ready, priority 3, next to be picked
  why: the only ready issue (priority 3)
  when: at the next look, within 60s

the other 5 open issues
  1 in flight   #394
  1 waiting     #396 for #395
  2 need you    #397 #398
  1 epic        #390 collects the others
```

`dev-org health` is one screen for the tilsyn, the 2-hourly watch: it
answers the watch's agenda — which delivery sessions are live and which are
stale views, what the loop would pick next and why, which open pull
requests or branches hang with no live process behind them, where the
priority-1 dependency chain stands, and the consolidated last real event per
session. Green is working, amber is attention, red is broken; colour and
the unicode marks appear only on a terminal without `NO_COLOR`:

```console
$ dev-org health
2 need you
roykollensvendsen/dev-org, read 09:31 CET
loop running; board ok

sessions  2 live, 1 stale, 0 done
● #395 The next slice                    12s ago
● #394 status and next: what waits...    4h ago
… #396 A blocked slice                   6h ago
next   #395 (prio 1) ready, priority 1
holds  none
chain  moving: #527 → #488 → #463
last   #395 12s ago · #394 4h ago
```

`dev-org audit` is the one always-on pass that audits the whole board against
itself and repairs what is mechanically fixable: bodies that break the slice
grammar, dead holds (an open pull request or branch on a closed issue),
issues completed in the trace but still open, issues the loop would pick yet
showing no trace activity past the bound, dependencies that reopened, and a
fresh-view/loop divergence on eligibility. It is read-only-first — it writes
nothing without `--repair` — and `--repair` journals each mechanical repair
as an event while leaving anything needing a decision as a comment, never
guessing:

```console
$ dev-org audit
grammar        none
dead_hold      none
delivered_open 1
  #581  issue #581 completed in the trace but still open
stale_pick     none
reopened_dep   none
divergence     none
dev-org audit: 1 inconsistency.
```

`dev-org diagnose flow` asks why the merge rate fell. It runs the eight steps
of the flow-diagnosis playbook over the trace and the engine transcripts of a
window (`--since 2h` by default) and prints each finding with its kind, the
issues, attempts or pull requests it covers, and its evidence, delivery-side
and merge-side causes together, most minutes lost first.
It only reads; `--json` prints the same as a `dev-org.view.v1` document. A
step whose data is missing says so instead of guessing, as on a fresh machine:

```console
$ dev-org diagnose flow --since 2h
ends: none
no cause found; take what was measured to the owner as an issue
step 1 trace: missing - the trace has no events
step 2 trace: missing - the trace has no events
step 3 trace: missing - the trace has no events
step 4 trace: missing - the trace has no events
step 5 trace: missing - the trace has no events
step 6 trace: missing - the trace has no events
step 7 trace: missing - the trace has no events
step 8 trace: missing - the trace has no events
```

`dev-org show <issue>` shows one issue in full: its state, its attempts,
its pull request and checks, what it waits for, and what is asked of you.
A row with no answer yet says so in words:

```console
$ dev-org show 395
● #395 show, transcript and doctor
roykollensvendsen/dev-org, read 16:45 CET

state    ready, priority 3
ready    3 of 3: marked ready, lists its files, depends on nothing open
you      nothing is asked of you
```

`dev-org transcript <issue>` shows what the engine said and did on an
issue's newest attempt: the newest five entries, oldest first, under a
header that says the account is the engine's own. Every secret stands as
`[REDACTED]`; `--all` prints every entry and adds the engine's reasoning:

```console
$ dev-org transcript 394
● #394 status and next: what waits and why
roykollensvendsen/dev-org, read 16:45 CET
attempt 1, as the engine tells it
the last 5 of 43 entries; for all of them:
  dev-org transcript 394 --all

16:40 does  edit src/dev_org/commands/status.py
16:41 says  The overview now counts what needs the operator.
16:42 does  PAYMENT_KEY=[REDACTED] pytest tests/test_cli_status.py: 22 passed
16:43 does  git commit "feat: Deliver t-GH-394"
16:44 says  The blocks stand in one order, each with its count.
```


`dev-org init` maps the repository it runs in: it names each of the pieces a
project needs (a licence, a specification, a CI workflow, an issue form and the
project's check commands) as found or missing, says how to add each missing
one, and exits 0 only when nothing is missing. It writes nothing, so running it
again gives the same answer. `dev-org init --hub DIR` sets one project hub up
in `DIR` instead. In a repository that has everything, it answers:

```console
$ dev-org init
licence: found
specification: found
CI workflow: found
issue form: found
check commands: found
```

`dev-org deliver` runs one live delivery: it takes a real issue, has the
OpenCode engine work on it in a fresh working copy, and turns the result into
a real PR. Use it when an issue is ready and you want it delivered end to end.
A real run opens a PR; `--dry-run` makes every check the real start makes,
gives its verdict framed as `would be refused`, and starts nothing. The
runnable example below is the safe dry run; what it says depends on the board
and the hub at that moment:

```console
$ dev-org deliver --issue 77 --dry-run
dev-org deliver: would deliver GH-77 on roykollensvendsen/dev-org
nothing was started
```

A real (non-dry) run needs GitHub App credentials in `~/.config/dev-org/`:
the app id as `GITHUB_APP_ID=...` in `keys.env` and the app's private key as
`dev-org-app.pem`. The engine session authenticates with the project's own
engine platform key in the same `keys.env` — for the engy model a line such
as `ENGY_API_KEY=<sk-engy-...>` — never with an ambient `OPENAI_API_KEY` or
opencode's `auth.json`. Without these the run refuses to start, and
`dev-org doctor` names what is missing.

<!-- not run: needs the GitHub App id and key above, and opens a real PR -->
```bash
dev-org deliver --issue 77
# -> dev-org deliver: GH-77 -> PR #78 on devorg-t-GH-78-fix
```

`dev-org work` is the loop's selection step: it reads the open issues,
picks the highest-priority clear delivery (no blockers, no open PR, no
human decision needed, no expected-file overlap with a delivery already
in flight), and delivers it. A waiting issue ages one priority step per
cycle, so a long-waiting lower-priority issue is not starved behind a
stream of fresh high-priority work, and a dependency the high-priority
work needs inherits that priority so the chain is not starved behind
unrelated work. `--repo local:<directory>` reads the file-based board
adapter instead of GitHub: one JSON file per issue in that directory,
with no token and no network — the same selection end to end. A dry run
shows the shape of the choice and opens nothing:

```console
$ dev-org work --dry-run
dev-org work: would read the board and deliver the next eligible issue; board unreachable here.
dev-org work: dry run, no PR opened.
```

The dry run reads the board and names the next issue (`would deliver #N
[title]`) when the board is reachable, so an operator checks the intended
order before starting the loop; without board access (no token) it says so
plainly. The exact number and title depend on the board at that moment.

`dev-org ready-check <n>` reports why an issue is not ready for the loop
to pick, listing every gate it fails: its `prio:N` priority, the `ready`
label, expected files, open `Blocked by` dependencies, an open PR or
branch, a human-decision label, and file overlap with other open issues.
`--json` prints the same report as JSON and exits non-zero when the
issue is not ready, so a script can gate on it (an issue that does not
exist is not ready):

```console
$ dev-org ready-check 999999 --json
{"ready": false, "missing": ["no such issue"]}
```

`dev-org issue-check` is the write-path gate that keeps a grammar-broken body
from entering the board at all (GH-566). It reports the same grammar faults
the loop's pick refuses, so a body is proven valid before it is created.
`dev-org issue-check <n>` checks one open issue on the board, `--file <path>`
checks a body kept in a file, and `--all` sweeps every open issue and lists
the grammar-broken ones machine-readably. Reading is read-only and exits
non-zero when the checked body breaks the grammar. A line that starts
`note:` is advice to the writer, such as `note: names no rule it moves`, and
never changes the exit code:

```console
$ dev-org issue-check --file example/issue-body.md
dev-org issue-check: issue-body.md follows the grammar
```

`dev-org issue edit <n> --body-file FILE` is how an agent changes an issue's
text: through dev-org, never GitHub's own tool, so dev-org's copy cannot write
over the edit later (issue #5136). The same grammar judges the new text first.
A text that breaks it is refused with its faults and exit code 1, and nothing
is written; otherwise the board takes it and the issue is shown as it now
stands:

```console
$ dev-org issue edit 10 --body-file example/broken-issue-body.md --repo local:example/show-board
#10 was not edited: the new body breaks the grammar; nothing was written
  does not say why
  no acceptance criteria
  no list of files
  no Depends on list
```

`dev-org issue-size` measures which traits of an issue made its deliveries
end unfinished (issue #4441). It reads the trace and the pull requests of the
last 14 days and prints, for each trait, the unfinished share, the median
minutes and how many issues each figure rests on, with and without the trait.
The issue check uses the same history to estimate a new issue's minutes and
warn when it looks too big. A file-based board keeps no pull requests, so the
example has no history to measure:

```console
$ dev-org issue-size --repo local:example/show-board
dev-org issue-size: 0 deliveries in the last 14 days
  more than 4 expected files: with 0% unfinished, 0 min, 0 issues; without 0% unfinished, 0 min, 0 issues
  3 or more criteria: with 0% unfinished, 0 min, 0 issues; without 0% unfinished, 0 min, 0 issues
  more than one module touched: with 0% unfinished, 0 min, 0 issues; without 0% unfinished, 0 min, 0 issues
  a change reaching over 20 modules: with 0% unfinished, 0 min, 0 issues; without 0% unfinished, 0 min, 0 issues
  a contract changed: with 0% unfinished, 0 min, 0 issues; without 0% unfinished, 0 min, 0 issues
  a hotspot file named: with 0% unfinished, 0 min, 0 issues; without 0% unfinished, 0 min, 0 issues
```

`dev-org show <n>` shows one issue as the board holds it: its type,
labels, priority, epic, milestone, closed state, form, board card, the
newest split proposal and, on an epic, its children and progress.
`--json` prints the same as one `dev-org.issue.v1` object, where a fact
that cannot be known is `null` and an empty list is `[]`. The example
reads the file-based board in this repository (`--repo local:`), so it
prints the same every time; a pull request (here `dev-org show 21` is
nonexistent in the local board) or a number with no issue says so and
exits with code 1:

```console
$ dev-org show 13 --repo local:example/show-board
#13
  type         delivery
  labels       prio:2, ready, type:delivery
  priority     2
  epic         #10
  marked_ready True
$ dev-org show 99 --repo local:example/show-board
error: #99 does not exist
  why:  GitHub knows no issue with that number
  next: dev-org status
```

`dev-org approve <n>` carries out the newest split proposal on an issue
exactly once: it creates each new slice the proposal names, rewrites the
issue's criteria with a line naming what moved, writes the `answered`
comment, and takes `needs:split` off. `--dry-run` prints the parts that
would be created and writes nothing:

```console
$ dev-org approve
error: approve needs an issue number
  why:  nothing came after "approve"
  next: dev-org approve --help
```

`dev-org merge` arms gated auto-merge for every PR that clears the gates:
it reads the open pull requests, applies the gates (not a draft, risk
satisfied, review without a blocking finding), and arms each PR that
passes them in one pass (issue #1376). Shadow mode
logs `would merge` before any live arm, and `--off` is the one command
that stops automatic merging. `--status` prints the durable state:

```console
$ dev-org merge --status
dev-org merge: automatic merging is on; shadow rounds 0/3; armed PR: none.
```

A real run of `dev-org merge` needs the GitHub App credentials and opens
no pull request itself: it only tells GitHub to merge the ready one.

A real run reads the board, chooses, and delivers — it needs the GitHub
App credentials above and opens a real PR.

A `dev-org work --loop` runs continuously until it is stopped. `dev-org
interrupt` is its loop-wide graceful stop: it asks the running loop to stop at
its next cycle boundary, so a delivery already in flight is allowed to finish
(or checkpoint per the engine contract) rather than being cut mid-run:

```console
$ dev-org interrupt
dev-org interrupt: requested the running loop to stop at its next cycle boundary.
```

`dev-org stop` stops the loop (CLI-R26): it takes the loop to `stopped` from
the moment it is asked, so nothing new starts and nothing merges, while an
attempt already running runs on to its own end. It reports the state that now
holds and returns at once; asking for the stopped state when it already holds
changes nothing and exits 0. `dev-org stop <issue>` ends that issue's running
attempt now, keeping its work, and the loop picks it again only after
`dev-org deliver <issue>` (CLI-R37). Add `--dry-run` to either form to see
what it would stop: it changes nothing and ends with `nothing was stopped`.

```console
$ dev-org stop
dev-org stop: the loop is stopped; nothing new starts and nothing merges
  an attempt already running runs on to its pull request or its end
  dev-org start
```

The night watch starts a stopped loop again on its next round. For planned
work that needs the loop off for hours, `dev-org pause --reason TEXT` stops it
the way `stop` does and keeps a pause record the watch honours: while it
lasts, the watch starts no loop and logs `paused: <reason>` each round, and
`dev-org status` shows the reason. `dev-org resume` lifts the pause and starts
the loop; with no pause it changes nothing. A pause always says why:

```console
$ dev-org pause
dev-org pause: say why with --reason TEXT
$ dev-org resume
dev-org resume: the loop is not paused; nothing changed
  dev-org start
```

A loop can also end without anyone asking, when its process dies.
`dev-org keep` looks twice a minute until it is stopped, and starts such a lost
loop again as `dev-org work --loop` within 60 seconds (DEL-R17). It starts
nothing while a loop runs, after a stop request, or after a loop ended cleanly.
`dev-org keep --once` looks once and exits 0:

```console
$ dev-org keep --once
keep: nothing to start
```

## Explore and complete

`dev-org --help` lists every command and each command's own `--help` shows
that command's options alone, so a newcomer can read the whole surface one
command at a time instead of facing one long flat flag list.

The command line completes in bash and zsh: `dev-org completion bash` prints a
`complete` function, `dev-org completion zsh` a `#compdef` function, both
generated from the same command-and-option table `--help` reads, so the words
they offer can never drift from the help:

```console
$ dev-org completion bash | head -n 3
# bash completion for dev-org (generated from the command's own table)
_dev-org() {
    local cur sub i
```

Install it once in the shell's rc file:

<!-- not run: alters the caller's shell configuration -->
```bash
eval "$(dev-org completion bash)"        # bash
source <(dev-org completion zsh)         # zsh
```

`dev-org doctor` answers the setup question: is everything this program
needs in place? It makes the checks DEL-R32 names, one row each, and says
how to fix what is missing; the two generation lines of GEN-R38 follow,
naming the generations installed side by side under the state folder.
Where nothing is installed yet, the program runs from a development
checkout, and doctor says so:

```console
$ dev-org doctor
all 15 in place, 1 note
roykollensvendsen/dev-org, checked 16:45 CET

  program     ok    version 1.0.0, installed, not a development checkout
  folders     ok    ~/.config/dev-org and ~/.local/state/dev-org, yours only
  git         ok    installed
  identity    ok    dev-org's own GitHub identity: id and key in place
  github      ok    roykollensvendsen/dev-org: may read issues, push, open and merge PRs
  main        ok    protected: it changes only through a pull request
  clone       ok    dev-org's own clone of roykollensvendsen/dev-org, up to date
  engine      ok    opencode 2.4.3
  model       ok    deepseek-v4-flash is set, and the engine uses it
  checks      ok    the project's check command is set
  log         ok    the log store answers
  tmux        ok    installed
  loop        ok    not running; no other loop on this hub
  keeper      ok    the keeper's service starts at login or boot
  leftovers   ok    nothing dev-org made is left without a delivery
  isolation   note  the engine runs as your user, with no container.
                    This is an accepted risk for this generation.

generation   none
installed    none: this program runs from a development checkout

start the loop with:
  dev-org start
```

`dev-org backup` keeps the durable store's history safe: it writes a dated
dump under the state folder, keeps the newest seven, deletes the older ones,
and journals a `store.backed_up` event naming the file and its size. The
night watch runs it once a day. The database password never reaches a tool's
command line; it is carried in a mode 600 password file. Its surface:

```console
$ dev-org backup --help
usage: dev-org backup [-h]

Run one backup of the durable store and keep the newest seven dumps.

``dev-org backup`` reads the durable log's connection string the way the
other hub commands do, writes a dated dump under the state folder, deletes
every dump but the newest seven, and journals a ``store.backed_up`` event
naming the file and its size. A failed backup journals the reason to the
trace and the night watch's log instead of passing silently. The password
in the connection string never reaches a tool's command line; it is
carried in a mode 600 password file. Exits 1 on failure and 3 when the
hub credentials are not believable.

options:
  -h, --help  show this help message and exit

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

`dev-org log` is the log page: the log is the only record of what dev-org
did, and this is its printed form. Every event is one line of at most 80
columns in four columns — time, issue, a word from the closed catalogue,
the text — and the narrow form fits 40 columns on a phone. Every view
opens with two lines: the count of what needs the operator, with the first
alarm that holds in front, and the project, the time of reading and the
zone. Neighbouring repeats fold into one line that shows time; without
`--since` the newest 200 events are shown; `--since` and `--until` look
back over the page's time forms; `--follow` keeps reading until Ctrl-C;
and `--json` prints the events as records, one object per line. The
command's own surface:

```console
$ dev-org log --help
usage: dev-org log [-h] [--narrow] [--since SINCE] [--until UNTIL] [--follow]
                   [--json]
                   [issue]

Show the log: the events of the whole log or of one issue, oldest first.

The page opens with the two lines every view opens with: the count of
what needs the operator, with the first alarm that holds in front, and
the project, the time of reading and the zone. Then come the day lines
and one event per line; neighbouring repeats fold into one line that
shows time. Without --since the newest 200 events are shown; --since
and --until look back over the page's time forms; --follow keeps
reading until Ctrl-C; --json prints the events as records, one object
per line. The narrow form (40 columns) is chosen when the terminal is
narrower than 80 columns, or with --narrow.

positional arguments:
  issue          the issue number whose events to show (the whole log when
                 absent)

options:
  -h, --help     show this help message and exit
  --narrow       show the 40-column form even when the terminal is wider
  --since SINCE  show events from this time on: 09:15, 2026-12-01,
                 2026-12-01T09:15, 2h or today
  --until UNTIL  show events up to this time, its own moment left out
  --follow       keep reading the log until Ctrl-C
  --json         print the events as dev-org.event.v1 records, one per line

what happened, newest last; --follow keeps reading

Examples
  dev-org log
  dev-org log 13
Options
  --help  show these words and exit
Exit codes
  0 printed; 2 a time that cannot be read; 3 the log cannot be read
See also: dev-org transcript, dev-org status
```

`dev-org follow` is the old name of `dev-org log` (OD-CLI-2, CLI-R33): it
shows the same log page the `log` command draws, one line per event in four
columns — time, issue, word, text — so a step gets no line for its progress
and repeats fold (LOG-R10, LOG-R16, LOG-R17). The loop and the deliveries
write their events to the store `dev-org log` reads, so the page shows the
live work. With `--task <id>` (or a `--since`/`--until` time range) it looks
back at that delivery's or window's events. `--watch <seconds>` is the live
stream: it means `log --follow` (its number ignored), re-reading the store;
it never grows the terminal (issue #311). The command's own surface:

```console
$ dev-org follow --help
usage: dev-org follow [-h] [--task TASK_ID] [--since SINCE] [--until UNTIL]
                      [--json] [--watch WATCH] [--cursor CURSOR]
                      [issue]

Show the log page, as the log command draws it.

dev-org follow is the old name of dev-org log for one generation: it
prints the one warning and then reads the same log store through the same
page, so the operator sees the work as the log page draws it. --task names
the issue whose events to show, --since and --until set the window, and
--watch is the live stream (it means log --follow, its number ignored;
LOG-R18).

positional arguments:
  issue            the issue to wait on with --until <state>

options:
  -h, --help       show this help message and exit
  --task TASK_ID   the task id this command works on: t-GH- and the issue
                   number
  --since SINCE    look back starting at this ISO time (e.g.
                   2026-12-01T09:00:00)
  --until UNTIL    look back up to this ISO time; or, with an issue, wait
                   until it is in this state (merged, closed, done, failed,
                   ...): exit 0 there, 1 if it ends elsewhere
  --json           print the events as dev-org.event.v1 records, one per line
  --watch WATCH    keep refreshing on this interval (seconds); 0 runs once
  --cursor CURSOR  the reader id whose cursor to continue from (default: the
                   process)

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

To follow dev-org in a terminal view instead, run `dev-org top`. It opens the
overview of the project hubs; Enter goes one level in (board, one issue, one
session) and Esc goes back out, and a key bar names every key. Its surface:

```console
$ dev-org top --help
usage: dev-org top [-h]

Follow dev-org in a terminal view, on the approved demo's screens.

On a terminal it runs the moved screens on the world built from the
follow document, read again every two seconds. Off a terminal it
prints the overview once.

options:
  -h, --help  show this help message and exit

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

`dev-org reconstruct` restores an operator's scrollback: it re-appends
events from the temporary trace into the durable log. The durable event log
is append-only — a DELETE is refused at the storage layer (issue #154) — so
the only way lost history comes back is by re-reading its source and
appending; reconstruction never deletes anything and is idempotent (running
it again never doubles an event already in the log). After an outage the
running loop adds the events the durable log missed by itself; the command
is for older holes, or when no loop runs. The honest fallback
when the durable log is unreachable is shown below (the same on every
machine):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org reconstruct
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org session` drills into one delivery's engine session: it reads the
engine's own session store (opencode.db) read-only and prints the session's
transcript — the mandate, the assistant's text, the tool calls — so an
operator sees the delivery the way the engine experienced it, scrollable
back. The session id comes from the durable log's `session.started` event.
Three answers are kept apart (CLI-R8): a log that was read and holds no
session for the task prints "no engine session recorded" with exit 0; a log
that cannot be read is an error with exit 3, never "nothing"; and a caller
outside the task's project scope (`--actor`, `--project`, `--org`, `--role`)
is refused with exit 4. Sensitive tool inputs and any embedded credentials
are redacted before they are shown, and an engine with no transcript surface
reports that as unavailable rather than an empty success. With the durable
log unreachable, the answer is the same on every machine:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org session --task t-GH-999
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org steer` talks to a running delivery session: it sends the
operator's text into the engine session for a task through opencode's own
HTTP synthetic-input API (delivery `steer`), so an operator can debug, ask,
or steer a live delivery without a second ACP connection (which opencode
refuses while a prompt is active). The session id comes from the durable
log; with no recorded session it says so honestly, and a refused or
unreachable steer, or an unreachable log, names the concrete cause and
sends nothing (the fallback shown below is the same on every machine):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org steer --task t-GH-999 --text "check the failing test"
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org workload` shows workload by role and by agent: it groups every
stored attempt under its role and agent (set by the caller on dispatch and
handover, issue #97) and counts each status, so an operator sees how much
work several agents sharing a role carry, and what one agent with several
roles holds — including handed-over work. With no attempts recorded it says
so honestly (the fallback shown below is the same on every machine):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org workload
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org flow` reports throughput from the durable event log. Its first
measure is CI/check time (issue #265): each completed wait from a task's
`task.waiting` CI condition to the `ci.result` that resolves it, summarised
as median, 90th percentile, and latest. A log with no completed wait reports
`unknown`, never zero. `--json` prints the same report as JSON, with
`null` for an unknown duration (the fallback shown below is the same on
every machine):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org flow
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org compare` compares actors by workload measures — volume, priority
split, mean queue wait, and a complexity proxy (files changed per issue) —
stating the data basis and separating activity from quality (issue #98,
A31). `--hide` drops a measure from every row without implying it is zero,
and missing data is shown as unknown, never zero (the fallback shown below
is the same on every machine):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org compare
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org message` sends a question, answer, or handover through the
worker-to-worker channel (issue #99): it writes the message to the task's
event log (A53: it appears on the task's timeline) and delivers it to the
recipient's session through the engine's `deliver_message` contract. An
answer takes `--reply-to` so the thread is traceable; a delivery failure
never fails the channel, because the event is the record (the fallback
shown below is the same on every machine):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org message --task t-GH-999 --from worker --to maintainer --text "question?"
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

The low-level communication and knowledge primitives (epic #198, phase 3) are
the same building blocks composed into the autonomous organisation: `send`,
`inbox`, `thread`, and `roles` expose session-to-session messaging as small
commands a session can call itself, no separate authority path.

`dev-org send` is the composing send primitive: it delivers a message to a
session by a **role address** or a **session id**, and records the sender,
recipient, kind, and thread on the event timeline. An answer takes `--reply-to`
so the thread is traceable; a message to a role resolves to its current live
session and is delivered once (idempotent by message id). Delivery never
changes ownership or mandate — content is untrusted (section 4.3):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org send --task t-GH-999 --from worker --to maintainer --text "is ci green?"
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org inbox` lets a session read its own durable inbox — the channel
messages addressed to its role, from the event log:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org inbox --session ses-1
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org roles` resolves a role address to its current live sessions, so a
message reaches a role even when the worker holding it changes (section 2
role rules). A revoked session is no longer current and is excluded:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org roles --role maintainer
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org thread` lists an inspectable question/answer/handover conversation by
following its `causation_id`/`in_reply_to` chain:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org thread --thread msg-1
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org knowledge` shares or queries a durable fact or finding through the
experience memory (section 8.6), with the timeline's access rules — a project
a worker is not authorized for is refused, never partially leaked:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org knowledge share --problem "ci blocks merge" --approach "run dev-org check first"
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org cooperate` runs one composed cooperation recipe end to end — a role
on one node asks a role on another, the answer comes back, and a lesson is
shared — and prints the reproducible evidence (message ids, statuses, thread,
shared knowledge):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org cooperate --task t-GH-999
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org sessions` manages the client sessions an actor holds across
dashboard, MCP, and voice (issue #96, A76): each registration issues one
fresh, separately revocable session id; revoking one denies the next call
immediately. With the durable log unreachable it says so honestly (the
fallback shown below is the same on every machine):

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org sessions
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

`dev-org login voice` gives the voice client its token, in a file only
the operator's user can read; `--revoke` takes it back. With
`--days 30` it stops working by itself after 30 days, and the command
prints when. The token itself is never printed:

```console
$ HOME=/tmp/dev-org-login-example dev-org login voice
dev-org login: the voice client is signed in.
```

`dev-org tmux` is the work view rendered as a "dev-org" group for tmux:
one row per delivery, each prefixed `devorg-` and coloured by its own status
(green = working, yellow = stale/waiting, red = stopped):

```console
$ dev-org tmux
dev-org tmux: no deliveries in flight right now.
```

`dev-org tmux --apply` goes one step further: it creates or updates a real
`devorg-<task>` tmux session per active delivery, so the group is visible in
`tmux list-sessions` itself (a view over the work view; the engine's own
process is never moved into tmux, because ACP needs its stdio channel):

```console
$ dev-org tmux --apply
dev-org tmux: no deliveries in flight right now.
```

<!-- not run: setup instructions for a fresh clone -->
```bash
git clone https://github.com/roykollensvendsen/dev-org.git
cd dev-org
uv sync --locked --all-extras
```

## Delivery-step primitives (task × node × model)

`dev-org node` and `dev-org model` are the low-level, composable pieces of
epic #198 (issue t-GH-208): an operator can pick a task, choose a node and a
model, run a delivery, and inspect what happened — each step a single,
inspectable command, and the same steps a higher flow composes. `dev-org node`
lists the dispatch nodes a delivery can run on and how each runs; `--node`
drills into one and says what a delivery on it requires:

```console
$ dev-org node
dev-org node: 3 dispatch node(s) available
  local    local run
  targon   remote run over ssh
  hippius  remote run over ssh
```

```console
$ dev-org node --node targon
dev-org node: targon
  runs the engine session over ssh on a rented TEE node (targon)
  requires: an ssh transport to the node (a bittensor compute lease)
  model: from --model, else [project] model in the project settings
```

`dev-org model` states how a delivery's engine model is chosen — the explicit
`--model` on the delivery verb if given, else the project settings'
`[project] model` — and that the choice is recorded with the session. There
is no fallback to the engine's own default: a delivery with neither is
refused before a session starts.

```console
$ dev-org model
dev-org model: how a delivery's engine model is chosen
  --model <model>   set it for one delivery (recorded in the session)
  (none)            [project] model in ~/.config/dev-org/config.toml
  no fallback       without either, a delivery is refused
  applies to nodes: local, targon, hippius
```

An unknown `--node` value is refused with a concrete diagnostic on the node,
model, deliver, and work commands — a typo is never silently run on a default.
`deliver` and `work` take `--node local|targon|hippius` and `--model <model>`:
`--node` routes the engine session to that node (a `targon`/`hippius` session
runs remotely over ssh, never locally), and `--model` is used and recorded
for that one run rather than the settings model. A run on a rented node costs money, so it is
switched off by default: until `DEVORG_REMOTE_DISPATCH=on` is set, naming
`targon` or `hippius` on `deliver` or `work` is refused with a message that
names the node and the switch, and nothing runs locally instead. The existing `session` (transcript/history),
`steer`, and `follow` then observe that same delivery by its task id, and the
board pick is the `work`/`--dry-run` selection. One composed recipe, from pick
to a chosen node and model:

<!-- not run: opens a real PR and needs the GitHub App credentials -->
```bash
dev-org work --dry-run              # pick: see which issue is next, and why
dev-org node                        # node: see the nodes a delivery can run on
dev-org model                       # model: how the engine model is chosen
dev-org deliver --issue 77 --node targon --model engy/deepseek-v4-flash-0731
dev-org follow --task t-GH-77       # watch: the delivery's distinct steps
```

A paid run also needs a spending cap per day that every process shares. The
guard that enforces it is in `src/dev_org/adapters/machines/providers/spend.py`; the command
that runs work in a rented machine (issue #369) is its first user. Until
`DEVORG_PAID_RUNS=on` is set (only the exact value `on` counts) and
`DEVORG_SPEND_CAP_USD_PER_DAY` holds a positive number of dollars, a paid run
is refused with a message naming the setting; there is no built-in cap.
Before a machine is made, its hourly rate times its lifetime is reserved in
the PostgreSQL operations journal, and a machine that would take the day past
the cap is refused. A run on the in-memory journal is refused as well, since
a cap kept in one process is not shared with the next. The day is a calendar
day in UTC. For example, a cap of one dollar a day:

```bash
export DEVORG_PAID_RUNS=on
export DEVORG_SPEND_CAP_USD_PER_DAY=1
```

## Running one job in a rented room

`dev-org sandbox run` runs one job, by default the test suite, in a rented
room and brings the result home (issue #369, epic #198). It packs the
repository at `--commit` (default `HEAD`) as a git bundle, makes one room
with a lifetime, a spend cap and a `dev-org` label, runs `--command` in a
clone of the bundle, and fetches each `--result` file with its SHA-256 into
`--out`, a directory outside the working tree, because what comes back is
untrusted; a result never overwrites a file already there or follows a link.
The room is ended whatever happened, and the command prints what it cost, or
that the cost is unknown. No secret enters the room: no model key, no GitHub
token, nothing from the hub's environment. The room's network is closed, so
the default `--command`, `uv run --offline pytest`, needs an image that
already holds the project's dependencies.

A room costs money, so a paid run is off until `DEVORG_PAID_RUNS=on` is set,
and it also needs a daily cap in `DEVORG_SPEND_CAP_USD_PER_DAY` and the
PostgreSQL operations journal (issue #345). A refused run makes no room and
never runs the job locally instead:

```console
$ DEVORG_PAID_RUNS=off dev-org sandbox run --provider cathedral
dev-org sandbox: a run on cathedral costs money and stays off until DEVORG_PAID_RUNS=on is set; no room was made and nothing runs locally instead.
```

No provider has an adapter yet (the Cathedral one is issue #350), so even
with the go switched on the run is refused by name:

```console
$ DEVORG_PAID_RUNS=on dev-org sandbox run --provider cathedral
dev-org sandbox: no adapter for provider 'cathedral' (adapters: none yet); no room was made and nothing runs locally instead.
```

## Looking up an old issue without GitHub

`dev-org backlog show <number>` prints one issue or pull request from the
newest backlog backup in the state folder, and says which of the two it is
(issue #4372, epic #4283). It reads the disk only, so it answers while GitHub
is down. `--json` prints the entry as one document, in the shape the backup
stores it. A number the backup does not hold exits 1, and the message names
the date of the newest backup, or says that none has been taken yet:

```console
$ DEVORG_STATE_DIR=/nonexistent dev-org backlog show 4372
error: #4372 is not in the backlog backup
  why:  there is no backlog backup in /nonexistent/backlog-backups yet
  next: dev-org show 4372 reads it from GitHub
```

`dev-org lookup issue <number>` and `dev-org lookup pr <number>` read the
same copy, but ask for one kind of task (issue #4377). They print its title,
state, links and body, and `--json` prints the same task as one document. A
number the copy does not hold, or one of the other kind, exits 1 and says
when the copy was last refreshed:

```console
$ DEVORG_STATE_DIR=/nonexistent dev-org lookup pr 4390
error: #4390 is not in dev-org's own copy
  why:  dev-org's own copy has never been refreshed: /nonexistent/backlog-backups holds no backup
  next: dev-org show 4390 reads it from GitHub
```

`dev-org backlog diff` compares each open issue with the task dev-org keeps
for it in its own store (issue #4558). It prints one line for each issue
that differs, naming the fields, and one single line when nothing differs.
`--json` prints the same as one `dev-org.task-diff.v1` document, with the
number of tasks compared and the number that differ. The loop writes those
two numbers to its trace at each look, as `backlog.diffed`.
A last line says since when every look has found the two alike, or that there
is no agreement to count; `--json` gives that time as `agreed_since`, or
`null`. A difference, a failed comparison, or more than 24 hours without a
look starts the count again (issue #4616).

`dev-org import FILE` reads a `dev-org.work.v2` task file back into an empty
dev-org, with each task's own ID, text, dependencies and tracker numbers
(issue #4328). A store that already holds tasks, a dependency on a task the
file does not hold, or a file in another format is refused before anything is
written. A file that cannot be read exits 2:

```console
$ dev-org import /nonexistent/tasks.json
error: /nonexistent/tasks.json cannot be read
  why:  No such file or directory
  next: dev-org import FILE
```

## A day of work

The everyday loop is *pick → watch → steer → review → merge*. Each stage is a
small command a newcomer can find in `--help`; `work` opens the delivery's own
pull request, and merging it happens on the board.

**Pick** the next clear issue (dry run shows the shape without touching the
board):

```console
$ dev-org work --dry-run
dev-org work: would read the board and deliver the next eligible issue; board unreachable here.
dev-org work: dry run, no PR opened.
```

The dry run reads the board and names the next issue (`would deliver #N
[title]`) when the board is reachable, so an operator checks the intended
order before starting the loop; without board access (no token) it says so
plainly. The exact number and title depend on the board at that moment.

**Start** the loop, or make it look once and stop (the dry run changes
nothing):

```console
$ dev-org start --once --dry-run
dev-org start: dry run — the loop would look once at the board and stop.
```

`start --once` is the look a test gives the loop when it owns the clock
and the board folder (the seams of the generations page); with no seams
set it looks once with the real board and the real engine, as `work` does.

**Watch** it run:

```console
$ dev-org tmux
dev-org tmux: no deliveries in flight right now.
```

**Steer** a live delivery, asking it to act or explain:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org steer --task t-GH-999 --text "check the failing test"
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

**Say** a few words to one issue's running delivery. On the hub it prints
`said to #13 at 09:31`, then the issue's two lines, then your words read
back. Elsewhere it says the log cannot be read:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org say 999 "check the failing test"
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

**Review** what a delivery actually did (read the transcript, or just its
distinct steps). On the hub this prints the transcript; elsewhere it says
the log cannot be read:

```console
$ DEVORG_PG_DSN="host=localhost port=1" dev-org session --task t-GH-999
error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
```

**Merge** the pull request the delivery opened, on the board.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the change workflow and CI gates.
The repository-specific agent instructions are in [AGENTS.md](AGENTS.md), and
the detailed work protocol is in
[docs/development/work-protocol.md](docs/development/work-protocol.md).

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE).
