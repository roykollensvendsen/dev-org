# Words, states and marks

This page fixes what every other page shares. That is the words, the state
of a piece of work with its mark and colour, and the handles. It is also how
times and widths are written, what dev-org marks as its own, the action
classes and the exit codes. It ends with the form of rules, examples and
decisions. A
surface page may add a word for its own surface, but it never gives a word
of this page a second meaning. The facts of the invented project behind
every example are on [the reference story](story.md).

## Words

Each word has its own anchor, its name in lower case with a hyphen for each
space. A page of the specification links `operator` as
`vocabulary.md#operator`. A pull request or an issue needs the full address,
since GitHub opens no short link there:
`https://github.com/roykollensvendsen/dev-org/blob/main/spec/vocabulary.md#operator`. A word added here gets its anchor in the same
change.

| Word | Meaning |
|---|---|
| <a id="operator"></a>operator | The person at the surfaces: runs dev-org, follows it, answers it. |
| <a id="owner"></a>owner | The person with the authority to decide: approves the specification and the rules. In a one-person organization the owner is the operator. |
| <a id="organization"></a>organization | One running dev-org with its projects, workers and rules. |
| <a id="project"></a>project | One repository with its board, rules and limits. A hub serves one project in this generation. |
| <a id="board"></a>board | Where issues live and are ordered: GitHub Issues with labels, shown on a GitHub project board. The labels steer. The project board only shows, and dev-org keeps it true. The authority for what is to be done. |
| <a id="now"></a><a id="column"></a><a id="card"></a>card, column, `Now` | On the project board, each open issue that is not an epic is one card. It stands in one of six columns: `Needs you`, `Running`, `Checking`, `Ready`, `Waiting`, `Done`. Its field `Now` holds the mark, the state word and what matters, in at most 38 characters. |
| <a id="stamp"></a>stamp | The project board's short description: line 1 of `dev-org status`, then ` · ` and the time dev-org last made the board true, as `2 need you · 09:30 CET`. |
| <a id="issue"></a>issue | One piece of wanted change, stated as an outcome someone could check. |
| <a id="epic"></a>epic | An issue that only collects other issues. Never delivered by itself. |
| <a id="children"></a>children | The issues of an epic: those whose body starts with `Part of epic #<n>`, less those closed as not planned. |
| <a id="slice"></a>slice | An issue small enough to deliver in one go: one change, a list of the files it expects to touch, and two or three acceptance criteria. Only a slice can be ready. A slice over one of the board page's counts is a large slice, which may still be picked, with a note. |
| <a id="acceptance-criterion"></a>acceptance criterion | One line under `## Acceptance criteria` that says how to tell the work is done. Criteria are numbered from 1 in body order. |
| <a id="short-name"></a>short name | A few words that name an issue: its line `Short name: <words>`, or else its title. Voice says it, and the delivery branch is made from it. |
| <a id="ready"></a>ready | An issue the loop may pick: a slice, marked `ready` by the operator, with nothing it depends on still open. |
| <a id="loop"></a>loop | The long-running process that picks ready issues and delivers them. |
| <a id="look"></a>look | One cycle of the loop. It reads GitHub, merges what may merge, starts the next attempt of a failed delivery, then picks. |
| <a id="place"></a>place | One of the deliveries that may run at once. `running 1 of 2` means one place is used. A delivery that is checking holds no place. |
| <a id="held"></a>held | Said of a ready issue the loop passes over for now: it shares files with a running delivery, or every place is used. It stays ready. |
| <a id="delivery"></a>delivery | The whole course of one issue through dev-org, from picked to merged or stopped. |
| <a id="in-flight"></a>in flight | A delivery is in flight from `picked` until it is merged, ends as partial, uses up its attempts, or is refused. Running, quiet and checking deliveries are in flight. |
| <a id="attempt"></a>attempt | One try at a delivery. A delivery can have several attempts. An attempt ends as merged, partial, failed or stopped. |
| <a id="session"></a>session | What one engine process does during an attempt, from its start to its end. It can be watched and steered. |
| <a id="lead-session"></a>lead session | The session that leads dev-org. Voice passes it the operator's words when an answer needs thought. |
| <a id="engine"></a>engine | The coding agent program that does the work (OpenCode today). |
| <a id="model"></a>model | The language model the engine uses. |
| <a id="node"></a>node | A machine where sessions run. `local` is the operator's own machine. |
| <a id="hub"></a>hub | The machine that runs the loop and owns the state. |
| <a id="checks"></a>checks | The automatic tests and linters. "Local checks" run on the hub before a push; "checks" on a pull request are CI. |
| <a id="complete"></a>complete | Said of a pull request that is not a draft and not labelled `partial`. Only a complete pull request can close its issue. |
| <a id="partial"></a>partial | A delivery that ran out of its budget with work unfinished. It becomes a draft pull request and the issue stays open. |
| <a id="split"></a>split | A proposal to cut a partial issue into slices. dev-org carries it out only after the operator's yes. |
| <a id="protected-class"></a>protected class | A kind of change the operator must approve before it merges. Six classes, each with a key: `specification`, `merging`, `permissions`, `secrets`, `ci` and `supervision`. The one exception is a change that only moves a rule or example from `target` to `built` together with the test that proves it (DEL-R22, GEN-R18). |
| <a id="kept"></a>kept | Work an attempt left that dev-org keeps: commits, and files not committed. The next attempt continues from it. |
| <a id="the-log"></a>the log | The ordered record of everything the organization did. |
| <a id="log-store"></a>log store | The database that holds the log. While it cannot be written, dev-org keeps the events on the hub and writes them later, in order. |
| <a id="event"></a>event | One recorded fact in the log: what happened, to which issue, when. |
| <a id="sign-of-life"></a>sign of life | Anything done for a running attempt: a transcript entry of kind `says` or `does`, or an event of the attempt in the log. `delivery.quiet` and the `operator.*` events, `operator.said` among them, are not, because they come from the clock or the operator, not from the work. `seen` and `QUIET` both count from the newest one. |
| <a id="seen"></a>seen | The time of the newest sign of life, as in `seen 20s ago`. What the engine reported in it, dev-org has not verified. |
| <a id="checked"></a>checked | A fact dev-org verified at its source: a commit on the branch, a check result, a merge. |
| <a id="claimed"></a>claimed | A fact only the engine reported. A line marks it with `(claimed)`. |
| <a id="needs-you"></a>needs you | Something that waits for the operator: a question, an approval, a split, or a stop. Each item says what is asked and how to answer. |
| <a id="set-aside"></a>set aside | Said of an issue that dev-org gave up on, after one last attempt with the strongest engine failed too. It keeps the label `stopped` and stands in a daily report. It does not wait for the operator, and the other work goes on (DEL-R14). |
| <a id="alarm"></a>alarm | A word in capitals in front of a count, such as `LOOP PAUSED:`. Something holds back that the operator did not choose. |
| <a id="iteration"></a>iteration | One round: a specification version, the slices that follow from it, their deliveries, and a report. |
| <a id="generation"></a>generation | A dev-org built from one version of the specification by the generation before it. Today's hand-directed build is generation 1. |
| <a id="reference-story"></a>reference story | The invented project and morning that every example uses. Kept as a fixture, it is the reference project. |

The verdict on one acceptance criterion is one of four words. GitHub text
writes them with a capital and a colon, as in `Checked:`.

| <a id="verdict"></a>Verdict | Meaning |
|---|---|
| checked | The engine named a test for the criterion, and dev-org saw it pass in local checks that passed as a whole. Only a checked criterion gets its box ticked. |
| claimed | Only the engine says it is met. |
| <a id="not-met"></a>not met | Its test failed, or the engine says it is not met. |
| <a id="unknown"></a>unknown | Nothing tells either way. |

A transcript entry, in `dev-org transcript`, in a tmux delivery window and in
a voice recap, has one of five kinds.

| <a id="kind"></a>Kind | What it is |
|---|---|
| <a id="says"></a>`says` | The engine's own words. |
| <a id="does"></a>`does` | A tool call by the engine, cut to one line. |
| <a id="asked"></a>`asked` | What dev-org asked of the engine. |
| <a id="you"></a>`you` | The operator's words. |
| <a id="thinks"></a>`thinks` | The engine's private reasoning, shown only with `--all`. |

A secret in a transcript or a log line is never shown: `[REDACTED]` stands
in its place, on every surface.

The words of iterations and generations, such as candidate, parent, seam
and task set, are defined on [the generations page](generations.md).

## Words to avoid

In text the operator reads, never use: task, run (as a noun), job, lease,
trace, durable log, dispatch. Never write "delivered": an open pull request
is `PR opened`, and the end is `merged` and `closed`. For a fact dev-org
verified, write `checked`, never "verified".

Internal identifiers appear only in `--json` output and in verbose views.
Their forms:

| Identifier | Form | Example |
|---|---|---|
| issue, as the product knows it inside | `t-GH-` and the issue number | `t-GH-13` |
| attempt | `a-t-GH-<n>-` and 12 hex digits | `a-t-GH-11-3b9d1f6c2e80` |
| session | `ses-` and 12 hex digits | `ses-51c9e0a7d3f2` |
| event | `ev-` and 12 hex digits | `ev-7c1f0a93b2de` |

## States, marks and colours

Every surface uses exactly these state words for a piece of work. A state is
always its word and its mark; colour only adds. The ASCII mark is used where
the locale is not UTF-8.

| State | Mark | ASCII | Colour | Meaning for the operator |
|---|---|---|---|---|
| waiting | `…` | `.` | grey | Not startable yet. The line says what it waits for: an issue to merge, the operator's mark, a list of files, or the loop. An issue that dev-org gave up on also waits, and reads `one more try follows` or `set aside`. |
| ready | `○` | `o` | grey | Can be picked at the next look. The line says whether it is next, or what holds it. |
| running | `●` | `*` | blue | An attempt is in flight: from `started` until its pull request opens or the attempt ends. dev-org's own rebase, local checks and push count as running. |
| quiet | `‖` | `=` | amber | It should be running, but has shown no sign of life for 10 minutes. Nothing is stopped. |
| checking | `◷` | `~` | cyan | A pull request is open and waits for checks. No model runs, and it holds no place. |
| needs you | `?` | `?` | yellow | It waits for the operator. The line says what is asked. |
| partial | `◐` | `%` | amber | Out of budget with work unfinished. It must be split, so it also counts as needing the operator. |
| failed | `✗` | `x` | red | An attempt ended without a result, and attempts are left. The line says why. |
| done | `✓` | `v` | green | Merged, and the issue is closed. |

An issue has one state at a time: the first row of the board page's table
that holds (BOARD-R18). An epic has no state, and neither has an issue closed
without a merge. After an attempt ends, the issue shows:

- `done` when the pull request was merged.
- `partial` when the engine time ran out.
- `failed` until the next attempt starts, while attempts are left. When 3 of
  3 have failed, it shows `waiting` until the one attempt with the strongest
  engine starts, and `waiting` again if that fails and it is set aside.
- `waiting` when the attempt was stopped, as when the loop paused. After a
  question it shows `needs you`.
- `needs you`, of the kind `stopped`, when the operator ended the attempt
  with `dev-org stop <issue>`: `stopped by you at 09:31`.
- `checking` again when a later attempt pushes to an open pull request.

How the line after the state word reads on each surface is owned there: the
command line in CLI-R10, the board's `Now` in BOARD-R19. Both give the same
state word and the same fact. The board gives times, and the command line
gives ages. In the story, line two of #13 reads
`running 9m 58s of 30m, seen 20s ago`, and its `Now` reads
`● running since 09:21, attempt 1`.

## The loop and the sources

The loop itself has three states the operator or dev-org chose, and a
fourth, `lost`, when it died.

| State | Meaning |
|---|---|
| `running` | It looks every 60 seconds: it picks, starts and merges. |
| `paused` | dev-org paused it, and the line says why. It starts no attempt. It still merges green pull requests and takes `answer` and `approve`, unless GitHub is the cause. A pause for lack of credit, or for a refused key, needs the operator: it is an item of its own, named `loop`. A pause for a limit that resets, or for GitHub, ends by itself. |
| `stopped` | The operator asked it to stop with `dev-org stop`, and it is stopped from that moment. Nothing new starts and nothing merges. `dev-org stop` with no issue never cuts an attempt: one already running runs on to its own end, and views say so on that attempt's line, `runs on after the stop`. The process exits when the last attempt ends (DEL-R19). The operator chose it, so it does not count as needing the operator. |
| `lost` | The loop's lock names a process that is gone, and nobody asked it to stop. Line 1 of `dev-org status` carries the alarm `LOOP LOST:`, a later line reads `the loop ended at 09:24 without a stop`, and the command `dev-org start` follows on a line of its own (CLI-E26). It holds until the next start writes the old loop's end. dev-org starts it again within 60 seconds (DEL-R17). |

The story's variant `loop-killed` shows a lost loop before its restart.

A source is the log, the board on GitHub, or the engine. Each is in one of
three states.

| State | Meaning |
|---|---|
| `ok` | The last read worked and is recent. |
| `stale` | The last good read is older than the view allows. The view names its age, as in `board stale, read 09:12`. |
| `unreachable` | The last read failed. The view says since when and why. |

What only a lost source knows reads `unknown since 09:28`, never zero and
never an empty row. A count that may be too low reads `at least 2`
(CLI-R18).

Line 1 of every overview counts what needs the operator: `0 need you`,
`1 needs you`, `2 need you`. One word may stand in front, the first of these
that holds: `LOOP LOST:`, `LOOP PAUSED:`, `LOG DOWN:`, `loop stopped:`
(CLI-R9). An alarm is in capitals. A state the operator chose is in small
letters. The same line
heads `dev-org status`, a view of the whole log, the tmux status line and the
board's stamp. The tmux status line adds `STALE:` when its own overview has
stopped drawing (TMUX-R8). A report or a record names its file in capitals
before the count, as `ITERATION 1: 1 needs you` (GEN-R7). That word is no
alarm.

## What needs you

"Needs you" has four kinds, each with one way to answer.

| Kind | Example from the story | The operator answers with |
|---|---|---|
| question | #15 asks which payment provider to use | `dev-org answer 15 "<your answer>"` |
| approval | a pull request dev-org may not merge itself, as #22 in the variant `protected` | `dev-org approve <issue>` |
| split | #16 is partial and must be split | `dev-org approve 16`, after reading the proposed split with `dev-org show 16` |
| stopped | a delivery the operator stopped with `dev-org stop <issue>`, `stopped by you at <time>`; or the loop paused, as in `no-credit` | fix the cause, then `dev-org deliver <issue>` or `dev-org start` |

- Each item says what is asked, in full, and ends with the exact way to
  answer. `<your answer>` and `<your words>` stand for the operator's
  words, in `answer` and in `say` (CLI-R1). A command with a
  placeholder is never run as it stands: text that is a single `<...>` token
  is refused (CLI-R1).
- The kind `stopped` is a need. The loop state `stopped`, which the operator
  chose, is not. Neither is the label `stopped`: it marks work that dev-org
  gave up on, as #13 in the variant `three-fails`, and asks nothing.
- The count covers every item of the four kinds, partial issues included.
  The paused loop counts as one item. A loop the operator stopped does not
  count.
- Items are listed oldest first, and the paused loop last, under the handle
  `loop`.

## Handles and names

- **The issue number is the handle.** The operator types `13` or `#13`; in
  bash, `#13` must be quoted. Human output shows `#13` and the title: cut to
  fit in a list, wrapped in `dev-org show`.
- **Voice** says "issue 13, two-decimal prices" the first time: the number
  and the short name. After that it says "issue 13". A pull request is "its
  pull request", never a second number (VOICE-R8).
- **Attempts are numbered** per issue: `attempt 2`. Against the limit,
  failed attempts are counted apart, after a comma: `attempt 2, 1 of 3
  failed`. When a failure leaves attempts, the next is announced as
  `attempt 2 follows, 1 of 3 failed`. A stopped attempt keeps its number
  and is not counted as failed. Never write `attempt 2 of 3`.
- **A pull request** is `PR #22` in a view, and "pull request #22" in a
  sentence.
- **The loop** is the handle `loop` where it needs the operator.
- **A tmux window** of a delivery is named by its issue number, `13`.
  Window 0 is `status` and window 1 is `loop`.
- **A delivery branch** is `devorg/<issue>-<slug>`, for example
  `devorg/13-two-decimal-prices`. The slug comes from the short name, or else
  from the title, in at most 30 characters (GIT-R1). Today:
  `devorg-t-GH-13-fix`.

## Times

- People see local wall-clock time. The log shows `HH:MM:SS`. Other views
  show `HH:MM`. A view that draws itself again in place shows its read time
  as `HH:MM:SS`, so a stuck view can be told.
- A view that shows times names the zone once, as `read 09:31 CET`. The zone
  is the abbreviation in force, `CEST` in summer.
- Seconds are dropped, never rounded.
- An age has one unit, rounded down: `20s ago`, `41m ago`, `3h ago`.
- A duration has its two largest units, the second with two digits: `38s`,
  `7m 42s`, `5m 05s`, `30m 00s`, `1h 05m`.
- A limit keeps its own unit: `of 30m`.
- Another day is named: `since yesterday`, `yesterday 16:40`, then
  `30 Nov 16:40`. A date alone reads `2 Dec 2026`. A day line in the log
  reads `-- Wednesday 2 December 2026 --`.
- Text dev-org writes on GitHub gives times, never ages: `2 Dec at 09:20 CET`.
- `--json` carries ISO 8601 in UTC: `2026-12-02T08:31:00Z`. A duration there
  is whole seconds, in a field whose name ends in `_s`.
- Voice says one unit, rounded down, in words: "20 seconds ago", "for 9
  minutes", "just now" under one second. A spoken answer holds no clock time
  (VOICE-R9).

## Widths, cuts and separators

- **Standard form:** at most 80 columns. **Narrow form:** at most 40,
  chosen when the terminal is narrower than 80, or with `--narrow`. The
  width is the terminal's, else `COLUMNS`, else 80, and never more than 80
  (CLI-R14).
- A caption says `40 columns` when an example shows the narrow form.
- Every mark and `…` takes one column, as a UTF-8 terminal draws them when
  East Asian ambiguous characters are narrow, the usual setting.
- Long text is cut, never wrapped by accident. A title in a list is cut at
  the right and ends in `…`, or `...` where the locale is not UTF-8. A path
  is cut at the left, so the file name stays. Each surface page says where
  its cuts fall.
- Never cut: a command the operator is meant to run, a question from a
  session (it wraps), the mark and the state word, and `(claimed)`.
- Text dev-org writes on GitHub has at most 80 characters on a line, and a
  line ends where a sentence or an item ends.
- On the project board, the parts of a heading or the stamp are joined by a
  middle dot, ` · `; its ASCII form is ` - `. Other views join parts with a
  comma or a colon.

## What dev-org creates carries its name

dev-org changes only what it created and marked as its own (principle P9).
These are its marks.

| What | Its name or mark | Owned by |
|---|---|---|
| tmux | The session `devorg`. The user option `@devorg` on the session and on every window it creates. `@waiting`, set to `box`, on a window that waits on the operator. | [tmux](surfaces/tmux.md) |
| Branches | `devorg/<issue>-<slug>` | [commits and pull requests](surfaces/commits-and-pull-requests.md) |
| Labels it sets | `needs:human`, `stopped`, `needs:split`, `partial`. The operator sets `type:delivery`, `type:epic`, `prio:1` to `prio:3`, `ready` and `area:<name>`. | [the board](surfaces/board-and-issues.md) |
| Comments | A hidden last line, `<!-- devorg:<kind> -->`. An epic's progress block stands between `<!-- devorg:progress -->` and `<!-- /devorg:progress -->`. | the board, commits and pull requests |
| Commits | The trailers `Issue:`, `Attempt:`, `Engine:` and `Model:` | commits and pull requests |
| GitHub identity | Its own bot account; in the story `dev-org-app[bot]` | [delivery](delivery.md) |
| Files | `~/.config/dev-org/` for what the operator gave it, and `~/.local/state/dev-org/` for what it made. `XDG_CONFIG_HOME` and `XDG_STATE_HOME` move them (GEN-R44). | delivery |
| Its record of ownership | `~/.local/state/dev-org/created.jsonl`: one line for each thing it created or removed | delivery |
| Engine processes | `DEVORG_ATTEMPT=<issue>.<attempt>` in the environment of every session it starts | delivery |

## Action classes and confirmation

| Class | Examples | Command line | Voice |
|---|---|---|---|
| look | status, log, show, next, transcript | no confirmation | no confirmation |
| steer | say, answer, start, stop, deliver | the command is the confirmation; `--dry-run` shows what would happen | read back what will be done, then a clear spoken yes |
| decide | approve (merge, split), anything that closes, deletes or changes rules | the command is the confirmation; `--dry-run` shows what would happen | not by voice in this generation |

- `start`, `stop`, `deliver`, `say`, `answer` and `approve` take `--dry-run`.
  A dry run makes the same checks as the real command and changes nothing.
  Its last line reads `nothing was` and the command's own word, such as
  `nothing was started`.
- By voice, the steer class is three actions: answering a question, saying
  words to a running delivery, and starting or stopping the loop
  (OD-VOICE-2). `dev-org deliver` and `dev-org stop <issue>` are steer
  commands that voice does not offer. `dev-org stop <issue>` ends that
  issue's running attempt now; voice refuses it and gives the command to
  type at a terminal.
- No command waits for typed input.
- A spoken yes is carried by a code that works once, for 120 seconds. Every
  change made by voice waits for a yes (OD-VOICE-8).
- A command from inside an engine session carries `DEVORG_ATTEMPT`, so it is
  never the operator. A steer or decide command refuses it with exit code 4
  (DEL-R23).
- `dev-org whoami` says which classes the caller may use. On the hub the
  operator may use all three.

## Exit codes and machine names

Every command exits with one of six codes. With `--json`, an error carries
one `code` value.

| Code | Meaning | `code` with `--json` |
|---|---|---|
| 0 | Done, or a true "there is nothing" | none |
| 1 | It was tried and it failed | `failed`, `wrong_state`, `no_such_issue` |
| 2 | The command was typed wrongly | `usage` |
| 3 | Something this command needs cannot be reached (the log, the board, the engine) | `unreachable` |
| 4 | Not allowed here | `not_allowed` |
| 5 | Not built yet | `not_built` |

- The code says whether the command did what was asked, not whether the
  organization is healthy: `dev-org status` exits 0 while the loop is
  stopped.
- A guard that refuses, as when `dev-org deliver 14` waits for #12, exits 1
  with `code` `wrong_state` and the guard's `reason`. It is not exit code 4.
- Ctrl-C ends any long-running command with exit 130, and no traceback (LOG-R19, CLI-R42).
- A command with codes of its own lists them on its page, such as `attach`
  on the tmux page.

Each `--json` object names its shape as `"schema": "dev-org.<name>.v1"`.
Within one version, fields are only added.

| Schema | Printed by | Owned by |
|---|---|---|
| `dev-org.status.v1` | `dev-org status --json` | [command line](surfaces/command-line.md) |
| `dev-org.issue.v1` | `dev-org show <issue> --json` | command line; the board and pull-request pages add fields |
| `dev-org.next.v1` | `dev-org next --json` | command line |
| `dev-org.transcript-entry.v1` | `dev-org transcript <issue> --json`, one per line | command line |
| `dev-org.doctor.v1` | `dev-org doctor --json` | command line |
| `dev-org.whoami.v1` | `dev-org whoami --json` | command line |
| `dev-org.flow.v1` | `dev-org flow --json` | command line |
| `dev-org.result.v1` | every command that changes something | command line |
| `dev-org.error.v1` | every error with `--json`, on stderr | command line |
| `dev-org.event.v1` | `dev-org log --json`, one per line | [log](surfaces/log.md) |
| `dev-org.pull-request.v1` | the `pull_request` member of `dev-org show <issue> --json` | commits and pull requests |
| `dev-org.engine-report.v1` | the engine's report on an attempt, read by dev-org | commits and pull requests |
| `dev-org.voice.v1` | every answer of a voice tool | [voice](surfaces/voice.md) |
| `dev-org.generation.v1`, `dev-org.iteration-report.v1` | the generation record and the iteration report | generations |

## How examples are written

- A line that starts with `$` is what the operator types.
- `[exit 3]` under a command's output is its exit code. Without it, the code
  is 0.
- A line `...` stands for lines left out.
- stdout is a command's normal output. stderr is a second stream, for
  errors and hints, which a program that reads the result ignores. A line
  that starts with `error:`, `warning:` or `hint:` goes to stderr. So do the
  `why:` and `next:` lines under an `error:` line.
- Unless its caption names a variant or a time, an example shows the
  reference story at 09:31:00 CET, at 80 columns.

<!-- not run: an illustration of the conventions, taken from CLI-E13 -->
```text
$ dev-org show 99
error: example/shop has no issue #99
  why:  GitHub knows no issue with that number
  next: dev-org status
[exit 1]
```

## Identifiers, status and form

These marks let a test read the pages. The repository's reader,
`scripts/spec_pages.py`, checks them.

**Prefixes.** `BOX`, `CLI`, `LOG`, `TMUX`, `VOICE`, `BOARD`, `GIT`, `DEL`,
`GEN`. Rules are `<PREFIX>-R<n>`, examples `<PREFIX>-E<n>`, and decisions,
open or settled, `OD-<PREFIX>-<n>`. Each page numbers from 1, in page
order. This page, the story and the status page define no identifiers.

**Status.** A rule or an example has exactly one of two values.

- `built`: the product does exactly this today, and a test proves it.
- `target`: required, and not proven by a test today. A "Today:" sentence
  follows when the product does something else.

"Must" states a requirement on the finished system. "Today:" states how the
current product differs, and never presents a target as existing. "Today"
means generation 1 as the [status page](status.md) dates it.

**A rule** is one paragraph: its identifier in bold, its status in
backticks, the requirement, then the examples that show it. A "Today:"
sentence may follow on its own line. The paragraph may be one long line or
wrapped; a reader joins it either way.

<!-- not run: the form of a target rule, wrapped from the command-line page -->
```text
**CLI-R5** `target` Results go to stdout. Errors, warnings, hints and progress
go to stderr, and such a line starts with `error:`, `warning:` or `hint:`.
...
Today: nearly every line goes to stdout.
```

**A built rule names its proof.** Somewhere in the rule's own paragraph,
before the next blank line, it names the test that proves it, as
`tests/<file>.py::<test_name>`. The test must exist, and its assertions must
really check the rule. The reader fails a built rule that names no test, or
one that does not exist. When no such test can be named, the rule is
`target`, with a "Today:" sentence.

<!-- not run: the form of a built rule, shortened from the board page -->
```text
**BOARD-R14** `built` The loop never picks an issue labelled `type:epic`,
and never one that lacks the label `ready`. See BOARD-E6.
Proven by `src/dev_org/core/board/loop/board_loop/tests/test_board.py`,
`test_an_epic_is_not_eligible`.
```

**An example** is a caption line, then a marker line, then a fence, with no
blank line between them. The caption is the bold word Example and the
identifier, a title, and the status. A test reads this form.

<!-- not run: the form of an example, from the command-line page -->
```text
**Example CLI-E2.** The same overview on a phone, 40 columns. Status: target.
<!-- not run: target example; the product has no status command yet -->
(the fence opens here with the word text, json or markdown)
```

- Put `<!-- not run: <reason> -->` on the line directly above every fence
  that is not `console`, with no blank line between.
- A `console` fence is run by the repository's documentation test and
  compared with the page. Use it only for an example copied unchanged from
  the repository's `README.md`. Such an example may be `Status: built`.
  Never write another `console` block.
- A fence is three backticks and one plain word: `text`, `json`, `markdown`
  or `console`. No fence stands inside a fence. An issue body or a
  pull-request body is a `markdown` block without inner fences.
- A `text` block is at most 80 columns wide, or the width its caption names.

**An open decision** is a quote of three parts: what is decided, the
recommended default with an alternative, and what depends on it. The page is
written to the default.

<!-- not run: the form of an open decision, from the command-line page -->
```text
> **Open decision OD-CLI-1.** What `dev-org` prints with no command.
> Default: the status overview. Alternative: the help text; today it
> prints one line of advice.
> Depends on it: CLI-R2, CLI-E12.
```

**A settled decision** is a decision the owner has answered, so it is no
longer open. It keeps its identifier and its place on its page, and opens
with `Settled decision`. The line after its question says who settled it,
when, and to what. The pages are written to that answer, and the decision
leaves the lists of open decisions for the list of settled ones.

<!-- not run: the form of a settled decision, from the command-line page -->
```text
> **Settled decision OD-CLI-2.** Whether the daily commands are renamed now.
> Settled by the owner on 4 December 2026: the default.
> Default: rename now, and keep each old name as an alias for one generation.
> Alternative: keep today's names and change only what they print and return.
> Depends on it: CLI-R33, CLI-E12, and the command names on every page.
```

**Status words of the status page.** The [status page](status.md) says how
far each section of the old specification has come. It uses four words of
its own: live, library only, modelled and planned. They are used on that
page only, and are not the marks `built` and `target`.
