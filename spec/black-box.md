# dev-org seen from outside

This page is Part 1 of the specification, and the place to start. It says
what dev-org is, what it talks to, what crosses its boundary, and what it
promises there. It is written for a new reader, a person or an agent, who has
not seen the code. The pages it points to fill in each part with exact
examples.

All examples use [the reference story](story.md): the web shop
`example/shop` on GitHub, one operator, and dev-org on the operator's own
machine. The day is Wednesday 2 December 2026, the zone is CET, and "now" is
09:31. The words, states and marks are fixed in [the vocabulary](vocabulary.md).
[The start page](README.md) says how a rule, an example and an open decision
are read.

## In short

- dev-org is one program on the operator's own machine, the hub. It turns ready issues on GitHub into merged pull requests, and a coding agent does the work.
- The operator meets it on six surfaces: the command line, the log, tmux, voice, the board and issues, and commits and pull requests. Each has a page of its own, with exact examples.
- Beyond the hub, dev-org talks to GitHub, always under its own identity. Only the engine talks to the model provider.
- Seven promises hold at the boundary (BOX-R1 to BOX-R7). dev-org touches only what it made, acts under its own name, and writes only in its own folders.
- What needs the operator is counted first and listed last. Every surface tells one story, unreadable is never shown as empty, and tests leave live state alone.
- The operator says what is wanted, answers, approves what is protected, and decides when a new generation takes over. dev-org does the rest and says what it did.
- Almost none of this is built: every rule and example here is a target. The [status page](status.md) says what exists today.

## What dev-org is

dev-org runs a small software organization of coding agents for one
operator, on the operator's own machine. The operator writes what is wanted
as issues on GitHub, and marks the ones that may start as ready. dev-org
picks the next ready issue, and a coding agent makes the change in a working
copy of its own. dev-org checks the change, proposes it as a pull request,
and merges it under its own name once the checks pass and nothing protected
is touched. The operator follows and steers all of it from a terminal, tmux
and the phone, and dev-org asks only when a decision is the operator's.

## The boundary

**Example BOX-E1.** The context diagram: the operator, the hub, GitHub, the engine and its model provider. Status: target.
<!-- not run: a diagram, not a command -->
```text
 THE OPERATOR AT A DESK         THE OPERATOR ON THE PHONE
 a terminal, with tmux          a terminal app              the voice assistant
     |                              |                              |
     | commands and views,          | the same commands,           | speech in,
     | 80 columns wide              | 40 columns wide              | speech out
     v                              v                              v
+------------------------------------------------------------------------------+
| THE HUB: the operator's own machine                       +----------------+ |
|                                                           | the voice      | |
| +-----------------------------------------------------+   | bridge: the    | |
| | DEV-ORG, the black box                              |<--| operator's own | |
| | the loop, the log, the tmux session devorg,         |   | program, with  | |
| | folders ~/.config/dev-org, ~/.local/state/dev-org   |   | dev-org's      | |
| +-----------------------------------------------------+   | plug-in        | |
|    | starts, says, ends   ^ edits, commits,      |        +----------------+ |
|    v                      | a report, a question |                           |
| +------------------------------------+           |                           |
| | THE ENGINE: OpenCode or Claude     |           |                           |
| | Code, in a working copy of its own |           |                           |
| | for each delivery                  |           |                           |
| +------------------------------------+           |                           |
+----|---------------------------------------------|---------------------------+
     | its requests                                | dev-org's own identity:
     v                                             v reads, pushes, merges
+------------------------+          +------------------------------------------+
| THE MODEL PROVIDER     |          | GITHUB: issues and labels, the board,    |
| deepseek-v4-flash      |          | pull requests and their checks           |
+------------------------+          +------------------------------------------+
                                                   ^
                                    +------------------------------------------+
                                    | THE OPERATOR, in a browser or in the     |
                                    | GitHub app: writes issues, marks them    |
                                    | ready, reads the board and the pull      |
                                    | requests                                 |
                                    +------------------------------------------+
```

How to read it:

- The large box is the hub. dev-org is the black box inside it. The engine and the voice bridge run beside it as programs of their own.
- The operator reaches dev-org three ways: commands and tmux in a terminal, speech through the voice bridge, and GitHub. The voice bridge has two lanes, facts and words (VOICE-E1).
- dev-org reaches out two ways: to GitHub, under its own identity, and to the engine. Only the engine talks to the model provider.
- How the phone's terminal reaches the hub is the operator's own setup. No surface page gives dev-org a network address of its own (OD-VOICE-1).

### What crosses the boundary

| Surface | Direction | What flows | Specified on |
|---|---|---|---|
| Command line | the operator to dev-org, and back | commands such as `dev-org status` and `dev-org answer <issue> "<your answer>"`; views at 80 or 40 columns, `--json` and exit codes | [command line](surfaces/command-line.md) |
| The log | dev-org to the operator | one line for each event, read with `dev-org log`; one record shape for programs | [log](surfaces/log.md) |
| tmux | dev-org to the operator | the session `devorg`: the overview, the log, and a window for each delivery | [tmux](surfaces/tmux.md) |
| Voice | both ways, through the voice bridge | a question or an order as spoken; a sentence to read aloud; news when something needs the operator | [voice](surfaces/voice.md) |
| Issues and labels | the operator to dev-org | what is wanted, the go (`ready`), the priority | [board and issues](surfaces/board-and-issues.md) |
| The board and comments | dev-org to the operator | one card for each open issue, the stamp, notes that ask or report | [board and issues](surfaces/board-and-issues.md) |
| Branches, commits, pull requests | dev-org to GitHub, read by the operator | the branch `devorg/13-two-decimal-prices`, messages with trailers, bodies with evidence, merges | [commits and pull requests](surfaces/commits-and-pull-requests.md) |
| Checks | GitHub to dev-org | the result of the checks on each pull request | [commits and pull requests](surfaces/commits-and-pull-requests.md) |
| Reviews | the operator to dev-org, on GitHub | A review by the operator that requests changes on dev-org's pull request. It goes as words to a new attempt on the same branch. Reviews and comments by anyone else never reach the engine (GIT-R28, GIT-E19) | [commits and pull requests](surfaces/commits-and-pull-requests.md) |
| The engine | dev-org to the engine, and back | The operator's words go in. The issue's text goes in only when `ready` came from the operator, or from dev-org for an approved split, and only they have edited the body since. Otherwise the delivery is refused with the reason `untrusted_text` (DEL-R39). Out come edits, commits, a report, questions, and the time, tokens and money the engine says it used, marked `(claimed)` | [delivery](delivery.md) |
| The model provider | the engine to the provider | the engine's requests; a refusal pauses the loop | [delivery](delivery.md) |
| Settings | the operator to dev-org, on the hub | the project, engine, model, limits and protected paths; dev-org's GitHub identity; the model provider's key, which dev-org hands to the engine alone (DEL-R52) | [delivery](delivery.md) |
| Report and record | dev-org to the owner | how an iteration went; whether a new generation is at least as good | [generations](generations.md) |

### When something fails

The first five rows are outside dev-org. The last is its own loop.

| What is lost | What goes on | What stops | What the operator sees |
|---|---|---|---|
| The log store | deliveries; events are kept on the hub | every read of the log | `LOG DOWN:` before the count, and exit code 3 (CLI-E18, LOG-E15) |
| GitHub | the sessions that run | picks, pushes and merges; the loop pauses | `LOOP PAUSED:` before the count (CLI-R9) |
| Credit at the model provider | merges of green pull requests | new attempts; the loop pauses | `LOOP PAUSED: 3 need you`, and the fix (CLI-E20, VOICE-E19) |
| tmux | every delivery | only the views | `dev-org attach` says tmux is missing; every fact is still in `status`, `show` and `log` (TMUX-E11, TMUX-R28) |
| The voice bridge | everything but voice | the answers by voice | the assistant says "I cannot reach dev-org on your machine. Nothing was sent."; every fact is still at the terminal |
| The loop's own process, ended without a stop | the log, the board and every view | picks and merges; the attempt in flight ends as `stopped` | `LOOP LOST:` before the count, "the loop ended at 09:24 without a stop", and the command `dev-org start` on a line of its own, as in the variant `loop-killed` before its restart (CLI-E26) |

## The surfaces at a glance

| Surface | What it is for | Where the operator meets it | Page |
|---|---|---|---|
| The command line | Ask what is going on, and tell dev-org what to do | a terminal, at the desk or on the phone | [command line](surfaces/command-line.md) |
| The log | See what happened, in order, and follow it live | `dev-org log`, and window 1 in tmux | [log](surfaces/log.md) |
| tmux | Watch the work: the overview, the log, each delivery | the session `devorg` | [tmux](surfaces/tmux.md) |
| Voice | Ask and steer with hands and eyes busy | the voice assistant on the phone | [voice](surfaces/voice.md) |
| The board and issues | Say what is wanted, and see how far it has come | GitHub, in a browser or the app | [board and issues](surfaces/board-and-issues.md) |
| Commits and pull requests | Read what changed and why, and approve what is protected | `git log`, and the pull requests on GitHub | [commits and pull requests](surfaces/commits-and-pull-requests.md) |

Each surface page shows the normal case, the empty case and at least one
failure, with exact text. Two pages hold what spans the surfaces: what one
delivery promises ([delivery](delivery.md)), and how iterations and
generations go ([generations](generations.md)).

## A day with dev-org

The steps follow the reference story. Several fall at 09:31, the story's
"now"; each example shows the state at the minute it names.

1. **Before 09:00: write down what is wanted.** Each change is a slice: why, two or three acceptance criteria, the files it expects to touch, and what it depends on (BOARD-E2). The label `ready` and a priority are the operator's go. At 08:31 the operator also starts #15 by hand, with `dev-org deliver 15`.
2. **08:59 to 09:00: check the hub, then start the loop.** `dev-org doctor` finds all 14 checks in place and names the accepted risk of an engine with no container (DEL-E2). `dev-org start` writes `loop started`. At 09:00:05 the loop sees three ready slices and two that wait, and picks #11 (BOARD-E6, LOG-E3).
3. **09:00 to 09:20: #11 goes from picked to merged without the operator.** The engine commits twice, the local checks pass, and pull request #21 opens at 09:11:48 with every criterion checked (LOG-E1, GIT-E2, GIT-E5). The checks are green at 09:19:30, so dev-org merges, closes #11 and cleans up (GIT-E6, BOARD-E4, DEL-E1).
4. **09:31: a glance at the phone.** `dev-org status` in the phone's terminal fits 40 columns: 2 need you, one delivery running, one checking (CLI-E2). The same count heads the tmux status line and the board's stamp (TMUX-E2, BOARD-E1).
5. **09:31: the morning's news by voice.** "Anything new from dev-org?" gives what happened since 09:15: #11 done, a pull request for #12, #13 started (VOICE-E3). "What needs me?" names the split of #16 and the question on #15, with the way to answer each (VOICE-E4).
6. **09:31: watch #13 in tmux.** `dev-org attach 13` goes to window 13 of the session `devorg`. It shows what the engine reported (`seen`) beside what dev-org checked itself (`checked`) (TMUX-E6, TMUX-E7). The transcript stands beside it at 120 columns, and on a phone it is `dev-org transcript 13` (TMUX-E8, CLI-E7).
7. **09:31: steer it.** `dev-org say 13 "Keep the currency symbol in front of the amount."` puts the words into the running session, and the log records them as `said` (CLI-E10). By voice it is the same, after a read-back and a spoken yes (VOICE-E8).
8. **08:50 and 09:31: answer the question on #15.** At 08:50 the session on #15 stopped to ask, and the question came as a note on the issue and as news on the phone (BOARD-E7, VOICE-E10). `dev-org answer 15 "Use the card provider's own invoice product."` makes #15 ready again; by voice it takes a read-back and a yes (CLI-E10, VOICE-E5).
9. **09:31: review and approve.** #16 ran out of time yesterday and waits as draft pull request #19, with a proposed split (GIT-E12, BOARD-E8). The operator reads it with `dev-org show 16`, then says yes with `dev-org approve 16`, which creates #23 (CLI-E5, CLI-E10, BOARD-E9). A change in a protected class, such as CI, waits for the same kind of yes (GIT-E15, DEL-E6).
10. **Any time, and at the end of an iteration: read how it went.** Asked about today at 09:31, the voice recap gives 4 issues worked on, 1 done, nothing failed, and 2 that need the operator (VOICE-E7). When the last slice of an iteration is merged, dev-org writes the iteration's report, which ends with what waits on the owner (GEN-R6, GEN-E3).

## Promises at the boundary

**BOX-R1** `target` dev-org changes only what it created and marked as its
own. On the hub that is its working copies, the engine processes it started,
the tmux session `devorg` and its windows, and its two folders. On GitHub it
is the branches that start with `devorg/`, its pull requests, its own labels
and its comments. [The vocabulary](vocabulary.md) lists the mark each one
carries. It removes a thing only when its record proves it made it, and it
says what it left alone (DEL-R36). Three changes to text it did not write are
allowed, and the board page lists them (BOARD-R38). See LOG-E16, TMUX-E11 and
GIT-E8. Today: the loop's start stops only engine processes that carry
dev-org's mark (#371), but working copies and branches carry no record. A
script outside the product merges pull requests that a person opened
(DEL-R10).

**BOX-R2** `target` dev-org acts on GitHub under its own identity: the bot
account of its GitHub App, `dev-org-app[bot]` in the story. It reads, pushes,
opens, labels, comments and merges as that account, and it is the author of
every commit made in a delivery. The operator's login is the operator's
alone. So GitHub itself shows who made a change and who merged it. See GIT-E1
and GIT-E6, and the table under DEL-R26. Today: three identities act. The App
opens pull requests, the operator's login reads issues and a script merges
with it, and the operator's git credentials push.

**BOX-R3** `target` On the hub dev-org writes only in its two folders:
`~/.config/dev-org/` for what the operator gave it, and
`~/.local/state/dev-org/` for what it made. Working copies, the record of what
it created, and events kept for the log all lie in the second. Beyond them it
writes only to the log store, to GitHub, and to the tmux session it owns. See
the `folders` row of DEL-E2, and DEL-R28. The engine runs as the operator's
user with no container, so it can reach further: the accepted risk of
OD-DEL-2. Today: dev-org's files lie in three places and a database. Among
them are a temporary folder, and events written into the folder for settings.

**BOX-R4** `target` What needs the operator is counted first and listed last,
on every surface. The count is the one on line 1 of `dev-org status`, never a
count of windows or cards. An alarm may stand in front of it, as in
`LOOP PAUSED: 3 need you`. The same count heads the tmux status line, the
board's stamp, a view of the whole log, and the first sentence of a spoken
overview. The list is the last block, where the eye lands in a terminal and
the ear lands in speech. Each item ends with the exact way to answer. The
board is the one exception: `Needs you` is its first column (BOARD-R17). See
CLI-E1, TMUX-E2, LOG-E3, BOARD-E1 and VOICE-E4. Today: no command counts what
needs the operator, and nothing lists it.

**BOX-R5** `target` Every surface tells the same story in the same words. A
piece of work keeps its number, title, state word and mark on the command
line, in the log, in tmux, on the board and in `--json`. Voice says "issue",
the number and a short name (VOICE-R8). Every surface takes what
happened from the log, and what is wanted from GitHub; none keeps an account
of its own (LOG-R1). See BOX-E2. Today: one issue has seven spellings, and the
views disagree with each other.

**Example BOX-E2.** One story on every surface: #13, and the count of what needs the operator, at 09:31. Status: target.
<!-- not run: target example; lines gathered from the surface pages, which the product does not print yet -->
```text
dev-org status: line 1, and the two lines of #13
  2 need you
  ● #13 Prices show two decimals everywhere
    running 9m 58s of 30m, seen 20s ago
dev-org log 13: line 1
  ● #13 Prices show two decimals everywhere
tmux: the status line, and row 1 of window 13 on a phone
  2 need you status loop 12◷ [13●] 15? 16◐
  ● #13 running                since 09:21
the board: the stamp, and the card of #13
  2 need you · 09:30 CET
  #13 Prices show two decimals everywhere
    ● running since 09:21, attempt 1
voice: the first sentence of devorg_status, and of devorg_delivery
  The loop is running with 1 delivery, and 2 things need you.
  Issue 13, two-decimal prices, is running: attempt 1, for 9 minutes.
git: the trailer of its commit
  Issue: #13
dev-org show 13 --json: two of its fields
  "state": "running"
  "line": "running 9m 58s of 30m, seen 20s ago"
```

How to read it:

- `#13`, the title, the word `running` and the mark `●` are the same wherever they appear. The count is the same 2 everywhere. Voice says "issue 13" and the short name, as VOICE-R8 says.
- Each line is copied from the page of its surface: CLI-E1, LOG-R12, TMUX-E2 and TMUX-E6, BOARD-E1, VOICE-E2 and VOICE-E6, GIT-E4, and CLI-E23. A change there changes this example too.

**BOX-R6** `target` Nothing is shown as empty that could not be read. A
source that cannot be read is named as unreachable, with since when, why, and
the next step. A fact only that source knows reads `unknown`. A count that
may be too low reads `at least`, and a command exits with code 3. A true
nothing is said in words, and exits with code 0. See CLI-E18, LOG-E15,
TMUX-E16, VOICE-E18, GIT-E17 and GEN-E11. Today: with the log store down, a
look back opens with the degraded-source banner (t-GH-614), and a plain
`follow` opens with the same banner and marks its fallback rows `partial`.

**BOX-R7** `target` Tests never touch the operator's live state: the log
store, dev-org's two folders, processes, the tmux server and GitHub. A test
gives dev-org stand-ins for the board, the pull requests, the engine and the
clock, and a state folder of its own (GEN-R44). The log's writer refuses the
operator's store under a test (LOG-E6). A tmux call without the test's own
server fails before it is sent (TMUX-R27). After the suite, the operator's
state is as it was (DEL-R38). Today: some tests still write into the
operator's live log (#617).

## What the operator still does

Between the operator's decisions dev-org works alone, and says what it did.
Four kinds of thing wait on the operator: a question, an approval, a split,
and a stop. A stop is a loop paused for want of money or access, or one the
operator made with `dev-org stop 13`. They are what "need you" counts, and
each has one way to answer. Work that dev-org gave up on is not among them:
it gets one more attempt with the strongest engine, and is then set aside for
a daily report (DEL-R14). The rest of the operator's part is in the table.

| The operator's part | How | Shown in |
|---|---|---|
| Say what is wanted, and when it may start | write the issue, then add `ready` and a priority | BOARD-E2, BOARD-E6 |
| Answer a question | `dev-org answer 15 "<your answer>"`, or by voice | BOARD-E7, VOICE-E5 |
| Stop one delivery now, and leave the others running | `dev-org stop 13` at a terminal, never by voice. The work so far stays on its branch, and `dev-org deliver 13` starts it again | CLI-E24, DEL-R45 |
| Approve a change in a protected class | read the pull request, then `dev-org approve 12` | GIT-E15, DEL-E6 |
| Approve a split | `dev-org show 16`, then `dev-org approve 16` | CLI-E5, BOARD-E8 |
| Fix what stopped dev-org | add credit, then `dev-org start` | CLI-E20 |
| Look at what was set aside, when it suits | the daily report; to bring an issue back, fix the cause, then `dev-org deliver 13` | DEL-E12, BOARD-E14 |
| Approve a new version of the specification | `dev-org approve` on the issue that asks. Every open decision the owner has not changed is then taken by default; one marked `hold` keeps the slices that depend on it waiting | GEN-R3, GEN-E3 |
| Decide the switch to a new generation | the four lines at the end of its record | GEN-E5, GEN-E14 |
| Keep the outside in order | money at the provider, the protection of the main branch, dev-org's GitHub identity | DEL-E2 |

The protected classes are these (DEL-R22):

- the specification and its examples, except a change that only moves a rule or example from `target` to `built` together with the test that proves it (GEN-R18);
- the rules for merging and autonomy;
- permissions and policy;
- secrets and identity;
- CI and branch protection;
- supervision and clean-up code.

A change in one of them waits for `dev-org approve <issue>`. Nothing that
decides is done by voice (VOICE-R21).

### What dev-org is not, in this generation

| Not in this generation | What stands in its place | Said in |
|---|---|---|
| A web dashboard | `dev-org status`, the tmux session `devorg`, and the board | OD-BOX-1 |
| A container around each attempt | a working copy of its own, and a written, accepted risk | OD-DEL-2 |
| Approval, merge or deletion by voice | the command line, with the command read out | VOICE-R21 |
| More than one project on one hub | one project; a second one in the settings is refused; more projects are more hubs | DEL-R9, OD-BOX-2 |
| Levels of autonomy that a project can switch | one merge rule with protected classes, the same for every issue | OD-GIT-2, OD-DEL-12 |
| A planning step before each issue | the writer of a slice plans in its why and its criteria | OD-BOARD-12 |
| Seven capabilities of the inside document | text, until a surface page needs them | GEN-R45, OD-GEN-8 |

## The inside, in one paragraph

Inside the box, one loop runs on the hub. Every 60 seconds it reads GitHub,
merges what may merge, and picks the next ready slice whose files are free.
It makes a working copy and a branch, starts the engine there, and gives the
attempt 30 minutes of engine time. Then it runs the project's checks, pushes,
opens the pull request, and waits for the checks with no model running. Every
step is an event in one log, and every limit is a line in one settings file.
The [delivery page](delivery.md) gives that course step by step, with its
limits and failures. The [generations page](generations.md) says how dev-org
builds and judges its successor from this specification. Roles,
architecture, policy, state and the acceptance tests are in the
[inside document](../dev-org-specification.md). Where it differs from these
pages on what the operator sees, these pages apply.

## Open decisions

When the owner approves a frozen version, each decision below that the owner
has not changed is taken by its default (GEN-R3).

> **Open decision OD-BOX-1.** Whether dev-org has a web dashboard in this generation.
> Default: no. The live picture is `dev-org status`, the tmux session `devorg` and the board, and all three fit a phone. The owner asked for small commands rather than a dashboard. The dashboard of the inside document stays text (GEN-R45).
> Alternative: a read-only page in a browser that shows the overview and the log, for the phone.
> Depends on it: GEN-R45, OD-GEN-8, OD-GEN-10, and the table of what dev-org is not.

> **Settled decision OD-BOX-2.** How many projects one hub serves.
> Settled by the owner on 13 December 2026: the default, with a parent above
> the hubs. The owner's words, translated: "I would rather be able to spread
> the organisation so that not everything goes down when something happens to
> my laptop." Several projects run as several hubs, one per project, under a
> small parent that holds the list of hubs and gathers what waits on the
> owner ([ADR-DEV-030](../decisions/ADR-DEV-030-project-hubs-under-a-parent-org.md)).
> Default: one. A second project in the settings is refused (DEL-R9), and every view shows one project.
> Alternative: several projects on one hub, for what the owner calls "our projects", each with its own board, branches and limits. Every view then names the project of each issue.
> Depends on it: BOX-E1, DEL-R9, LOG-R12, OD-LOG-6.

## How this page is checked

- **BOX-E1 is a picture.** A reader checks it against the table of what crosses the boundary: every arrow has a row there.
- **BOX-E2 is checked through the pages it quotes.** Each indented line must appear, character for character, in what the product prints for that surface. The story is played to 09:31, as those pages say.
- **The rules are checked where their examples are.** BOX-R1, BOX-R3 and BOX-R7 are also properties over every variant. The guard of DEL-R38 compares the operator's state before and after. The stand-in for GitHub sees no change to anything dev-org did not make.
- **The gap is counted.** Both examples on this page are `target`.
