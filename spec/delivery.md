# What one delivery promises

A delivery is the whole course of one issue through dev-org, from picked to
merged or stopped. This page says what dev-org promises on that course: the
steps, the limits, what it does when something fails, and what it never does.
The operator reads it to know what to expect and what to do; an agent reads
it to build the delivery path and its tests. It covers deliveries on a hub
with one project. They run on the node `local`, unless the operator names a
rented node, which OD-GEN-8 keeps with one example (DEL-E19). Levels of
autonomy that a project can switch are the open decision OD-DEL-12.

## In short

Each line is a requirement on the finished system. Today's product meets only
some of them: the "Today:" sentence of each rule says where it differs.

- One issue becomes one pull request: picked, worked on, checked, merged, closed, cleaned up. Every step is a line in the log.
- Every start has an end. An attempt ends as merged, partial, failed or stopped, and the line says why.
- dev-org never pushes to the main branch, and a partial delivery never closes its issue.
- One delivery per issue at a time, and one loop per hub. No model runs while a pull request waits for checks.
- The limits are few, and each is one line in the settings file: 30 minutes per attempt, 3 failed attempts, 2 deliveries at once, quiet after 10 minutes.
- dev-org supervises itself and changes only what it created. What it cannot solve, it hands to the operator with the exact way to answer.
- The engine gets one brief and the operator's words. An issue's text reaches it only as the operator approved it, and what the engine says it used is shown as claimed.
- Today: the program stops when the pull request opens. A shell script outside it merges and supervises.

## What the operator sees

### One delivery, step by step

This is the story's issue #11, "The cart total includes shipping", in the
project `example/shop`, on Wednesday 2 December 2026. Times are CET. This is
the target: today the program takes steps 1 to 8, with the push before the
local checks, and stops there.

| Step | What dev-org does | State after |
|---|---|---|
| 1 | 09:00:05. Picks #11: highest priority, ready, nothing it depends on is open. | ready |
| 2 | 09:00:05. Makes the checks of DEL-R33. Makes the working copy and the branch `devorg/11-cart-total-shipping` from the newest main branch. | ready |
| 3 | 09:00:07. Starts attempt 1: engine opencode, model deepseek-v4-flash, node local. | running |
| 4 | 09:06:40 and 09:10:15. Records each commit the engine makes, and each edit. | running |
| 5 | 09:10:50. Sees the engine's turn end after 10m 43s. From here no model runs for #11. | running |
| 6 | 09:11:30. Moves the branch onto the newest main branch if that has moved (a rebase; it had not). Runs the project's own checks in the working copy: passed, in 38s. | running |
| 7 | 09:11:45. Pushes the branch. | running |
| 8 | 09:11:48. Opens pull request #21 under its own identity. | checking |
| 9 | Until 09:19:30. Waits for the checks. No model runs. The loop is free, and picks #12 at 09:12:05. | checking |
| 10 | 09:19:30. Reads the result: 6 of 6 checks passed, in 7m 42s. | checking |
| 11 | 09:20:02. Merges #21 under the rule of DEL-R21. Makes sure that issue #11 is closed and shows done on the board (DEL-R4). | done |
| 12 | 09:20:03. Removes what it made for #11: the working copy, the local branch, the branch on GitHub, tmux window `11`. | done |

The events, in order: `delivery.picked`, `delivery.started`, `work.committed`
and `work.edited`, `session.ended`, `checks.local`, `branch.pushed`,
`pr.opened`, `pr.checks`, `pr.merged`, `issue.closed`, `cleanup.done`. Steps
2 and 9 write none, unless step 2 refuses (`delivery.refused`).

`running` lasts from `delivery.started` until the pull request waits for
checks, or the attempt ends, so it includes dev-org's own rebase, checks and
push. A later attempt on an open pull request turns `checking` at its push.

Why one at a time in this story: #11, #12 and #13 all expect to touch
`shop/templates/cart.html`. So each is picked at a look after the one before
it leaves `running` (DEL-R15).

**Example DEL-E1.** The log lines of #11 from picked to done; `edited` lines are left out. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:00:05  #11  picked         The cart total includes shipping
                              why: priority 1, ready, depends on nothing open
09:00:07  #11  started        attempt 1: opencode, deepseek-v4-flash, local
09:06:40  #11  committed      feat: Add shipping to the cart total (3 files)
09:10:15  #11  committed      test: Cover a cart that qualifies for… (1 file)
09:10:50  #11  engine done    turn ended after 10m 43s; 2 commits
09:11:30  #11  checks passed  local checks, in 38s
09:11:45  #11  pushed         devorg/11-cart-total-shipping
09:11:48  #11  PR opened      #21; waits for checks; no model runs
09:19:30  #11  checks passed  PR #21: 6 of 6, in 7m 42s
09:20:02  #11  merged         PR #21 by dev-org
                              rule: checks green, complete, not protected
09:20:02  #11  closed         done in 19m 57s, 1 attempt; the board shows done
                              used: 10m 43s, 41k tokens, USD 0.12 (claimed)
09:20:03  #11  cleaned up     working copy, local branch, the branch on GitHub,
                              tmux window 11
```

How to read it:

- One line is one step dev-org took or checked itself. After `engine done` no model runs: the 8m 14s from `PR opened` to `merged` cost no model time.
- `merged` says who merged and under which rule. `cleaned up` is the end: nothing of #11 is left on the hub, and its branch is gone from GitHub.
- Each change of state also shows in `dev-org status`, in tmux window `11` and on the board. The layout of a line belongs to the log page, `spec/surfaces/log.md`.

### Before the first delivery: is the hub ready?

**Example DEL-E2.** `dev-org doctor` on the hub at 08:59, with everything in place. Status: target.
<!-- not run: target example; the command does not exist yet -->
```text
$ dev-org doctor
all 14 in place, 1 note
example/shop, checked 08:59 CET

  program     ok    version 1.0.0, installed, not a development checkout
  folders     ok    ~/.config/dev-org and ~/.local/state/dev-org, yours only
  git         ok    installed
  identity    ok    dev-org's own GitHub identity: id and key in place
  github      ok    example/shop: may read issues, push, open and merge PRs
  main        ok    protected: it changes only through a pull request
  clone       ok    dev-org's own clone of example/shop, up to date
  engine      ok    opencode 2.4.3, the version dev-org was tested with
  model       ok    deepseek-v4-flash answers, and the engine uses it
  checks      ok    the project's check command is set and starts
  log         ok    the log store answers
  tmux        ok    installed
  loop        ok    not running; no other loop on this hub
  leftovers   ok    nothing dev-org made is left without a delivery
  isolation   note  the engine runs as your user, with no container.
                    This is an accepted risk for this generation.

generation   1 (program 1.0.0), from no frozen specification
installed    1 (current)

start the loop with:
  dev-org start
```

How to read it:

- This page owns which checks are made and which are required (DEL-R32). The layout belongs to the command-line page: CLI-R24, and CLI-E20 for a `MISSING` line. A development checkout is a source folder that somebody edits.
- The `isolation` note is printed every time (DEL-R31). dev-org reads the settings of the repository and never changes them: a `MISSING` line for `main` names the setting the owner must change on GitHub.

## Rules

### The course of a delivery

**DEL-R1** `target` A delivery must take the steps of the walk-through in that
order. Each step must write its event before the next step starts. Today: the
branch is pushed before the local checks, and the program stops when the pull
request opens. See DEL-E1.

The loop works at a look: it reads GitHub, merges what may merge, starts the
next attempt of each failed delivery, then picks. A review in which the
operator asks for changes also starts a next attempt (GIT-R28). A later
attempt has no `picked` line. On an open pull request it has no `PR opened`
line either: its push makes that pull request wait for checks again.

**DEL-R2** `target` Every start must have an end. Each `delivery.started` is
followed by exactly one end for that attempt: `pr.merged`, or
`delivery.finished` with `PARTIAL`, `FAILED` or `stopped` and the reason.
Today: a failed attempt is recorded as `loop.delivered` with result "1", the
same event as a success. See DEL-E1, DEL-E4 and DEL-E12.

The issue then shows done, partial, failed or waiting. It needs the operator
after a question and after `dev-org stop <issue>`, but not when the attempts
are used up (DEL-R14). `session.ended` is written only when the engine's turn ends by
itself or dev-org ends it.

**DEL-R3** `target` No model may run for a delivery that is `checking`. The
engine's session ends before the pull request opens, and dev-org starts none
until checks fail. Today: the program leaves the session before it opens the
pull request, but no test proves that no engine process outlives it.

**DEL-R4** `target` An issue must be closed only by the merge of a complete
pull request that carries the closing line. dev-org then closes it itself if
it is still open, moves it to done on the board, and only then writes
`issue.closed`, trying again at every look. Today: the board is not moved.
See DEL-E1.

### What dev-org never does

**DEL-R5** `target` dev-org must never push to the main branch. It pushes only
branches whose names start with `devorg/`; the main branch changes only when
a pull request is merged. Today: dev-org's own code pushes only the delivery
branch, but the engine holds the operator's credentials. See DEL-E1.

**DEL-R6** `target` A partial delivery must become a draft pull request
labelled `partial`. Its text must hold no closing word before the issue's
number, in any sentence. The draft stays open, and the issue is picked again
to finish it (DEL-R12); `needs:split` comes only with the third failed
attempt. Today: the draft and both labels
are made, and
`src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py::test_a_budget_reached_delivery_opens_a_draft_pr_that_does_not_close`
proves that much. But the draft ends "it does not close" and the issue's
number, and GitHub's keyword rule does not read "not". See DEL-E4.

**DEL-R7** `target` An attempt in which the engine changed nothing must open
no pull request. Today: this holds in a fresh working copy, and
`src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py::test_a_delivery_with_no_engine_commit_opens_no_pr`
proves that much. In a working copy kept from an earlier attempt, the old
commits are taken for new work. See DEL-E12.

**DEL-R8** `target` Only one delivery of an issue may be in flight at a time,
whoever asks; the loop and `dev-org deliver` take the same lock on the hub.
It is in flight from `picked` until the merge, `PARTIAL`, used-up attempts or
a refusal. A `stopped` end that a person caused also ends it: `dev-org stop
<issue>`, `ready` taken off, or the issue or pull request closed. Today: a
claim guards this only while PostgreSQL answers; two loops have picked the
same issues. See DEL-E3.

**DEL-R9** `target` Only one loop may run on a hub. `dev-org start` while it
runs must start nothing, say so, and exit 0. While it is paused, the command
tests the cause again: it resumes the loop, or says why not and exits with
code 1. A second project in the settings is refused. Today: two loops have
run at once. See DEL-E3 and DEL-E10.

**Example DEL-E3.** At 09:31 the operator asks for what already runs: a second loop, then a second delivery of #13. Status: target.
<!-- not run: target example; start does not exist yet, and deliver takes --issue and prints other words -->
```text
$ dev-org start
loop already running since 09:00 CET
nothing was started
$ dev-org deliver 13
error: #13 was refused: a delivery of #13 is already in flight
  why:  attempt 1 started at 09:21 CET
  next: dev-org show 13
[exit 1]
```

**DEL-R10** `target` dev-org must change only what it created, on the hub and
on GitHub: its branches, pull requests, labels and comments, its working
copies, processes and tmux windows. Today: the merging script also rebases
and merges pull requests that a person opened. See DEL-E15 for processes.

### Limits

| Limit | Value | Line in `[limits]` | What the log says when it is reached |
|---|---|---|---|
| The loop looks at the board | every 60 seconds (OD-DEL-10) | `look_every = "60s"` | Nothing. It is a rhythm, not a ceiling. |
| Engine time for one attempt | 30 minutes | `attempt_time = "30m"` | `PARTIAL` `attempt 1 after 30m 54s: out of time, 2 of 4 criteria met (claimed)`. See DEL-E4. |
| Failed attempts on one issue before dev-org gives up on it | 3, then one more with the strongest engine (DEL-R14) | `attempts_per_issue = 3` | `FAILED`, then `3 of 3 failed; attempt 4 follows with the strongest engine`. See DEL-E12. |
| Deliveries running at once | 2, and only when their expected files do not overlap | `running_at_once = 2` | `idle` `2 of 2 deliveries are running` |
| No sign of life before a delivery is shown as quiet | 10 minutes | `quiet_after = "10m"` | `QUIET` `no sign of life for 10m 00s`, then whether the engine still runs. See DEL-E13. |
| Time for the local checks of one attempt | 30 minutes | `local_checks_time = "30m"` | `CHECKS FAILED` `local checks did not end within 30m` |
| Wait for the checks on a pull request | 60 minutes | `checks_time = "60m"` | `CHECKS FAILED` `PR #22: the checks did not end within 60m` |

**DEL-R11** `target` Every limit must be read from the `[limits]` table of
`~/.config/dev-org/config.toml`; an absent line means the value above. A
duration is a whole number above zero followed by `s`, `m` or `h`. A file
that cannot be read, or a key or value that does not parse, starts nothing:
dev-org names the file, line and key, and exits with code 1. Today: the
values are constants; only the look interval can be set. See DEL-E16.

**DEL-R12** `target` When an attempt has used its engine time, or its local
checks fail, dev-org must end the session, commit what the engine left, and
run the local checks. It pushes the branch whatever their result, and opens
the draft of DEL-R6, or updates the one the issue already has. The draft
stays open: a draft that only needs fixing is fixed, never closed. The issue
is picked again, and the next attempt continues on the same branch and pull
request, brought up to date with main. Its engine is told which checks and
tests failed last time. When the checks pass, the draft is marked ready and
merges like any other pull request. The `PARTIAL` line says whether the
checks passed. A branch with no change at all ends as `FAILED` `no_change`
instead. dev-org closes a draft in two cases only, and first tags its head as
`partial/GH-<issue>/<time>`. After three partial attempts in a row, the issue
gets `needs:split` and asks the operator, since it is likely too big for one
attempt; its parts get pull requests of their own. And when the branch can
no longer be brought up to date with main, the next attempt starts from main
in a new pull request. Today: every partial draft is tagged and closed at
once, so its issue can be picked again (#488), and the next attempt starts
from the main branch; keeping the draft open is #863. See DEL-E4.

**Example DEL-E4.** Yesterday at 16:40: issue #16 runs out of time and becomes draft pull request #19; `dev-org log 16`, read yesterday at 16:41, with `edited` lines left out. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
16:09:30  #16  started        attempt 1: opencode, deepseek-v4-flash, local
16:39:30  #16  engine done    ended by dev-org after 30m 00s: out of time; 2
                              commits
16:39:35  #16  committed      chore: Keep unfinished work… (2 files, by dev-org)
16:40:13  #16  CHECKS FAILED  local checks: 2 tests failed
                              (test_export_has_one_row_per_order_line), in 38s
16:40:20  #16  pushed         devorg/16-orders-export
16:40:24  #16  PR opened      #19, a draft, labelled partial
16:40:24  #16  PARTIAL        attempt 1 after 30m 54s: out of time, 2 of 4
                              criteria met (claimed); the local checks fail
                              used: 30m 00s, 96k tokens, USD 0.27 (claimed)
                              then: #19 stays open; attempt 2 goes on in it
```

How to read it: the issue stays open, and so does draft #19. #16 is picked
again, and attempt 2 continues on the same branch, starting with the failed
test (DEL-R12). The commit at
16:39:35 is dev-org's own (DEL-R13).

**DEL-R13** `built` A commit that dev-org makes for the engine must hold only
files the engine was seen to touch, never every changed file. See DEL-E4.
Proof: `src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py::test_a_leftover_commit_stages_only_the_engine_named_files`.

**DEL-R14** `target` Work that gave up must not wait for the operator
(OD-BOARD-14). dev-org gives up on an issue after three attempts that end as
`FAILED`, and labels it `stopped`. It gives up at once on a failure that would
only repeat: local checks in which a test fails, or a commit message that the
message check refuses. It gives up in the same way when another step keeps
failing, such as a split proposal or the reading of a pull request. A failure
that a new try may pass, such as `engine_died` or `no_change`, is followed by
the next attempt.

- **One new attempt.** The issue gets one more attempt, with the strongest
  engine dev-org has, in a fresh session. The attempt is given the causes and
  the last report, and `stopped` is off while it runs.
- **Then set aside.** If that attempt fails too, the issue is set aside. It
  carries `stopped`, nothing more starts on it, and the other work goes on.
- **A daily report** lists every issue set aside, with its cause. It gives
  their number for that day and for the days before it.
- **The way back.** The issue comes back when its text changes, or when the
  issue its cause waits for is closed. The operator can bring it back by
  taking `stopped` off, or with `dev-org deliver <issue>`.

The operator is asked only for what BOARD-R12 names. A `stopped`
attempt keeps its number but is not counted. `dev-org deliver <issue>`
counts failures from 0 again, and the numbering goes on. So a view gives the
attempt's number alone, and the failures against the limit apart from it:
`attempt 2 follows, 1 of 3 failed`. The log line `set aside` joins the log
page's catalogue with the change that builds this rule. Today: three failed
attempts add `stopped`, and the issue can then get three more attempts, time
after time. Some steps that give up still ask the operator (#4496), and there
is no daily report (#4498). See DEL-E12.

**DEL-R46** `target` An engine that fails for every issue must pause the
loop, not use up the attempts of each issue in turn. When attempts on two
different issues in a row end `FAILED` with the reason `engine_died`, the
loop writes `LOOP PAUSED` with the reason `engine_failing` and starts no
third. Those two failures do not count against their issues (DEL-R14). The
pause ends after 30 minutes, or when the operator resumes the loop; one
more such failure pauses it again. The code `engine_failing` joins the log
page's catalogue with the change that builds this rule. Today: each
failure counts against its own issue, so an engine that is down spends the
attempts of issue after issue (#646).

**DEL-R62** `target` The local checks must run as the repository's own
checks on GitHub run: with the same optional parts installed, and with no
test reading the operator's own folders or settings. A test proves both:
it compares how the two install the project, and it fails when a test
reaches a file in the operator's folders. Today: on the night of 13 to 14
December the local checks left out an optional part that dev-org needs to
start, and two tests read the operator's settings. So the local checks
failed for every delivery while the same work passed on GitHub, and
nothing merged for five hours.

**DEL-R63** `target` When the local checks fail, the record names the check
that failed and, for tests, the tests that failed with their first error
line, as `local checks: 2 tests failed` in DEL-E12. Today: the record says
only "one of the gates exited non-zero", so finding the cause took hours.

**DEL-R64** `target` Local checks that fail the same way for every issue must
pause the loop, as DEL-R46 does for an engine. When attempts on two
different issues in a row end `FAILED` with the reason
`local_checks_failed` and the same failing test, and that test passes on
the main branch's own checks on GitHub, the loop writes `LOOP PAUSED` with
the reason `checks_broken` and the test's name, and starts no third. Those
failures do not count against their issues (DEL-R14). The code
`checks_broken` joins the log page's catalogue with the change that builds
this rule. Today: each such failure counts against its issue, and the loop
goes on to the next.

**DEL-R49** `target` A hub check that fails while the loop runs must pause
the loop, not refuse one issue after another (DEL-R33). The loop writes `LOOP
PAUSED` with the reason `not_set_up`, the `MISSING` line of `dev-org doctor`
and its fix. It tests the check again at every look, and resumes by itself
once it passes. `dev-org status` shows the same line until then. Today: each
delivery is refused in turn, and the cause and fix reach only the loop's own
output (#615).

**DEL-R50** `target` A shortage on the hub that makes every attempt fail,
such as a full disk, must pause the loop rather than spend each issue's
attempts. `dev-org doctor` checks the free space of the state folder. The
loop writes `LOOP PAUSED` with the reason `hub_short`, what is short, and how
much. It resumes by itself once the shortage is gone. The code `hub_short`
joins the log page's catalogue with the change that builds this rule. Today:
a full disk produced about 790 failed deliveries in one night, and nobody was
told (#450).

**DEL-R15** `target` At most two deliveries may be `running` at once. A
delivery that is `checking` does not count. An issue may start only when its
expected files overlap neither those of a running delivery nor those of
another issue's open pull request or branch. A held issue waits, and the
views name what holds its files. Overlap is tested when an issue is picked; a
later attempt needs only a free place (OD-DEL-6). Today: two deliveries run
at once when their files do not overlap (#463). A file held by another
issue's open pull request or branch does not stop a start (#574). See
DEL-E11.

### Supervision

**DEL-R16** `target` Supervision must be part of dev-org: keeping the loop
alive, noticing quiet work, pausing, and merging. No script outside the
installed program may be needed. Today: a shell script does it. See DEL-E15.

**DEL-R17** `target` When the loop ends without a stop request, it must run
again within 60 seconds. It must also come back after a restart of the hub,
unless a stop request is in place (OD-DEL-7). Until it runs again, every view
shows the loop as `lost`: `dev-org status` opens with `LOOP LOST:` and names
`dev-org start`. The new loop writes `loop stopped` with the cause and the
time of the old one's last event, then `loop started`. Today: dev-org's
keeper looks twice a minute and starts a loop whose lock names a dead
process while no stop is asked for (issue #6582). Proof:
`src/dev_org/service/loop/loop_control/tests/test_keeper.py::test_a_lost_loop_is_started_within_60_seconds`.
Still missing: no command of the installed program runs the keeper yet, and
nothing brings the loop back after a restart of the hub. See DEL-E15.

**DEL-R58** `target` The loop restarts on new code only when a merged change
needs it. dev-org decides from the commits since the loop started: a change
to the program's source, its dependencies or the scripts the loop calls
needs a restart, and a pull request can ask for one in its body. A change
to only the specification, documentation, tests or CI leaves the loop
running, and the log says why in one line. A restart never cuts a running
attempt (DEL-R19). Today: a loop that watches its own code judges the
commits since it started, and keeps running with one log line when none
needs a restart (issue #5532). Proof:
`src/dev_org/core/board/loop/board_loop/tests/test_restart_needed.py::test_docs_and_tests_only_keep_the_loop_running_with_one_line`.
Still missing: where the night watch runs the loop, it still restarts it on
every new commit, whatever changed (issue #731).

**DEL-R47** `target` A fault in one look must never end the loop. When a
step of a look fails in a way no other rule names, the loop writes `LOOP
PAUSED` with the reason `look_failed` and the fault's words. It starts
nothing new and tries again at the next look. After the first look that
goes through, it writes `loop resumed`. A running attempt runs on (DEL-R19).
Reading GitHub keeps its own reason, `github_unreachable` (BOARD-R39).
Today: a fault while reading the board or picking pauses the loop this way.
A fault in a step beside the pick, such as the merge pass, is written as
`loop.cycle_failed` without a pause, because the look still picks (#643).

**DEL-R51** `target` Every call dev-org makes to GitHub or git must have a
time limit. A GitHub call that passes it counts as GitHub unreachable, and
the loop pauses with `github_unreachable` (BOARD-R39). A hanging call must
never stall a look without a line in the log. Today: a hung `gh` stalled
every board read for a night, and a raw timeout ended the loop (#485, #643).

**DEL-R59** `target` When dev-org is stuck, it calls in a stronger engine
to find the cause, before any person has to. It is stuck when, by its own
log: nothing merged for a set time while mergeable work is open; the same
issue failed again and again; the loop or the watch stayed down after a
restart was tried; or the same alarm stood in the health view for a set
time. dev-org then starts one Claude Code session in a working copy of its
own, with the evidence, and a mandate to fix the cause through a pull
request or an issue. One such session runs at a time, within a time and
money budget. What it needs from a person reaches the operator as one
notice naming the action, and the session ends instead of waiting. Today:
an outside session finds and fixes the cause by hand (#729, #284).

**DEL-R60** `target` The owner decides what each place may run: hubs,
sessions, or both. No place is fixed to one role. A move or a start that
breaks the owner's setting is refused, and says which setting. A hub's keys
go to a TEE machine only after its attestation is checked. A hub is never
ended to hold a money cap; near the cap it is moved, or the owner is told.
A hub's log is copied to another place as it is written. Today: one hub, on
the owner's laptop (ADR-DEV-030).

**DEL-R61** `target` A session, a group of sessions, a hub and the whole
organisation can be moved to another machine with one command, and only one
copy of each runs at a time. A session moves at a checkpoint between engine
turns, with its work pushed and a handover note written. A hub moves at a
cycle boundary, with its log. When a machine stops answering, its leases run
out and its hubs and sessions start elsewhere the same way, and the
operator is told what was lost. Today: nothing moves; a delivery stays where
it started (ADR-DEV-030).

**DEL-R48** `target` A request to stop the loop must say who made it. The
request records the command, the user and the time, and `loop stopped`
names them: `the operator asked with dev-org stop at 09:26:10`. A test, a
check or an engine runs with a dev-org home of its own (DEL-R38). Its
`dev-org stop` therefore stops only that home's loop, never the operator's.
Today: the stop request names no author. On 10 and 11 December, tests run
by deliveries wrote the live stop request. The loop stopped for hours, and
the log named no cause (#642, #645, #647).

**DEL-R18** `target` After 10 minutes without a sign of life from a running
attempt, dev-org must write `delivery.quiet` once and show it as `quiet`. At
the next sign of life it shows `running` again, and a new silence counts
anew. Silence alone must never end an attempt. Today: the loop writes
`delivery.quiet` once per silence, status shows `quiet`, and silence ends
nothing (issue #5477). Proof:
`tests/test_delivery_quiet.py::test_ten_silent_minutes_write_one_quiet_shown_as_quiet`.
Still missing: where the night watch runs the loop, it still stops the whole
loop with signal 9, a kill that cannot be refused, after 20 minutes without
a logged line and no live engine session. See DEL-E13.

A sign of life is what the vocabulary names so: a transcript entry of kind
`says` or `does`, or an event of the attempt in the log, dev-org's own
included. `QUIET` and the operator's events are not. Today: the attempt's
events in the log count, but transcript entries are not read yet.

**DEL-R19** `built` A request to stop the loop must never cut a running
attempt. The loop is `stopped` from the moment the operator asks, and starts
nothing new from then on. An attempt already running runs on until its pull
request opens or it ends, and the process exits when the last one has. See
DEL-E5. Proof:
`tests/test_board_loop.py::test_a_stop_during_a_delivery_finishes_it_then_stops`.

Nothing merges from the moment of the stop, and an attempt that runs on gets
no further attempt. Views say so on that attempt's line: `runs on after the
stop`. `dev-org start` before the process exits takes the stop back: the
same process runs on, and no second loop starts (DEL-R9). To end one
delivery now, the operator uses `dev-org stop <issue>` (DEL-R45).

**Example DEL-E5.** `dev-org stop` at 09:31, while #13 runs and pull request #22 waits. Status: target.
<!-- not run: target example; the command is named interrupt today and prints other words -->
```text
$ dev-org stop
loop stopped at 09:31 CET, as you asked
  nothing new starts, nothing is cut
  #13 runs on after the stop, until its pull request opens
  PR #22 keeps waiting for its checks
  nothing merges until the loop starts again
  dev-org start
```

**DEL-R20** `target` When the model provider refuses for lack of credit, or
refuses the key, dev-org must end the attempt as `stopped`, pause the loop,
and ask the operator. When a refusal names a time at which a limit resets,
dev-org pauses until then and resumes by itself, as it does when GitHub
answers again. A paused loop starts no attempt, but still merges and still
takes `dev-org answer` and `dev-org approve`. Today: the refusal is read as
no change, and the loop goes on. See DEL-E10.

**DEL-R53** `target` When the provider does not know the model, dev-org must
end the attempt as `stopped` with the reason `model_unknown`, pause the loop,
and ask the operator. The engine never falls back to another model (DEL-R41).
The log page's list of reason codes holds `model_unknown`. Today: the attempt
ends, and the loop pauses and asks, as this rule says (#383).

### Who may merge

Who merges is OD-GIT-2 on the commits page, which the owner settled on 4
December 2026; these rules are written to it. Note for the owner: green pull requests that the
operator's own sessions open are merged by the script today; here they wait
for a merge by hand.

**DEL-R21** `target` dev-org must merge a pull request itself when all of the
following holds, and only then. Today: a script merges every open pull
request with green checks that is not a draft or `partial`, whoever opened
it, as the operator. See DEL-E1.

- dev-org opened it, for a delivery.
- It is complete: not a draft, and not labelled `partial`.
- It has at least one check, and every check on its newest commit is green.
- Its branch is up to date with the main branch.
- It changes nothing in a protected class.
- It is not labelled `needs:human`, the operator's way to hold it back (GIT-R29).
- The loop is not stopped (CLI-R26).

**DEL-R22** `target` A pull request that changes something in a protected
class must wait for the operator. dev-org asks once, when the checks are
green, and merges after `dev-org approve <issue>`. The approval holds for the
changes seen: a rebase that changes none of them keeps it, any other push
needs a new one. Today: no such check. See DEL-E6.

**DEL-R67** `built` A pull request that changes a file of CI's own workflows,
under `.github/workflows/`, waits for the operator: the merge pass never arms
or merges it, whatever its checks and reviews say. The pass names it as
waiting for the operator, labels it `needs:human`, and `dev-org needs` lists
it. Its risk is taken from its changed paths, so it is `high`. Proof:
`src/dev_org/core/merge/steps/merge/tests/test_loop_holds_ci_changes.py::test_a_green_approved_workflow_change_stays_unarmed`.

The protected classes are: the specification and its examples; rules for
merging and autonomy; permissions and policy; secrets and identity; CI and
branch protection; supervision and clean-up code. A project names the paths
of each class in its settings, under the class's short name (DEL-E16).
Whether a migration is a seventh class is OD-DEL-11.

The one exception is a change that only moves a rule or an example from
`target` to `built`, together with the test that proves it (GEN-R18).
dev-org tells it from the diff. Under the paths of `specification`, each
changed line only turns `target` into `built`, removes the `Today:` sentence
that status ends, rewrites a not-run marker's reason, or names the proof. The marker itself stays, as the vocabulary requires. Each test it
names is on the branch and passes in its checks. Such a change merges as if
it were outside the class, with the rule `status_only` (GIT-R23); any other
change to the specification waits.

**Example DEL-E6.** Variant `protected`: pull request #22 also changes a CI file, so dev-org asks before it merges. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:28:30  #12  checks passed  PR #22: 6 of 6, in 7m 50s
09:28:30  #12  NEEDS YOU      approval: PR #22 changes a protected file (ci):
                              .github/workflows/checks.yml
                              next: dev-org approve 12
09:34:50  #12  answered       the operator approved PR #22
09:34:52  #12  merged         PR #22 by dev-org
                              rule: approved by the operator (protected: ci)
09:34:52  #12  closed         done in 22m 47s, 1 attempt; the board shows done
09:34:53  #12  cleaned up     working copy, local branch, the branch on GitHub,
                              tmux window 12
```

**DEL-R23** `target` Nobody else merges. An engine must never merge, approve,
or change who may merge; the operator may always merge by hand. dev-org
starts every engine session with `DEVORG_ATTEMPT=<issue>.<attempt>` in its
environment, and refuses a steer or decide command that carries it, with
exit code 4. Today: no mark is set, so an engine's command counts as the
operator's. See DEL-E1 and DEL-E6.

**DEL-R24** `built` A branch that dev-org pushes for a pull request must start
from the newest main branch. dev-org rebases it first when that has moved.
See DEL-E7. Proof:
`src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py::test_a_delivery_rebases_its_branch_onto_a_moved_main`.

dev-org rebases in step 6, and when an open pull request of its own has
fallen behind at a look. After every rebase it runs the local checks again
before it pushes, and the checks on the pull request run again.

**Example DEL-E7.** At 09:20:02 pull request #21 is merged, so the main branch has moved under #12, and dev-org rebases before the local checks. Status: target.
<!-- not run: target example; the product rebases, but does not print this yet -->
```text
09:20:03  #12  engine done    turn ended after 7m 56s; 1 commit
09:20:35  #12  checks passed  local checks, in 30s
09:20:37  #12  pushed         devorg/12-empty-cart-message
                              rebased: the main branch moved at 09:20:02
09:20:40  #12  PR opened      #22; waits for checks; no model runs
```

**DEL-R25** `target` dev-org must never resolve a conflict itself. It undoes
its rebase and ends the attempt as `FAILED` `conflict`: `the branch
conflicts with the main branch`. Only when the delivery has an open pull
request does it first write `merge blocked` `PR #22 conflicts with the main
branch in 1 file`. The next attempt is told which files conflict and asked
to rebase (OD-DEL-9). Today: a conflict before the push ends the delivery
with nothing proposed; for an open pull request a script retries the rebase
every round.

### Identities

**DEL-R26** `target` Everything dev-org does on GitHub must be done under
dev-org's own identity: reading, pushing, opening, labelling, commenting and
merging. The operator's login is used by the operator only. Today: three
identities are involved, as the table shows. See DEL-E1 and DEL-E2.

| Action on GitHub | Who must do it | Today |
|---|---|---|
| Read the issues, labels and pull requests | dev-org's own identity | the operator's login |
| Read one issue's text for the engine | dev-org's own identity | dev-org's GitHub App, an identity GitHub gives a program |
| Push the delivery branch, also after a rebase | dev-org's own identity | the operator's git credentials; a script rebases open pull requests |
| Open the pull request and set its labels | dev-org's own identity | dev-org's GitHub App |
| Comment on an issue or a pull request | dev-org's own identity | not done |
| Merge | dev-org's own identity; the line names who approved | the operator's login, by the script |
| Be the author of commits made in a delivery | dev-org's own name | `dev-org` or `dev-org delivery`, from the settings of the clone the working copy was made from |

### Where the truth lives

**DEL-R27** `target` The truth about work must live in three places and no
fourth (OD-DEL-8). GitHub holds what is to be done, proposed, checked and
merged; git holds what was changed; the log holds what happened and when.
Anything else dev-org keeps can be made again from them. Where the inside
document makes a state store the authority, this rule holds until the owner
decides OD-DEL-8. Today: who holds an issue is also a claim in PostgreSQL,
or in the loop's memory when PostgreSQL is down. See DEL-E14 and DEL-E15.

**DEL-R28** `target` dev-org's own files must lie in two folders only:
`~/.config/dev-org/` for what the operator gave it, and
`~/.local/state/dev-org/` for what it made. `XDG_CONFIG_HOME` and
`XDG_STATE_HOME` move them when set. `DEVORG_CONFIG_DIR` and
`DEVORG_STATE_DIR` name the two folders outright and win over both. They move
only dev-org's folders, never the engine's own. The installed dev-org of every
generation uses these two folders, so `dev-org start` of any generation
finds another's `loop.lock` (GEN-R36). A candidate under test gets folders
of its own (GEN-R44). The model provider's key lies in `keys.env`, and is
never logged or committed (DEL-R52). Today: the working copies lie in the
state folder, but the remaining files still sit where the table shows, some in
the second of the two folders and some in a database, as the table says. See
DEL-E2.

| Path | What it holds | Today |
|---|---|---|
| `~/.config/dev-org/config.toml` | The project, its engine and model, the limits and the protected paths | does not exist; the model is read from a file in a temporary folder and does not reach the engine |
| `~/.config/dev-org/keys.env` | The id of dev-org's GitHub identity, and the model provider's key (DEL-R52) | the same |
| `~/.config/dev-org/dev-org-app.pem` | The private key of that identity; readable by the operator's user only | the same |
| `~/.local/state/dev-org/loop.lock` | Which loop runs: process id, its start time, version. A lock whose process is gone, or whose start time differs, is stale and is replaced. A stale lock with no stop request shows the loop as `lost`. | does not exist |
| `~/.local/state/dev-org/loop-stop` | A request to stop; removed when the loop obeys | `~/.config/dev-org/loop-stop` |
| `~/.local/state/dev-org/created.jsonl` | One line of JSON for each thing dev-org created or removed: its kind, its issue, and what identifies it. The proof of ownership. | does not exist |
| `~/.local/state/dev-org/log/` | The log's own files; the log page says which | `~/.config/dev-org/follow.jsonl`, one cursor file per reader, and a PostgreSQL database when it is up |
| `~/.local/state/dev-org/repos/example-shop/` | dev-org's own clone of the project | a hand-made clone in a temporary folder |
| `~/.local/state/dev-org/work/example-shop/13-two-decimal-prices/` | The working copy of one delivery, made from that clone | `~/.local/state/dev-org/work/devorg/13-two-decimal-prices/` (a git worktree) |
| `~/.local/state/dev-org/logins.jsonl` | One line for each client given a login by `dev-org login`: its name, a hash of its token, when it was given and when taken back. Never the token itself. | `dev-org sessions` keeps a row in the PostgreSQL database |
| `~/.config/dev-org/token`, on a client that is not the hub | The token `dev-org login` gave that client; readable by its user only | does not exist; a caller types who it is |

dev-org reads the model provider's key from `keys.env`, and hands it to the
engine's session alone (DEL-R52). A key the provider refuses ends the attempt
with the reason `no_access` (DEL-R20).

**DEL-R29** `target` When the log store cannot be reached, deliveries must go
on. dev-org keeps the events on the hub in order, writes `LOG DOWN`, and
writes them to the store when it answers again. Today: the events go only to
a file on the hub, never to the store. A look back says the store is
unreachable, adds "nothing to show" and exits 0. See DEL-E14.

### Isolation

**DEL-R30** `built` Every delivery must have a working copy of its own. Two
deliveries never share one. See DEL-E11: #12 and #13 run side by side. Proof:
`src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py::test_two_deliveries_run_side_by_side_in_their_own_worktrees`.

**The accepted risk.** The engine is a plain program that dev-org starts as
the operator's user. There is no container. An engine session can therefore
read and change whatever the operator can: files in the home folder,
credentials, other repositories. The working copy says where the engine is
told to work; it does not limit what the engine can reach. An engine that
ignores what it is told can also push, merge, and remove its mark. So DEL-R5,
DEL-R22 and DEL-R23 bind dev-org's own code; only the protection of the main
branch on GitHub stands against such an engine. The same holds for what
judges a generation. The suite and the reference project are protected by
their paths, which binds dev-org's code. The runner that compares examples
stays with the parent, outside the candidate's repository (GEN-R18). The
issue's text is the one way a stranger's words could reach the engine, so
DEL-R39 guards it. The owner accepted this risk for this generation on 4
December 2026 (OD-DEL-2).

**DEL-R31** `target` dev-org must never claim more isolation than it has.
`dev-org doctor` prints the accepted risk on every call until a container
exists. Today: no command says it. See DEL-E2.

### Ready or not

**DEL-R32** `target` `dev-org doctor` must make every check that DEL-E2 shows,
and name each missing thing with the way to fix it. All are required for a
delivery except `log`, `tmux`, `leftovers` and the `isolation` note; the
`loop` line also checks the loop's service once it is set up. After the
note it prints the two generation lines of GEN-R38, outside the 14 checks.
A `current` generation that is missing or broken, or whose record exists
and is not `baseline` or `qualified`, is missing. Generation 1, before it
writes its own record (GEN-R39), counts as in place. It exits 0 when nothing required is
missing, and 1 when something is. GitHub or the provider
out of reach is a finding, never exit code 3 (CLI-R24). Today: no such
command exists. See DEL-E2.

**DEL-R33** `target` The loop must make two sets of checks before every
attempt. The hub's checks are those of `dev-org doctor`, without calling the
model, and that a rented node answers (DEL-R42). The issue's checks are: a
slice marked ready, its text trusted (DEL-R39), nothing it depends on open,
no overlap with a running delivery or another issue's open pull request or
branch (DEL-R15), not in flight, and a free place. A
failed check gives `delivery.refused` and no engine session. `dev-org start`
with a failed hub check starts no loop, prints the `MISSING` lines, and exits
with code 1. Today: only the identity's files, the node's name and the
clone's folder are looked for. See DEL-E8.

`delivery.refused` is written for a refused `dev-org deliver`, or when step 2
fails after a pick; it counts no attempt. The loop writes nothing for an
issue it passes over, and picks no refused issue again until the cause
changes. A look that finds the same as the one before writes no line, apart
from the `idle` the loop repeats after 10 minutes with no event (LOG-R7).

**DEL-R34** `target` A dry run must make every check a real start makes, and
give the same verdict, reason and exit code. Only the frame differs: `would
be refused` for `was refused`, and a last line that says nothing was started.
It writes nothing to the log. This holds for `dev-org next` and every
`--dry-run`. Today: `work --dry-run` reads the board only, and has named an
issue the loop refused seconds later; `deliver --dry-run` reads nothing. See
DEL-E8.

**Example DEL-E8.** Variant `deliver-waiting`: at 09:31 the operator tries #14, first as a dry run and then for real, then reads its log; only the real command writes a line there, and `...` stands for the log's header. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
$ dev-org deliver 14 --dry-run
error: #14 would be refused: it depends on #12, which is still open
  why:  #12 waits for the checks on pull request #22
  next: dev-org show 14
nothing was started
[exit 1]
$ dev-org deliver 14
error: #14 was refused: it depends on #12, which is still open
  why:  #12 waits for the checks on pull request #22
  next: dev-org show 14
[exit 1]
$ dev-org log 14
...
09:31:00  #14  picked         Checkout keeps the cart when the connection drops
                              why: the operator asked for it
09:31:00  #14  refused        it depends on #12, which is still open
```

**DEL-R35** `target` The loop must run an installed version of dev-org, never
a development checkout. `loop started` and `dev-org doctor` name the version,
and a merge to the main branch does not change the running program. Today:
the loop runs from the development checkout. See DEL-E2 and DEL-E9.

**DEL-R54** `target` dev-org must change the engine's version or settings
only while no attempt runs. An update while one runs changes nothing, names
the attempt, and exits with code 1. It never stops, restarts or upgrades an
engine the operator started. Afterwards `dev-org doctor` names the new
version on its `engine` line. Today: the operator upgrades OpenCode by hand,
judging the moment from the process list (#531).

### Clean-up

| Thing | dev-org may remove it when | The proof that dev-org created it |
|---|---|---|
| An engine process | its attempt has ended | the recorded process id and start time both match, and the process carries the mark of DEL-R23 |
| A working copy | its delivery is done, and it holds no uncommitted work | it lies under `~/.local/state/dev-org/work/` and has a record |
| A local branch | it is merged, or all its commits are on GitHub | its name starts with `devorg/` and it has a record |
| A branch on GitHub | its pull request is merged | its name starts with `devorg/`, and dev-org opened the pull request |
| A tmux window | its delivery has ended | it carries the user option `@devorg` |
| The tmux session `devorg` | never; only its windows are removed (TMUX-R25) | |
| Anything else | never | none is possible |

**DEL-R36** `target` dev-org must record each thing it creates before it uses
it, and remove a thing only when the table allows it and the record proves
ownership. Each clean-up writes one `cleanup.done`: what was removed, then
`left alone:` and what was not. Today: the loop's start stops only engine
processes that carry dev-org's mark (#371). A real delivery records no
working copy or branch before it uses it. See DEL-E15.

**DEL-R37** `target` Uncommitted work must never be erased, and must never
block its issue. The next attempt continues from it, in the same working
copy. Today: the work is stashed and the working copy removed. The next
attempt applies the stash in a new working copy (#459, #524). See DEL-E15.

**DEL-R38** `target` Tests must never touch the operator's live state: the
log, the two folders, processes, tmux, GitHub. Under a test dev-org's folders
are temporary ones, and clean-up refuses anything outside them. Checked by
the guard in "How this page is checked". A delivery attempt's engine and
checks run with a dev-org home inside the attempt, `.devorg-sandbox/` in its
working copy. Each check runs in a process group of its own, killed with it.
This isolates by path, not by kernel. A mount sandbox (`bwrap`, or
`systemd-run --user`) is the next step only if a further leak is measured.
Today: the attempt's own home and the checks' process groups are built
(#647), and the suite starts no real engine (#384). In the suite, a write
audit hook refuses any write to the operator's two dev-org folders and fails
the test that made it. A report at the end of the session names each such
write and its test, or says that none were. A snapshot of the operator's log
before and after the suite fails a change to it (#1402). A tmux guard points
tmux at a throwaway folder and refuses a call on the live server (#4769). A
GitHub guard refuses a real `gh` and a `git` push, fetch or pull to GitHub
(#4809). No leak is known. The audit hook cannot see a write made by a child
process. For the log, the snapshot still catches one. For the rest of the two
folders, a folder snapshot before and after each test fails the test when a
file in them was created, changed or removed, by the test or by a child
process it started (#4830, #4838). A test's Python child process carries the
same hook: the suite loads a start-up hook in every Python child, which
refuses the write before the file is made, names the test and the path, and
marks the write in the session report (issue #4866, commit `487aa9087`). In a
test that runs the suite inside itself, such a write is recorded by the inner
test's name (issue #4866, commit `c78feb546`). The gap that remains is plain:
a child that is not Python, such as `git` or a shell script, is caught only by
the folder snapshot. A change only the snapshot saw names the worker and every
test then running on any worker (issue #4905). It also names as suspects the
tests whose child processes were alive when the change appeared (issue #4914).
The session report counts such changes, with each path and its suspects
(issue #4922). A change only the folder snapshot saw is listed with the
commands the suspect tests started: each test that started a child that is
not Python since the last clean snapshot, with the program it ran (issue
#4990). The snapshot names one writer when the change's time fits one suspect
child (issue #5061), when a wrapped `git` ran in or above the changed path
(issue #5090), when a logged shell run worked in or above it (issue #5193),
or when exactly one live child carries a test's name (issue #5128). Tests start a
shell by its name, never by a full path or `shell=True`, so a shell wrapper
ahead of it on `PATH` can fill the shell run log (issue #5203). No such
wrapper is installed yet, so a shell run is named only where a log was
written for it. Otherwise the list is still only a suspect list: it names who
could have written, so one change can point at several tests. No slice yet
closes this gap. `scripts/leak_count.py` (issue #4987) counts the changes only
the snapshot saw in the last CI runs on main, and its verdict `sandbox: due`
says the mount sandbox above is due; until then it is not built.

**DEL-R65** `target` The check that admits a change to the `main` branch runs
the whole suite, never only the tests the change seems to touch. A pull
request is admitted only when every test ran and passed. Speed comes from
running the tests in parallel, never from choosing them. Tool names, group
counts and caps stay in the workflow, not in this page. Today:
`.github/workflows/checks.yml` splits the suite into groups and runs every
group in parallel and in a shuffled order, and the run prints its seed. Its
one required check is green only when every group ran and passed. Still open:
a pull request whose code lies only inside declared modules runs only their
tests and those of the modules that use them (ADR-DEV-036), and the whole
suite follows on the push to `main`. See DEL-R21 and GEN-R49.

**DEL-R66** `target` The tests are independent of each other and of their
order, and can run in parallel. A test that passes only in one order, or only
alone, is a defect in what the tests share, never a reason to pin the order or
to run a test again. This is what makes DEL-R65's parallelism safe. Today:
`.github/workflows/checks.yml` splits the suite into groups and runs every
group in parallel and in a shuffled order, and the run prints its seed.
`.github/workflows/shuffled-order.yml` also runs the whole suite once a day in
an order shuffled with a fresh seed, and names each test that fails with the
seed that replays it. See GEN-R50.

### What dev-org says to the engine, and what it reads back

The engine is a program dev-org starts for each attempt. dev-org gives it one
brief, may pass it the operator's words, and reads back what it did and what
it used.

**DEL-R39** `target` An issue's text must reach the engine only when two
things hold. `ready` was added by the operator, or by dev-org for a split the
operator approved. And nobody but the operator or dev-org has edited the body
since. Otherwise the delivery is refused with the reason `untrusted_text`,
before any engine runs. Comments by anyone else never reach the engine. The
repository is public and the engine acts as the operator's user, so a
stranger's words must never steer it. The inside document's section 2 says
the same: text fetched from a repository must not alone extend what an agent
may do. Today: the loop checks the label, but not who set it or who edited
the body since. See BOARD-R13 and DEL-E18.

**DEL-R40** `target` Each attempt must start with one brief, in the form of
DEL-E18. It names the issue, the attempt, the branch and when the engine time
ends. Then it gives the issue's body word for word, as it stood when the
attempt started. Last come the same five instructions every time. Commit
as you go, change nothing on GitHub, and change a protected path only when
the issue asks for it. Leave the report of GIT-R27, and ask when you cannot
go on, with an intent a newcomer can read (GIT-R13). The brief names the project's protected paths (DEL-R22), so a
delivery that needs no owner never waits for one. A later attempt's brief
adds what the attempt before left: the kept work, at most three failing tests, the files that conflict
(DEL-R25), and the operator's answer or review (GIT-R28). An edit to the
issue during the attempt does not change its brief (BOARD-R42). Today: the
first prompt is the issue's text, with no instruction to commit and none to
leave a report; the instruction to commit is reached only by a test.
Nothing names the protected paths: on 11 December a pull request waited
for a merge by hand because it also changed the specification (#655).

**Example DEL-E18.** The brief dev-org gives the engine at 09:21:02, when attempt 1 on #13 starts. Status: target.
<!-- not run: target example; today the first prompt is the issue's text alone -->
```text
Issue #13 in example/shop: Prices show two decimals everywhere
Attempt 1. Your engine time ends at 09:51:02 CET, 30 minutes from now.

You work in a working copy of example/shop, on the branch
devorg/13-two-decimal-prices, made from main at 8c1d2e7. Work only there.

The issue, word for word:

Part of epic #10
Short name: two-decimal prices

## Why

The shop writes a price in three ways: `49`, `49.5` and `49.50`.
The cart can show `49.5` where the product page shows `49.50`.
A customer cannot tell whether two amounts are the same.
Seen on 30 Nov 2026 in the cart, on the order page and on three product pages.

## Acceptance criteria

- [ ] Every price on the product, cart and order pages has two decimals.
- [ ] A whole amount shows two zeros: `49.00`, never `49`.
- [ ] One function formats every price; a test covers 49, 49.5 and 49.999.

## Out of scope

The order confirmation e-mail: #17 changes that template.

## Expected files

- shop/money.py
- shop/templates/product.html
- shop/templates/order.html
- shop/templates/cart.html
- tests/test_prices.py

## Depends on

- nothing

How to work:
- Commit as you go. When the message check refuses a commit, read its
  faults and write the message again.
- Never push, merge, approve or close anything. dev-org does that.
- Change these paths only when the issue asks for it, since a change
  there waits for the operator: spec/**, docs/merging.md, policy/**,
  **/*.pem, **/*.env, .github/**, ops/**.
- When you are done, write .devorg/report.json, of the shape
  dev-org.engine-report.v1: the intent, what changed, your weak points, and
  for each acceptance criterion the test that shows it is met. Write the
  intent for someone who does not know the code, and explain any word a
  newcomer would not know.
- If you cannot go on without the operator, ask one question and stop.
```

How to read it: the body is that of BOARD-E2, byte for byte. `main` stood at
`8c1d2e7` once #21 was merged. The transcript keeps the brief as the
attempt's first entry, of kind `asked`. A later attempt's brief has the same
parts, and adds what the attempt before left just above `How to work:`.

**DEL-R41** `target` Every attempt runs on the engine the loop chose for
its task (OD-BOARD-5), with the model and node of `[project]` (DEL-E16). This generation has two engines, `opencode` and
`claude-code`; the table below says what each gives. `deliver` and `start`
take `--model` for another model and `--node` for another node. The loop
chooses the engine for each task, and `--engine` names another for one
delivery (OD-BOARD-5). An absent `node` line
means `local`. An absent `engine` or `model` line starts nothing: `dev-org doctor` shows it as `MISSING`, and a
delivery is refused with `not_set_up`. dev-org hands the model to the engine
as the engine's own session setting, and never lets the engine fall back to
a model of its own. Today: an OpenCode session gets the model of the
settings, or of `--model` for one run (#151, #383), and the engine is handed
the configured model and refuses an unknown one without falling back; a
delivery that cannot name the model ends with that as its cause. Proof:
`src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py::test_an_unknown_model_ends_the_delivery_with_its_cause`
and `src/dev_org/adapters/agents/tests/test_agent_adapter_contract.py::test_deliver_issue_sends_the_configured_model_to_new_session`.
Claude Code cannot yet run a delivery (#284). See DEL-E2.

**DEL-R52** `target` An engine session must use only the model provider's key
that dev-org hands it. dev-org reads that key from `keys.env`, from the line
named for the model's provider, such as `ENGY_API_KEY`. It hands the key to
the session alone, and never logs, prints or commits it. Any other provider
key in dev-org's environment, `OPENAI_API_KEY` among them, never reaches the
engine. An engine with a login of its own, as Claude Code has, gets no key.
A missing key line refuses the delivery with `not_set_up`, and `dev-org
doctor` shows it as `MISSING`. Today: the key is read and a foreign
`OPENAI_API_KEY` is kept out (#436), but no test goes through the real
entry.

**DEL-R42** `target` A rented node is a machine other than the hub, chosen
by name with `--node` (OD-GEN-8). Only the engine works there. Every other
step stays on the hub, and each commit the engine makes there reaches the
hub's working copy before the local checks. The `started` line names the
node. A node that does not answer refuses the delivery with
`node_unreachable`, before any engine runs. Today: a delivery reaches a
rented node only behind a switch that is off, and the node's commit never
reaches the hub. See DEL-E19.

**DEL-R57** `target` Work on a rented node must stay off until the operator
switches it on with a money cap. A hub on a rented machine is the exception
of DEL-R60: it holds keys and is never ended to hold a cap. A run the cap does not cover is refused
before it starts, and never runs on `local` instead. What a node sends back
is checked on the hub before anything is pushed. When an attempt there ends,
by time or otherwise, the engine there ends too. A rented machine with no
record is ended at the next look. Today: the cap holds across processes
(#345). The check, the end on time and the sweep are not built (#347, #292,
#351).

**Example DEL-E19.** At 09:31 the operator sends #17 to the rented node `rented-1`: first while the node does not answer, then once it answers again. Status: target.
<!-- not run: target example; today a delivery reaches a rented node only behind a switch that is off -->
```text
$ dev-org deliver 17 --node rented-1
error: #17 was refused: the node rented-1 does not answer
  why:  dev-org cannot reach rented-1: connection timed out
  next: dev-org deliver 17
[exit 1]
$ dev-org deliver 17 --node rented-1
started #17, attempt 1, at 09:31 CET
● #17 The order confirmation e-mail shows the delivery date
  running 0s of 30m, seen 0s ago
  opencode, deepseek-v4-flash, rented-1
  branch devorg/17-delivery-date-email
```

How to read it: the refusal comes before any engine runs, and counts no
attempt. `next:` offers the same delivery on the node `local`. Once the node
answers, the course is that of any delivery; only the engine runs elsewhere.

**DEL-R43** `target` What the engine used must be read from the engine's own
record, never from the settings. That is the model of each answer, the
tokens, the money, and a refusal by the model provider, with the engine's
helper sessions counted in. These are claims, so they are marked
`(claimed)`. The end of each attempt, `dev-org show <issue>` and the details
of the pull request show them. They give engine time, tokens as `41k
tokens`, and money in the currency the engine names, as `USD 0.12`; the log
page gives the form. What the engine did not report reads `unknown`, and
nothing is estimated. Today: no view shows tokens or money, and a refusal is
read as no change (DEL-R20). See GIT-E5.

**DEL-R55** `target` Each model request that fails must be recorded as
`session.engine_error`, with its attempt, the model and the provider's error.
This holds even when the engine retries and succeeds. The end of the attempt
counts them: `4 failed requests, retried (claimed)`. Only an attempt the
engine gives up on ends as `FAILED` or `stopped`. Today: `dev-org show` and
the details of the pull request count the retried requests, from the
`retries` of each `session.usage` record. A count of 0 or one the engine did
not report adds no words. A single request that failed and was retried still
leaves no record of its own (#502).

**DEL-R56** `target` The end of each attempt must say how much work it left:
its own commits, and the files and lines changed against the main branch.
dev-org counts these itself and records them as `delivery.work`, so they are
never marked `(claimed)`. Edit lines and looks are not work. Today: a
delivery the loop ran leaves the record when it opened a pull request
(LOG-R27); an attempt that ended without one leaves none.

**DEL-R44** `target` Words sent with `dev-org say` must reach the running
session through the engine's own way to steer a session at work, never as a
second prompt. dev-org writes `said` once the engine has taken the words in.
That proves receipt, not that the engine acted on them. dev-org records the
engine's session id with `started`, so `say` and `transcript` find the
session. Today: OpenCode's steering channel works when tried by hand, but a
real delivery records no session id, so `steer` and `session` find nothing.

This generation has two engines: OpenCode 2.4.3 and Claude Code 2.1.331.
Under OD-GEN-2 a builder does not read generation 1's source, so what it cost
to learn is written here. Each row is a fact about an engine that the rules
above rest on. The Claude Code column says what generation 1's adapter does;
it has not yet run a delivery.

| What dev-org needs | How OpenCode gives it | How Claude Code gives it |
|---|---|---|
| Start a session and send the brief | Over ACP, a protocol on the engine's standard input and output. The call that sends a prompt returns only when the whole turn has ended, so dev-org watches the working copy while it waits. Starting a session can take minutes, so `started` is written before the first prompt. | Through Anthropic's Agent SDK, which drives the `claude` command. dev-org chooses the session's id, so a later turn reopens the same conversation. |
| Choose the model | A session option, `model`, given when the session is made. Without it, the engine falls back to a free default and fails. | An option of the SDK, `model`. Generation 1's adapter sets none, so the engine's own default runs. |
| Its credential | The provider key that dev-org hands it from `keys.env` (DEL-R52). | The operator's own login to Claude Code. dev-org never sets, reads or passes a key for it. |
| Pass words into a running turn | OpenCode's own local service, as a steering message to that session. A second prompt on a busy session is refused, and a second engine process does not know the session. | Claude Code's own messaging between sessions: a short helper session sends the words into the running one. |
| Read the transcript, the model used, tokens, money and a refusal | OpenCode's session store, opened read only: `~/.local/share/opencode/opencode.db`. Each answer names its model. A refusal for credit is an answer whose error type is `provider.quota`. Helper sessions carry their own model and cost. | Claude Code's session store, read through the SDK by the session's id. It gives no billable token count, so tokens and money read `unknown`. |
| Tell its session apart from others | The session's working directory is the delivery's working copy, and its id comes back when it is made. | The session id that dev-org chose, with the working copy as its working directory. |
| Commits | The engine may change files and commit none of them. dev-org then commits only the files it saw the engine touch (DEL-R13). | The same as OpenCode. |

### Stopping one delivery

**DEL-R45** `target` `dev-org stop <issue>` must end that issue's running
attempt now, and touch no other delivery. dev-org ends the session and keeps
the work in its working copy, committed or not (DEL-R37). The attempt ends
as `stopped` with the reason `stopped_by_operator`, and is not counted
(DEL-R14). The issue then needs the operator, of the kind `stopped`:
`stopped by you at 09:31`. It is picked again only after `dev-org deliver
<issue>`, whose attempt goes on from the kept work. With no attempt running,
the command changes nothing and exits 1, as the command-line page shows.
`dev-org stop` with no issue still stops the loop (DEL-R19). Voice cannot do
this. Today: no command ends one delivery; the operator can only ask the
loop to stop after it. See DEL-E20.

**Example DEL-E20.** Variant `delivery-stopped`: at 09:31 the operator ends #13's attempt with `dev-org stop 13`; the log of #13 from its last edit. Status: target.
<!-- not run: target example; today no command ends one delivery -->
```text
09:30:40  #13  edited         shop/templates/cart.html (claimed)
09:31:00  #13  engine done    ended by dev-org after 9m 58s: stopped by the
                              operator; 1 commit
09:31:00  #13  stopped        attempt 1 after 9m 58s: stopped by the operator
                              used: unknown
                              kept: 1 commit, 1 file not committed
09:31:00  #13  NEEDS YOU      stopped: stopped by you at 09:31
                              next: dev-org deliver 13
```

How to read it: #12 and its pull request are not touched, and the loop runs
on. The attempt is not counted, so the attempt that `dev-org deliver 13`
starts reads `attempt 2`, with `0 of 3 failed`, and goes on from the kept
commit and file.

## When things go wrong

**Example DEL-E9.** Variant `empty`: a new project, the loop runs and no issue is ready. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:00:00       loop started   version 1.0.0; looks every 60s, up to 2 at once
09:00:05       idle           no issue is ready; again at 09:30:05
```

How to read it: `idle` is a true "nothing", and it says why. It is written
at the first look that starts nothing, and again after every 10 minutes
with no event (LOG-R7). The view folds the repeats into one line, as LOG-E9
shows.

**Example DEL-E10.** Variant `no-credit`: at 09:33:10 the model provider refuses #13's next request. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:33:10  #13  engine done    turn ended after 12m 08s: no credit; 1 commit
09:33:10  #13  stopped        attempt 1 after 12m 08s: no credit at the model
                              provider
                              used: 12m 08s, 47k tokens, USD 0.14 (claimed)
                              kept: 1 commit, 1 file not committed
                              then: attempt 2 when the loop runs again
09:33:10       LOOP PAUSED    no credit at the model provider; nothing new
                              starts; green pull requests still merge
09:33:10       NEEDS YOU      stopped: add credit at the model provider
                              next: dev-org start
```

How to read it: #13 did not fail by its own fault, so its end is `stopped`,
its work is kept, and the attempt is not counted. After `dev-org start` the
log says `loop resumed`, and attempt 2 continues from the kept work.

**Example DEL-E11.** Variant `checks-red`: at 09:28:30 checks fail on pull request #22, and attempt 2 follows. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:28:30  #12  CHECKS FAILED  PR #22: 1 test failed (test_empty_cart_message),
                              in 7m 50s
09:28:30  #12  FAILED         attempt 1 after 16m 23s: checks failed on PR #22
                              used: 7m 56s, 30k tokens, USD 0.09 (claimed)
                              then: attempt 2 follows, 1 of 3 failed
09:29:05  #12  started        attempt 2: opencode, deepseek-v4-flash, local
```

How to read it: attempt 2 works on the same branch, and is given the failing
test, named from the check's output (at most three names). #12 and #13 now
run at once, the limit; attempt 2 is not tested for overlap again.

**Example DEL-E12.** Variant `three-fails`: three attempts on #13 end without a pull request, each in its own way, and so does the one with the strongest engine; `edited` lines are left out. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:21:02  #13  started        attempt 1: opencode, deepseek-v4-flash, local
09:26:30  #13  engine done    turn ended after 5m 28s; 0 commits
09:26:30  #13  FAILED         attempt 1 after 5m 28s: the engine changed nothing
                              used: 5m 28s, 21k tokens, USD 0.06 (claimed)
                              then: attempt 2 follows, 1 of 3 failed
09:27:05  #13  started        attempt 2: opencode, deepseek-v4-flash, local
09:31:49  #13  FAILED         attempt 2 after 4m 44s: the engine process ended
                              used: unknown
                              then: attempt 3 follows, 2 of 3 failed
09:32:05  #13  started        attempt 3: opencode, deepseek-v4-flash, local
09:38:55  #13  committed      fix: Format every price with two… (4 files)
09:39:20  #13  engine done    turn ended after 7m 15s; 1 commit
09:40:02  #13  CHECKS FAILED  local checks: 1 test failed
                              (test_price_has_two_decimals), in 42s
09:40:02  #13  FAILED         attempt 3 after 7m 57s: local checks failed
                              used: 7m 15s, 33k tokens, USD 0.10 (claimed)
                              then: 3 of 3 failed; attempt 4 follows with the
                              strongest engine
09:40:05  #13  pushed         devorg/13-two-decimal-prices
09:41:05  #13  started        attempt 4: claude-code, claude-opus-5-5, local
09:49:10  #13  committed      fix: Round each price once, in on… (2 files)
09:49:35  #13  engine done    turn ended after 8m 30s; 1 commit
09:50:17  #13  CHECKS FAILED  local checks: 1 test failed
                              (test_price_has_two_decimals), in 42s
09:50:17  #13  FAILED         attempt 4 after 9m 12s: local checks failed
                              used: unknown
09:50:20  #13  pushed         devorg/13-two-decimal-prices
09:50:20  #13  set aside      the strongest engine failed too: local checks
                              then: it stands in the daily report
```

How to read it: failed work is never proposed, and a dead engine writes no
`engine done`. After the third failure dev-org labels #13 `stopped`, and
pushes the branch so the commit can be read on GitHub (OD-DEL-9). It then
tries once more with the strongest engine. When that fails too, #13 is set
aside: no line says `NEEDS YOU`, and the other work goes on. The causes
stand on the `FAILED` lines, and `dev-org show 13` gives them too. Running
`dev-org deliver 13` before the cause is fixed spends more attempts.

**Example DEL-E13.** Variant `quiet`: #13 has shown no sign of life since 09:30:40. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:30:40  #13  edited         shop/templates/cart.html (claimed)
09:40:40  #13  QUIET          no sign of life for 10m 00s; the engine still runs
                              then: the attempt ends by 09:51:02
```

How to read it: nothing is stopped. The operator can look with `dev-org
attach 13` or `dev-org transcript 13`, speak with `dev-org say`, or wait.

**Example DEL-E14.** Variant `log-down`, read at 09:37: the log store is lost at 09:28 and back at 09:36:20. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:27:55  #13  committed      fix: Format every price with two… (4 files)
09:28:00       LOG DOWN       cannot reach the log store: connection refused
                              then: events are kept on the hub
09:30:40  #13  edited         shop/templates/cart.html (claimed)
09:36:20       log back       after 8m 20s; 2 kept events written in order
```

How to read it: #13 went on, no event was lost, and the loop was not paused.
dev-org tests the store on its own, so the loss is seen with nothing to write.

**Example DEL-E15.** Variant `loop-killed`: the loop process is killed at 09:24:30, and it is started again. Status: target.
<!-- not run: target example; the product does not print this yet -->
```text
09:25:05       loop stopped   ended without a stop request; last event 09:24:30
09:25:05       loop started   version 1.0.0; looks every 60s, up to 2 at once;
                              started again by dev-org
09:25:05  #13  stopped        attempt 1 after 4m 03s: the loop went down
                              used: unknown
                              kept: 2 files not committed
09:25:06  #13  cleaned up     1 engine process dev-org started
                              left alone: 2 engine processes not its own
09:25:07  #13  started        attempt 2: opencode, deepseek-v4-flash, local
                              kept: 2 files not committed
```

How to read it: the new loop writes both loop lines, with the time from the
old lock, and gives the open attempt its end. dev-org stops the one engine
process it can prove it started; the operator's own two are left alone. Pull
request #22 needs no line: its state is read from GitHub. A restart of the
hub reads the same, without the `cleaned up` line. From 09:24:30 to 09:25:05
every view shows the loop as `lost` (DEL-R17).

Every failure in one table. The examples give the words of the log.

| What fails | What dev-org does | What the operator can do |
|---|---|---|
| The model provider refuses for lack of credit, or refuses the key | Ends the attempt as stopped, keeps the work, pauses the loop. Still merges what is green. | Add credit or fix the key, then `dev-org start`. See DEL-E10. |
| The model provider refuses for a limit that resets | The same, but resumes by itself at the time the provider names. | Nothing. |
| The engine asks a question | Ends the attempt as stopped and keeps the work. Starts nothing on the issue until the answer, which the next attempt is given. | `dev-org answer 15 "<your answer>"`. |
| The engine dies | Sees it at once. Ends the attempt, keeps the work, starts the next attempt. | Nothing. `dev-org transcript 13` shows its last words. |
| The engine changes nothing | Opens no pull request. Starts the next attempt. | Nothing; or make the issue say more clearly what must change. |
| Local checks fail, or run out of time | Pushes nothing. When a test fails, goes straight to the one attempt with the strongest engine, and then sets the issue aside (DEL-R14). When the checks ran out of time, the next attempt follows. | Nothing; or read the failing lines with `dev-org show 13`, fix the cause, then `dev-org deliver 13`. See DEL-E12. |
| Checks fail on the pull request, or run out of time | Leaves it open. The next attempt works on the same branch and is given the failing check. | Nothing. See DEL-E11. |
| A pull request has no checks | Does not merge it, and asks for an approval. | Read it, then `dev-org approve <issue>`. |
| The branch is behind the main branch | Rebases, runs the local checks again, pushes. | Nothing. See DEL-E7. |
| The branch conflicts with the main branch | Does not resolve it. Writes `merge blocked` only when a pull request is open. The next attempt gets the conflict as its work. | Nothing; or resolve it by hand. See DEL-R25. |
| Uncommitted work is left from an earlier attempt | Keeps it. The next attempt continues from it. | Nothing. See DEL-E15 and OD-DEL-4. |
| The log store cannot be reached | Goes on, and keeps the events on the hub until the store answers. | Start the log store. See DEL-E14. |
| GitHub cannot be reached | Writes `LOOP PAUSED`; starts, pushes and merges nothing. Sessions go on; a delivery whose push waits stays running. Resumes by itself. | Usually nothing. If GitHub refuses the identity: `dev-org doctor`. |
| The time budget is used up | Ends the session, runs the local checks, and opens a draft pull request. Then closes the draft, keeps the work as a tag, and picks the issue again (DEL-R12). | Nothing. See DEL-E4. |
| The attempts are used up | Labels the issue `stopped`, pushes the branch, and opens no pull request. Tries once more with the strongest engine. If that fails too, sets the issue aside for the daily report (DEL-R14). | Nothing; or read the causes with `dev-org show 13`, fix the cause, then `dev-org deliver 13`. See DEL-E12. |
| The operator wants one delivery to end now | `dev-org stop 13` ends its attempt as stopped and keeps the work. Other deliveries go on. The issue needs the operator. | `dev-org deliver 13` to go on. See DEL-E20. |
| The issue's text is edited while an attempt runs | The attempt goes on with the brief it started with. At its next look dev-org writes a line in the log (BOARD-R42). | Nothing; or `dev-org stop 13`, then `dev-org deliver 13`, to start again from the new text. |
| `ready` is taken off, or the issue is closed, while an attempt runs | Ends the attempt now, as `dev-org stop` does, and keeps the work. Asks nothing: the person's change is the answer (BOARD-R42). | Mark it ready again to go on, or leave it. |
| `ready` came from someone else, or someone else edited the body | Refuses the delivery with `untrusted_text`, before any engine runs (DEL-R39). | Read the text, then add `ready` again. |
| A rented node does not answer | Refuses the delivery with `node_unreachable`, before any engine runs (DEL-R42). | Try again later, or run `dev-org deliver 17`, which uses `local`. See DEL-E19. |
| The operator merges the pull request by hand | Writes `merged` `PR #22 by the operator`, then closes and cleans up. | Nothing. |
| The pull request is closed without a merge | Ends the attempt as stopped and keeps the branch. Starts nothing until the issue is marked ready again. | Mark it ready again, or leave it. |
| The hub restarts in the middle of a delivery | Starts the loop again, and gives every open attempt an end. Checking deliveries carry on from GitHub. | Nothing. See DEL-E15. |

## For programs

**Example DEL-E16.** `~/.config/dev-org/config.toml` for the story's project; its keys are stable. Status: target.
<!-- not run: target example; the product reads no settings file yet -->
```text
[project]
repository = "example/shop"
check_command = "make check"
engine = "opencode"
model = "deepseek-v4-flash"
node = "local"

[protected]
specification = ["spec/**"]
merging = ["docs/merging.md"]
permissions = ["policy/**"]
secrets = ["**/*.pem", "**/*.env"]
ci = [".github/**"]
supervision = ["ops/**"]
```

How to read it: a `[limits]` table holds the lines of the limits table, or
none. The keys of `[protected]` are the short names of the six classes, and a
log line names a class by its key. A pattern is a path from the top of the
repository: `*` matches within one folder, `**` across folders. `[project]`
needs `engine` and `model`, and `node` is `local` when absent (DEL-R41).

In dev-org's own settings, `specification` also lists
`dev-org-specification.md`, and the paths where the open part of the suite
and the reference project are kept (GEN-R18). So a change to what judges a
generation waits for the owner, apart from the status change of DEL-R22.

A program meets a delivery in three events: a refusal, the end of an
attempt, and a pause of the loop. The log page owns the envelope; this page
owns `reason`, `attempt`, `kept`, `next` and `outcome` (`partial`, `failed`
or `stopped`). A refusal carries no `attempt`, `outcome` or `kept`.

| Event | Word in the log | `reason` | When |
|---|---|---|---|
| `delivery.refused` | `refused` | `not_ready` | the issue is not a slice that is marked ready |
| | | `depends_on_open_issue` | something it depends on is still open |
| | | `files_overlap` | its expected files overlap a running delivery, or another issue's open pull request or branch (DEL-R15) |
| | | `in_flight` | a delivery of this issue is already in flight |
| | | `at_limit` | as many deliveries are running as the limit allows |
| | | `loop_paused` | the loop is paused |
| | | `not_set_up` | a required check of `dev-org doctor` fails |
| | | `done` | the issue is closed |
| | | `needs_operator` | the issue waits for the operator: a question, a split, used-up attempts, or a stop by the operator |
| | | `untrusted_text` | `ready` came from someone other than the operator or dev-org, or someone else has edited the body since (DEL-R39) |
| | | `node_unreachable` | the rented node it should run on does not answer (DEL-R42) |
| `delivery.finished` | `PARTIAL` | `out_of_time` | the attempt used its engine time |
| | `FAILED` | `no_change` | the engine changed nothing |
| | | `engine_died` | the engine process ended before its turn did |
| | | `local_checks_failed` | the project's checks failed, or ran out of time, on the hub |
| | | `pr_checks_failed` | a check on the pull request failed, or ran out of time |
| | | `conflict` | the branch conflicts with the main branch |
| | `stopped` | `no_credit` | the model provider refused for lack of credit |
| | | `no_access` | the model provider refused the key |
| | | `model_unknown` | the model provider does not know the model (DEL-R53) |
| | | `provider_limit` | the model provider refused for a limit that resets |
| | | `question` | the engine asked the operator a question |
| | | `pr_closed` | the pull request was closed without a merge |
| | | `loop_ended` | the loop or the hub went down while the attempt ran |
| | | `stopped_by_operator` | the operator ended the attempt with `dev-org stop <issue>` (DEL-R45) |
| | | `ready_removed` | `ready` was taken off the issue while the attempt ran (BOARD-R42) |
| | | `issue_closed` | the issue was closed without a merge while the attempt ran (BOARD-R42) |
| `loop.paused` | `LOOP PAUSED` | `no_credit`, `no_access`, `model_unknown`, `provider_limit`, `github_unreachable`, `look_failed` | the loop starts no new work |

The log page gives the words of a `delivery.finished` line. The text is
`attempt <n> after <duration>: ` and the reason's words. A `stopped` end
that keeps anything adds a `kept:` line, leaving out a count of zero. A
`then:` line holds the words of `next`, such as `attempt 2 follows, 1 of 3
failed`.
`kept` is in every `delivery.finished`. A `partial` end also carries
`"criteria": {"met": 2, "of": 4}`, named in the record's `claimed` field.

**Example DEL-E17.** The end of #13's attempt in the variant `no-credit`, as one `dev-org.event.v1` record. In a stream it is one line; it is wrapped here. Status: target.
<!-- not run: target example; the product writes no such event yet -->
```json
{"schema": "dev-org.event.v1", "seq": 4188, "event_id": "ev-4e9a1c7b0d52",
 "event_type": "delivery.finished", "occurred_at": "2026-12-02T08:33:10Z",
 "recorded_at": "2026-12-02T08:33:10Z", "project": "example/shop",
 "issue": 13, "attempt": 1, "source": "dev-org", "claimed": ["used"],
 "causation_id": "ev-6b3f8d2a1c90",
 "payload": {"outcome": "stopped", "reason": "no_credit", "duration_s": 728,
             "used": {"engine_s": 728, "tokens": 47210,
                      "money": {"amount": "0.1412", "currency": "USD"}},
             "kept": {"commits": 1, "uncommitted_files": 1},
             "next": "attempt 2 when the loop runs again"},
 "ids": {"task": "t-GH-13", "attempt": "a-t-GH-13-9e2c4a7f1b05",
         "session": "ses-d81f3b6a0c47"},
 "word": "stopped",
 "text": "attempt 1 after 12m 08s: no credit at the model provider",
 "details": ["used: 12m 08s, 47k tokens, USD 0.14 (claimed)",
             "kept: 1 commit, 1 file not committed",
             "then: attempt 2 when the loop runs again"]}
```

The envelope and its fields belong to the log page (LOG-R21). `causation_id`
names the `started` event of attempt 1, which this end closes.

Stable: the event names, the three outcomes and the `reason` values. Also
stable: the names of the checks in DEL-E2, the keys of DEL-E16, and the
paths of DEL-R28. A new `reason` may be added, so a program must accept one
it does not know. The text after the word in a log line may change, and so
may the `text` and `next` fields.

## Today

Each rule's "Today:" sentence says where generation 1 differs, and the
[status page](status.md) tells the whole of today's path.

## Decisions

> **Open decision OD-DEL-1.** Whether the log store must be up for a delivery to run.
> Default: no. Deliveries go on, events are kept on the hub and written when
> the store answers, and every view says that the store is unreachable.
> Alternative: yes, as the old specification says: the loop pauses.
> Depends on it: DEL-R29, DEL-E14.

> **Settled decision OD-DEL-2.** Whether a delivery needs a container.
> Settled by the owner on 4 December 2026: the default.
> Default: not in this generation. The engine runs as the operator's user,
> and `dev-org doctor` prints that risk. Alternative: a container for each
> attempt before anything else is built, as the old specification says.
> Depends on it: DEL-R23, DEL-R30, DEL-R31, DEL-E2.

> **Open decision OD-DEL-3.** Which installed version the loop runs, and how it is updated.
> Default: a version installed from a commit on the main branch, updated by
> hand: `dev-org stop`, install the newer version, `dev-org start`.
> Alternative: between deliveries the loop installs the newest version itself.
> Depends on it: DEL-R35, DEL-E2, DEL-E9.

> **Open decision OD-DEL-4.** What dev-org does with uncommitted work left by an earlier attempt.
> Default: the next attempt continues in the same working copy, and is told
> which files were left. Alternative: set the work aside as a patch and start
> from the last commit, close to what generation 1 does with a stash; or
> refuse the issue until it is cleaned up.
> Depends on it: DEL-R37, DEL-R45, DEL-E10, DEL-E15, DEL-E20.

> **Settled decision OD-DEL-5.** The limit on attempts.
> Settled by the owner on 4 December 2026: the default. The limit stands, but
> since 25 December 2026 OD-BOARD-14 decides what follows it, not the operator.
> Default: three failed attempts on an issue, each with at most 30 minutes of
> engine time; then the operator is asked. Alternative: no limit, as today; or
> the old specification's three attempts within 60 minutes of model time.
> Depends on it: DEL-R11, DEL-R12, DEL-R14, DEL-E4, DEL-E12, DEL-E16.

> **Open decision OD-DEL-6.** Whether a later attempt is tested again for overlapping files.
> Default: no; its delivery keeps its place. Alternative: it waits until no
> running delivery expects its files, and the variant `checks-red` changes.
> Depends on it: DEL-R15, DEL-E11.

> **Open decision OD-DEL-7.** What keeps the loop alive.
> Default: `dev-org start` sets up a service of the operator's user, recorded
> as its own, that restarts the loop after a crash and after a restart of the
> hub. Alternative: a second dev-org process watches the loop, but not after
> a restart of the hub.
> Depends on it: DEL-R16, DEL-R17, DEL-R32, DEL-E15.

> **Open decision OD-DEL-8.** Where the truth about work lives.
> Default: GitHub, git and the log, and no fourth place. Alternative: a state
> store is the authority for holders, approvals and what was sent, as the old
> specification says.
> Depends on it: DEL-R8, DEL-R27, DEL-E15.

> **Open decision OD-DEL-9.** What happens to work that dev-org cannot propose.
> Default: failed local checks propose nothing, the branch is pushed when the
> attempts are used up, and a conflict goes to the next attempt. Alternative:
> as today, a draft after each failed check, and a conflict ends the delivery.
> Depends on it: DEL-R1, DEL-R14, DEL-R25, DEL-E12.

> **Open decision OD-DEL-10.** How often the loop looks at the board.
> Default: every 60 seconds, as today: the `look_every` line in the table of
> limits. Alternative: every 2 minutes, as the old specification says. A
> card then moves later after a change by hand, and the board's stamp is
> older before it counts as old.
> Depends on it: DEL-R11, DEL-E16, BOARD-R3, BOARD-R20, CLI-R21, CLI-E3.

> **Open decision OD-DEL-11.** Whether a migration, a change to the shape of stored data, is a protected class of its own.
> Default: no. The six classes of DEL-R22 stand. A migration merges by itself
> when it is green, unless its paths fall in one of the six. Its cost: a
> change that can lose stored data needs no yes.
> Alternative: a seventh class with the key `migrations` in `[protected]`.
> Its cost: one more key wherever a class is named, and more pull requests
> wait for the operator.
> The owner has said both. On 2 December: "security, migrations, permissions
> always need approval", and "risky areas (security, migrations,
> permissions) wait for [the owner]". In the owner's handover note: "Risky areas are
> noted, not blocked".
> Depends on it: DEL-R22, DEL-E16, OD-GIT-2.

> **Open decision OD-DEL-12.** Whether a project can switch its level of autonomy.
> Default: not in this generation. Every project has one level: dev-org
> merges what DEL-R21 allows, and a protected class waits for the operator
> (DEL-R22). Its cost: a project cannot ask that a plan be approved first, or
> that every merge wait.
> Alternative: three levels a project sets in its settings, automatic, plan
> approval and manual, which a label on an issue can override. Its cost: a
> setting and a label to build and test, and every view must say which level
> holds.
> The owner's words on 2 December: "Autonomy levels per project, switchable
> and overridable per issue: fully automatic, plan approval, manual".
> Depends on it: DEL-R21, DEL-R22, DEL-E16, OD-GIT-2, OD-BOARD-3,
> OD-BOARD-12.

> **Open decision OD-DEL-13.** When the loop looks, in the story.
> The story's early looks fall at 09:00:05, 09:01:05, 09:12:05 and
> 09:13:05, the later ones at 09:21:00 and 09:22:00, and no 60-second
> rhythm gives both. Default: the times stay. The fixture asks for each
> look, so no example depends on the 60-second rhythm, which is tested on
> its own. Alternative: the pick of #13 moves to 09:21:05; attempt 1 starts
> at 09:21:07 and has run 9m 53s at 09:31.
> Depends on it: the story's looks, OD-DEL-10, and every example that shows
> the pick or the start of #13: BOX-E2, DEL-E12, DEL-E13, DEL-E18, DEL-E20,
> GEN-E8, BOARD-E1, BOARD-E6, BOARD-E15, CLI-E1, CLI-E2, CLI-E4, CLI-E7,
> CLI-E10, CLI-E19, CLI-E21, CLI-E23, CLI-E24, LOG-E3, LOG-E4, LOG-E12,
> LOG-E16, TMUX-E5, TMUX-E6, TMUX-E7, TMUX-E14.

## How this page is checked

- **The fixture.** The story's project `example/shop`, loaded through the seams of GEN-R44: the board, pull requests and checks read from folders, a scripted engine, a set clock, and the two folders given from outside. The test adds a log store that can be made unreachable, a way to kill the loop, and a rented node that answers or not. The engine can commit, edit and leave files uncommitted, touch a protected path, change nothing, go silent, run past its time, ask, die, be refused, or be stopped.
- **The clock and the looks.** The test owns both. It sets the clock to each time an example shows, and makes the loop look there once with `dev-org start --once` (GEN-R44). So no example waits on the loop's own rhythm.
- **The version.** The version an example prints, `1.0.0`, is replaced by the version under test before the comparison, as a commit hash is masked. The command-line page states the rule.
- **Log examples** (DEL-E1, DEL-E4, DEL-E6, DEL-E7, DEL-E9 to DEL-E15, DEL-E20). The fixture plays the variant through the entry that `dev-org start` uses. The test runs `dev-org log` and drops its header. It keeps the lines of the example's issue and the lines that name no issue, from the first time shown to the last, less any word the caption leaves out. The rest is compared character for character.
- **The layout of log lines** follows the log page, and the examples change with it. They are set as LOG-R10 and LOG-R15 say. The text stands in columns 31 to 80 and wraps at a space. Each `why:`, `rule:`, `rebased:`, `kept:`, `left alone:`, `then:` and `next:` starts a detail line, and a commit subject is cut after a whole word with an ellipsis.
- **The brief** (DEL-E18). The scripted engine keeps what it was sent, and the test compares it line by line with DEL-E18. Over every variant, no brief holds a comment by someone else, or a body edited by someone else (DEL-R39).
- **Command examples** (DEL-E2, DEL-E3, DEL-E5, DEL-E8, DEL-E19). The command runs against the fixture. The `$` line is not compared. Lines that start with `error:`, `why:` or `next:` must come on stderr, the rest on stdout (CLI-R5). The exit code is the `[exit n]` line, or 0.
- **The settings and the event** (DEL-E16, DEL-E17). DEL-E16 loads to the limits in force. The event is parsed and compared field by field, and every `reason` must be in the table of this page.
- **Rules with no line to compare** are checked as properties over every variant. Each `delivery.started` has exactly one end (DEL-R2). The stand-in for GitHub never receives a push to the main branch (DEL-R5). No engine session exists while a delivery is checking (DEL-R3). Every removal has a record (DEL-R36). Every session gets the model of the settings or of `--model` (DEL-R41). Every figure of what the engine used is marked `(claimed)` or reads `unknown`, and none is made up (DEL-R43). `dev-org stop 13` changes nothing of any other delivery (DEL-R45).
- **The tests themselves** (DEL-R38). The suite runs with a temporary home folder. A guard compares the operator's two folders before and after, and any difference fails the suite.
- **Proven on the path that runs.** The test of an example goes through the entry a real delivery uses, never a neighbouring function. The four proofs of today are unit tests with stand-ins; each must be replaced by a test through the real entry before its rule counts as met in the next generation.
