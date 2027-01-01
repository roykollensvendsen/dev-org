# The command line

The command line is where the operator asks dev-org what is going on and tells it what to do. It is read on a phone as often as at a desk: ten seconds, 40 columns, sometimes read aloud. Scripts, tmux and the voice tools read the same answers as `--json`. This page is for the operator who reads the output, and for the agent that builds the commands and their tests.

## In short

- Almost none of this exists yet: 29 of the 30 examples below are targets. The section Today says what generation 1 does instead.
- `dev-org status` answers "what is going on" in one screen. `dev-org` alone prints the same.
- The first line counts what needs you. The items come last, each with the exact command that answers it.
- An issue looks the same in every list: mark, number and title, then a line that starts with its state word. In `show` the state is the first row.
- Every view says when it was read. What could not be read is called unreachable or unknown, never nothing.
- Every view fits 80 columns, and 40 on a phone. The narrow form only cuts or wraps; it drops nothing.
- You type the issue number. You never type an internal identifier, and you never type who you are.
- Every command has a `--json` twin, each exit code means one thing, and every error names a next step.

## What the operator sees

### The grammar and the commands

<!-- not run: the form of every command, not a command -->
```text
dev-org <command> [<issue>] ["<text>"] [options]
```

| Group | Command | What it is for | Today |
|---|---|---|---|
| See | `dev-org status` | what runs, what is next, what needs you | new |
| See | `dev-org log [<issue>]` | what happened, newest last; `--follow` keeps reading | `follow` |
| See | `dev-org show <issue>` | one issue: state, attempts, pull request, checks, what it waits for | new; absorbs `ready-check` |
| See | `dev-org transcript <issue>` | what the engine said and did | `session` |
| See | `dev-org next` | what would be picked next, and why | `work --dry-run` |
| Do | `dev-org start` | start the loop | `work --loop` |
| Do | `dev-org stop [<issue>]` | stop the loop; with an issue, end its running attempt now | `interrupt`; new for one issue |
| Do | `dev-org deliver <issue>` | deliver one issue now | `deliver --issue` |
| Do | `dev-org say <issue> "<your words>"` | send words into a running delivery | `steer` |
| Do | `dev-org answer <issue> "<your answer>"` | answer a question that waits on you | new |
| Do | `dev-org approve <issue>` | say yes to what is proposed (a merge, a split) | new |
| Do | `dev-org attach [<issue>]` | go to dev-org's tmux session, or to one delivery | new |
| Talk | `dev-org send`, `inbox`, `thread` | messages between roles and sessions | `message`, `send`, `inbox`, `thread` |
| Setup | `dev-org doctor` | is everything this program needs in place? | new |
| Setup | `dev-org whoami` | who am I here, and what may I do | new |
| Setup | `dev-org login` | give or take back a client's access | `sessions` |
| Setup | `dev-org init`, `check`, `completion` | as today | same |
| Report | `dev-org workload`, `compare`, `flow`, `health`, `audit`, `graph` | how the work went and goes (CLI-R34) | same; `audit` and `graph` new |
| Admin | `dev-org merge`, `sandbox`, `issue-check`, `update`, `restart`, and six more | keep dev-org and its projects running (CLI-R34) | same; `update` and `restart` new |
| Serve | `dev-org api serve`, `mcp serve` | let clients reach the hub (CLI-R40) | new |

Every command must take `--help`. Every command that reads or changes something must also take `--json`; `attach` and `completion` do not. The See commands must take `--narrow`. `start`, `stop`, `deliver`, `say`, `answer` and `approve` must take `--dry-run`. `deliver` and `start` take `--node <node>` and `--model <model>`. Options of one command only: `log --follow`, `log --since <time>`, `log --until <time>`, `transcript --all`, `transcript --attempt <n>`, `deliver --wait`, `start --once`, `flow --since <time>`, `login --revoke`, `login --days <n>` and `work --max-concurrent <n>`. Today's `--repo`, `--workspace`, `--interval` and `--max-cycles` keep their meaning.

`attach` is shown on the tmux page (TMUX-E11). `dev-org login <client>` gives a client its token, `--days <n>` ends it after that many days (CLI-R41), and `--revoke` takes it back; CLI-E14 and the voice page show it. `send`, `inbox` and `thread` keep today's output until a page shows them; none does yet (CLI-R34).

All examples use the reference story: the web shop `example/shop` at 09:31, unless the caption names a variant. A line that starts with `$` is what the operator types. `[exit 3]` under a command's output is its exit code; without it the code is 0. A line `...` stands for lines left out; where the caption names an example, that example shows them. stdout is a command's normal output. stderr is a second stream, for errors and hints, which a program reading the result ignores. Lines that start with `error:`, `warning:` or `hint:` go to stderr, and so do the `why:` and `next:` lines under an `error:` line.

### The overview

**Example CLI-E1.** `dev-org status` in the story at 09:31. Status: target.
<!-- not run: target example; the product has no status command yet -->
```text
$ dev-org status
2 need you
example/shop, read 09:31 CET
loop running; board, log, engine ok

RUNNING 1 of 2
● #13 Prices show two decimals everywhere
  running 9m 58s of 30m, seen 20s ago
CHECKING 1
◷ #12 An empty cart says so instead of showing a blank page
  checking 10m 20s: PR #22
NEXT 1 ready, 1 waiting
○ #17 The order confirmation e-mail shows the delivery date
  ready, priority 3, next to be picked
… #14 Checkout keeps the cart when the connection drops
  waiting for #12 to merge
TODAY 1 merged, 0 failed, 0 partial
✓ #11 The cart total includes shipping
  done: PR #21 merged at 09:20

NEEDS YOU 2
◐ #16 Orders can be exported as a spreadsheet
  partial since yesterday: must be split
  dev-org show 16
  dev-org approve 16
? #15 Choose between card and invoice at checkout
  needs you: asked 41m ago
  "Which payment provider should invoices use: the card provider's own invoice
  product, or a separate one?"
  dev-org answer 15 "<your answer>"
```

How to read it:

- Line 1 answers "do I have to do something". Lines 2 and 3 say whether the rest can be trusted: when it was read, whether the loop is alive, which sources answered.
- Each issue is two lines: what it is, then how it stands. The second line starts with the state word, so it makes sense read aloud or cut out. `seen 20s ago` is the last sign of life.
- `1 of 2`: one delivery runs, and two may run at once. A pull request that waits for checks does not count.
- The blank line marks where your part begins. The newest item is last, so the last line on the screen is the command to run.
- `next to be picked` holds only while nothing else stands in the way; CLI-R10 lists what can.

**Example CLI-E2.** The same overview on a phone, 40 columns. Status: target.
<!-- not run: target example; the product has no status command yet -->
```text
$ dev-org status
2 need you
example/shop, read 09:31 CET
loop running; board, log, engine ok

RUNNING 1 of 2
● #13 Prices show two decimals everywhe…
  running 9m 58s of 30m, seen 20s ago
CHECKING 1
◷ #12 An empty cart says so instead of…
  checking 10m 20s: PR #22
NEXT 1 ready, 1 waiting
○ #17 The order confirmation e-mail sho…
  ready, priority 3, next to be picked
… #14 Checkout keeps the cart when the…
  waiting for #12 to merge
TODAY 1 merged, 0 failed, 0 partial
✓ #11 The cart total includes shipping
  done: PR #21 merged at 09:20

NEEDS YOU 2
◐ #16 Orders can be exported as a sprea…
  partial since yesterday: must be split
  dev-org show 16
  dev-org approve 16
? #15 Choose between card and invoice a…
  needs you: asked 41m ago
  "Which payment provider should
  invoices use: the card provider's own
  invoice product, or a separate one?"
  dev-org answer 15 "<your answer>"
```

How to read it: the same view, line for line. Only titles are cut, with `…`, and the question wraps. A question is never cut. A command is never cut or wrapped, so copying its line gives the whole command; a placeholder in `<...>` is replaced before it runs. Where the locale is not UTF-8, the line of #13 reads `* #13 Prices show two decimals everyw...`.

### What is next

**Example CLI-E3.** `dev-org next`: what would be picked, and why. Status: target.
<!-- not run: target example; today "work --dry-run" names one issue and gives no reason -->
```text
$ dev-org next
next is #17
example/shop, read 09:31 CET

○ #17 The order confirmation e-mail shows the delivery date
  ready, priority 3, next to be picked
  why: the only ready issue (priority 3)
  when: at the next look, within 60s

the other 6 open issues
  2 in flight   #12 #13
  1 waiting     #14 for #12 to merge
  2 need you    #15 #16
  1 epic        #10 collects the others
```

How to read it: `why:` names what decided. With several ready issues it reads `highest priority of 3 ready issues`, or `lowest number of 2 ready issues with priority 2`. Every other open issue is counted once, on the line of its cause.

### One issue

**Example CLI-E4.** `dev-org show` for a running issue and for a waiting one. Status: target.
<!-- not run: target example; the product has no show command yet -->
```text
$ dev-org show 13
● #13 Prices show two decimals everywhere
example/shop, read 09:31 CET

state    running 9m 58s of 30m, seen 20s ago
attempt  1, 0 of 3 failed: opencode, deepseek-v4-flash, local
used     not reported yet
branch   devorg/13-two-decimal-prices
commits  1: "fix: Format every price with two decimals", 4 files, 09:27
checks   not run yet
PR       none yet
latest   09:30 edited shop/templates/cart.html (claimed)
you      nothing is asked of you
$ dev-org show 14
… #14 Checkout keeps the cart when the connection drops
example/shop, read 09:31 CET

state    waiting for #12 to merge
waits    ◷ #12 An empty cart says so instead of showing a blank page
         checking 10m 20s: PR #22
ready    2 of 3: marked ready, lists its files; missing: #12 is still open
you      nothing is asked of you
```

**Example CLI-E5.** `dev-org show 16`: partial, with the proposed split. Status: target.
<!-- not run: target example; the product has no show command yet -->
```text
$ dev-org show 16
◐ #16 Orders can be exported as a spreadsheet
example/shop, read 09:31 CET

state    partial since yesterday 16:40: out of time, must be split
attempt  1, 0 of 3 failed: opencode, deepseek-v4-flash, local; out of time
used     30m 00s, 96k tokens, USD 0.27 (claimed)
branch   devorg/16-orders-export
commits  3: "chore: Keep unfinished work on orders export", 2 files, yesterday
         16:39
checks   local: 2 tests failed, yesterday 16:40
PR       #19, a draft, labelled partial and needs:split
you      a split is proposed; read it, then say yes:
         #16 keeps criteria 1 and 2 (claimed) and goes on from PR #19
         a new issue takes criteria 3 and 4:
         "The order spreadsheet has one row for each order line"
  dev-org approve 16
```

**Example CLI-E6.** `dev-org show 15`: it needs you, 40 columns. Status: target.
<!-- not run: target example; the product has no show command yet -->
```text
$ dev-org show 15
? #15 Choose between card and invoice at
  checkout
example/shop, read 09:31 CET

state    needs you: asked 41m ago
attempt  1, 0 of 3 failed: opencode,
         deepseek-v4-flash, local; it
         stopped to ask
used     18m 44s, 58k tokens, USD 0.17
         (claimed)
branch   devorg/15-card-or-invoice
commits  none yet
checks   not run yet
PR       none yet
you      a question waits for you:
         "Which payment provider should
         invoices use: the card
         provider's own invoice product,
         or a separate one?"
  dev-org answer 15 "<your answer>"
```

How to read these three:

- The same rows in the same order for every issue: `state` first, `you` last. A row with no answer yet says so in words.
- `(claimed)` marks what only the engine reported, such as what an attempt `used`. Every other fact was checked by dev-org itself: the commit exists, the branch exists, the local checks failed.
- `1, 0 of 3 failed` is the attempt's number, then how many of the limit of 3 have failed. A stopped attempt keeps its number and is not counted as failed (DEL-R14).
- The proposal is spelled out above the command that accepts it, so nothing is approved unseen. In `show` a title wraps and is never cut.

### What happened

The line format of the log belongs to the log page, `spec/surfaces/log.md`. Where the first command below and that page differ, that page is right.

**Example CLI-E7.** What happened on #13: the log, the transcript, and an old name. Status: target.
<!-- not run: target example; today these are "follow --task t-GH-13" and "session --task t-GH-13" -->
```text
$ dev-org log 13
...
09:21:00  #13  picked         Prices show two decimals everywhere
                              why: priority 2, ready, depends on nothing open
09:21:02  #13  started        attempt 1: opencode, deepseek-v4-flash, local
09:27:55  #13  committed      fix: Format every price with two… (4 files)
09:30:40  #13  edited         shop/templates/cart.html (claimed)
$ dev-org transcript 13
● #13 Prices show two decimals everywhere
example/shop, read 09:31 CET
attempt 1, as the engine tells it
the last 5 of 43 entries; for all of them:
  dev-org transcript 13 --all

09:25 does  edit shop/templates/order.html
09:26 does  PAYMENT_KEY=[REDACTED] pytest tests/test_prices.py: 12 passed
09:27 does  git commit "fix: Format every price with two decimals"
09:28 says  The cart page formats prices by itself. I will make it use the
            shared function.
09:30 does  edit shop/templates/cart.html
$ dev-org session --task t-GH-13
warning: "session" is now "transcript"; the old name ends with this generation
...
```

How to read it:

- The first `...` is the log's own header, which the log page owns. The last one is the transcript above.
- An entry has a time, a kind and a text. `says` is the engine's words; `does` is a tool call cut to one line. The other kinds are `asked`, what dev-org asked of the engine, `you`, the operator's words, and `thinks`, the engine's private reasoning, shown only with `--all`. `[REDACTED]` stands where a secret was.

### Telling dev-org what to do

**Example CLI-E8.** `dev-org start` while the loop runs, then `dev-org stop` twice. Status: target.
<!-- not run: target example; today these are "work --loop" and "interrupt", and they print other words -->
```text
$ dev-org start
loop already running since 09:00 CET
nothing was started
$ dev-org stop
loop stopped at 09:31 CET, as you asked
  nothing new starts, nothing is cut
  #13 runs on after the stop, until its pull request opens
  PR #22 keeps waiting for its checks
  nothing merges until the loop starts again
  dev-org start
$ dev-org stop
loop already stopped since 09:31 CET
nothing was changed
```

**Example CLI-E9.** `dev-org deliver 17`: first looking, then doing. Status: target.
<!-- not run: target example; today "deliver --dry-run" checks nothing, and "deliver" prints nothing until the delivery ends -->
```text
$ dev-org deliver 17 --dry-run
would start #17, attempt 1
○ #17 The order confirmation e-mail shows the delivery date
  ready, priority 3, next to be picked
  checked: ready, files free, 1 of 2 running
  opencode, deepseek-v4-flash, local
  branch devorg/17-delivery-date-email
nothing was started
$ dev-org deliver 17
started #17, attempt 1, at 09:31 CET
● #17 The order confirmation e-mail shows the delivery date
  running 0s of 30m, seen 0s ago
  opencode, deepseek-v4-flash, local
  branch devorg/17-delivery-date-email
follow it with:
  dev-org log 17 --follow
```

**Example CLI-E10.** `say`, `answer` and `approve`, the last first as a dry run, typed in this order; the approve is the variant `split-approved`. Status: target.
<!-- not run: target example; today only "steer" exists, with typed identity -->
```text
$ dev-org say 13 "Keep the currency symbol in front of the amount."
said to #13 at 09:31 CET
● #13 Prices show two decimals everywhere
  running 9m 58s of 30m, seen 20s ago
  the session has your words:
  "Keep the currency symbol in front of the amount."
$ dev-org answer 15 "Use the card provider's own invoice product."
answered #15 at 09:31 CET
○ #15 Choose between card and invoice at checkout
  ready, priority 2, next to be picked
  your answer:
  "Use the card provider's own invoice product."
1 needs you now
$ dev-org approve 16 --dry-run
would carry out the split of #16
  #16 keeps criteria 1 and 2, and goes on from PR #19
  a new issue takes criteria 3 and 4:
  "The order spreadsheet has one row for each order line"
nothing was approved
$ dev-org approve 16
approved the split of #16 at 09:31 CET
○ #16 Orders can be exported as a spreadsheet
  ready, priority 3
… #23 The order spreadsheet has one row for each order line
  waiting for #16 to merge
0 need you now
```

How to read these three:

- Line 1 says what is true now, and when. Then comes the issue in its new state, with your own words read back. Asking twice changes nothing.
- The loop is stopped the moment you ask. `stop` alone never cuts work in flight, and says which work goes on. A dry run names what it checked and ends `nothing was` and its own word; the real `deliver` answers in seconds and does not wait.
- `seen` still reads 20s ago after `say`: your words are no sign of life from the engine.
- After the split #16 is ready again, behind #15, and goes on from its draft. The new #23 waits for it (BOARD-E9).

**Example CLI-E24.** Variant `delivery-stopped`: `dev-org stop 13` ends one delivery's attempt now, first as a dry run; then `stop 17`, where nothing runs. Status: target.
<!-- not run: target example; today nothing ends one delivery, and "interrupt" stops the whole loop -->
```text
$ dev-org stop 13 --dry-run
would end attempt 1 on #13 now
● #13 Prices show two decimals everywhere
  running 9m 58s of 30m, seen 20s ago
  its work stays on devorg/13-two-decimal-prices
nothing was stopped
$ dev-org stop 13
stopped attempt 1 on #13 at 09:31 CET
? #13 Prices show two decimals everywhere
  needs you: stopped by you at 09:31
  kept: 1 commit, 1 file not committed
  dev-org deliver 13
3 need you now
$ dev-org stop 17
error: #17 has no attempt running
  why:  #17 is ready, and no attempt has started
  next: dev-org show 17
[exit 1]
```

How to read it: the loop and #12 go on. #13 keeps its work and waits for you; the loop does not pick it again until `dev-org deliver 13`. The stopped attempt is not counted as failed.

**Example CLI-E25.** Variant `protected` at 09:34:50: the approval of a merge waits last in NEEDS YOU, with the other blocks left out, and `dev-org approve 12` merges. Status: target.
<!-- not run: target example; the product has no status or approve command yet -->
```text
$ dev-org status
3 need you
...

NEEDS YOU 3
◐ #16 Orders can be exported as a spreadsheet
  partial since yesterday: must be split
  dev-org show 16
  dev-org approve 16
? #15 Choose between card and invoice at checkout
  needs you: asked 44m ago
  "Which payment provider should invoices use: the card provider's own invoice
  product, or a separate one?"
  dev-org answer 15 "<your answer>"
? #12 An empty cart says so instead of showing a blank page
  needs you: approve PR #22
  it changes a protected file (ci): .github/workflows/checks.yml
  dev-org approve 12
$ dev-org approve 12
approved PR #22 at 09:34 CET
✓ #12 An empty cart says so instead of showing a blank page
  done: PR #22 merged at 09:34
2 need you now
```

How to read it: the third line of an approval says why dev-org may not merge alone, in the words of the log (DEL-E6). The item has waited since 09:28:30 and stays until you answer.

### Setup and help

**Example CLI-E11.** `doctor`, `whoami` and `--version`, with everything in place; the rows left out are those of DEL-E2. Status: target.
<!-- not run: target example; the product has none of the three yet -->
```text
$ dev-org doctor
all 14 in place, 1 note
example/shop, checked 09:31 CET

  program     ok    version 1.0.0, installed, not a development checkout
...
  loop        ok    running since 09:00; no other loop on this hub
  leftovers   ok    nothing dev-org made is left without a delivery
  isolation   note  the engine runs as your user, with no container.
                    This is an accepted risk for this generation.

generation   1 (program 1.0.0), from no frozen specification
installed    1 (current)
$ dev-org whoami
you are the operator
example/shop, on the hub
known by  you run dev-org as the operator's user
may       look, steer, decide
$ dev-org --version
dev-org 1.0.0
```

**Example CLI-E12.** The top-level help, and the help of one command. Status: target.
<!-- not run: target example; today's help is 25 commands in one flat list, under notes on how the parser is built -->
```text
$ dev-org --help
dev-org: an organization of coding agents, and how you follow it

usage: dev-org <command> [<issue>] ["<text>"] [options]

Start here
  dev-org                    the same as: dev-org status
  dev-org show 13            everything about one issue
  dev-org answer 15 "<your answer>"
See
  status      what runs, what is next, what needs you
  log         what happened, newest last
  show        one issue: state, attempts, pull request, checks
  transcript  what the engine said and did
  next        what would be picked next, and why
Do
  start       start the loop
  stop        stop the loop, or end one issue's attempt now
  deliver     deliver one issue now
  say         send words into a running delivery
  answer      answer a question that waits on you
  approve     say yes to what is proposed (a merge, a split)
  attach      go to dev-org's tmux session, or to one delivery
Talk          send, inbox, thread
Setup         doctor, whoami, login, check, completion,
              init (not built yet)
Reports       workload, compare, flow, health,
              audit and graph (not built yet)
Admin         knowledge, cooperate, reconstruct, node, model, roles,
              merge, sandbox, issue-check,
              update and restart (not built yet)
Servers       api serve and mcp serve (not built yet)

Every command takes --help, and every view --json. Exit codes: 0 done, 1 failed,
2 typed wrongly, 3 cannot reach, 4 not allowed, 5 not built yet.
$ dev-org say --help
dev-org say: send words into a running delivery

usage: dev-org say <issue> "<your words>" [--dry-run] [--json]

The session working on the issue gets your words as its next input.
It works only while the issue is running or quiet.

Examples
  dev-org say 13 "Keep the currency symbol in front of the amount."
  dev-org say 13 stop after the next commit --dry-run
Options
  --dry-run  show where the words would go; send nothing
  --json     print the result as one JSON object
Exit codes
  0 said   1 nothing runs on the issue   2 typed wrongly
  3 the engine cannot be reached   4 not allowed
See also: dev-org answer, dev-org transcript, dev-org attach
```

How to read these two: `doctor` checks what the program needs, not what the organization is doing; DEL-R32 lists its checks. Help always has the same parts in the same order, and every example in it can be typed as it stands.

### How the work flows

**Example CLI-E29.** `dev-org flow`: how the work flows today, read from the log. Status: target.
<!-- not run: target example; today "flow" prints two lines that start "dev-org flow:", with lead time as a mean in seconds -->
```text
$ dev-org flow
1 merged today, lead time 19m 57s
example/shop, read 09:31 CET

now          1 running, 1 checking, 1 ready, 1 waiting, 2 need you
lead time    19m 57s from picked to merged, the median of 1
at once      at most 1 of 2 running
conflicts    0
checks       7m 42s, the median of 1 finished; PR #22 waits 10m 20s
stuck        0 quiet; 2 need you, the oldest since yesterday 16:40
```

How to read it: one row for each measure, always in this order. `today` starts at local midnight; `--since` reaches further back. Only one delivery ran at a time, because #11, #12 and #13 all expect `shop/templates/cart.html`. A measure with nothing to measure reads `unknown`.

**Example CLI-E30.** `dev-org flow --json`, the twin of CLI-E29; one line, wrapped here. Status: target.
<!-- not run: target example; today "flow --json" prints another shape, with no schema name -->
```json
{"schema": "dev-org.flow.v1", "project": "example/shop", "read_at": "2026-12-02T08:31:00Z",
 "since": "2026-12-01T23:00:00Z", "merged": 1,
 "now": {"running": 1, "checking": 1, "ready": 1, "waiting": 1, "needs_you": 2},
 "lead_time": {"median_s": 1197, "count": 1},
 "at_once": {"most": 1, "limit": 2},
 "conflicts": 0,
 "checks": {"median_s": 462, "count": 1, "waiting": {"pr": 22, "waited_s": 620}},
 "stuck": {"quiet": [], "needs_you": [16, 15], "oldest_since": "2026-12-01T15:40:24Z"}}
```

## Rules

### Grammar and names

**CLI-R1** `target` Every command has the form at the top of this page: one lower-case word, then the issue, then the text. The issue is typed `13`, or `#13` where the shell passes it on. In bash `#13` must be quoted, because an unquoted `#` starts a comment there. After the issue, every word up to the first option is the text, joined with one space, and `--` ends the options. Quotes are needed only for what the shell would change. Each command that takes text shows one placeholder for it: `<your words>` for `say`, `<your answer>` for `answer`. Empty text is refused with exit code 2, and so is text that is exactly a placeholder in angle brackets, such as `<your answer>` or `<your words>`. So a command copied as it stands sends nothing. No command asks for an internal identifier. See CLI-E12 and CLI-E13.
Today: `deliver`, `show`, `log`, `stop` and `transcript` take the plain number. `session`, `steer` and `follow` still take `--task t-GH-17`.

**CLI-R2** `built` `dev-org` with no command prints exactly what `dev-org status` prints, with the same exit code. See CLI-E12.
Proof: `tests/test_cli_shell.py::test_no_command_runs_status` and `tests/test_cli_shell.py::test_no_command_and_status_agree_when_status_is_built`.

**CLI-R3** `target` The caller's identity is never typed. On the hub, whoever runs the program as the operator's user is the operator. Any other client holds a token given by `dev-org login`. No command needs an address, password or file name typed or set by hand. On the hub dev-org finds its own log store, and `doctor` names what it could not find. dev-org knows it runs on the hub only from the hub's own settings, which name the log store. A missing token never makes a machine the hub. A command that needs to know the caller, run with neither the hub's settings nor a token, is refused with exit code 4. See CLI-E11 and CLI-E14.
Today: `session` and `steer` take four typed identity options, and the code marks them verified. The log store's address and password are built into the program, and the README's examples set another by hand.

**CLI-R40** `target` A client that is not the hub reads the log and sends words only through the hub, with its token from `dev-org login`. It never opens the log store, and holds no password for it. The hub serves this with `dev-org api serve`, and `dev-org mcp serve` offers the same as tools (CLI-R34).
Today: there is no way through the hub, so a client would need the store's address and password.

**CLI-R41** `target` A token given by `dev-org login` may carry an end time. After that time it is refused like a token taken back, with exit code 4.
Today: `dev-org login voice --days <n>` sets the end time, and the voice tools refuse the token after it. No command on another machine reads such a token yet, so none exits with code 4 for it.
Proof: `src/dev_org/entries/voice/tests/test_login_end_time.py::test_a_voice_tool_answers_not_allowed_once_the_days_have_passed`.

**CLI-R4** `target` No command waits for typed input: the command is the confirmation. A dry run makes every check the real command makes (DEL-R34). It changes nothing, and exits as the real command would. Its last line is `nothing was` and the command's own word: `started`, `stopped`, `sent`, `answered`, `approved`. See CLI-E9 and CLI-E10.
Today: only `deliver` and `work` take `--dry-run`.

### Streams, exit codes and errors

**CLI-R5** `target` Results go to stdout. Errors, warnings, hints and progress go to stderr, and such a line starts with `error:`, `warning:` or `hint:`. The `why:` and `next:` lines under an `error:` line go there too; elsewhere a `why:` line is part of the result. When stdout is closed early, as by `head`, the command ends at once, quietly, with exit code 0. See CLI-E13, CLI-E15 and CLI-E16.
Today: the shared shell sends errors, warnings, hints and progress to stderr. A command not yet moved onto it may still print them on stdout.

**CLI-R42** `target` No command ends in a traceback. A missing tool, or an error the command did not expect, gives the error of CLI-R7 with exit code 1. A source it cannot reach gives exit code 3. Ctrl-C ends any long-running command at once, quietly, with exit code 130, as shells report it. A view that keeps reading, such as `log --follow`, ends the same way (LOG-R19).
Today: Ctrl-C in `follow --watch` ends at the shell boundary with 130 and no traceback (issue t-GH-609); `tmux --apply` without tmux still prints a Python traceback.

**CLI-R43** `target` While a command waits on a slow source, stderr shows one moving line with the time so far, but only on a terminal. When the wait ends, a line says how long it took. A pipe or a file gets no moving line and no control characters.
Today: one shared waiting line does this for every waiting phase, and `tests/test_cli_shell.py` covers the pipe.

**CLI-R6** `built` The exit code is one of the six below. It says whether the command did what was asked, not whether the organization is healthy: `status` exits 0 when the loop is stopped.
Proof: `tests/test_cli_shell.py::test_the_exit_codes_are_the_six_on_the_page` and `tests/test_cli_shell.py::test_a_handler_cannot_return_a_code_outside_the_six`.

| Code | Meaning | `code` with `--json` | Shown in |
|---|---|---|---|
| 0 | Done, or a true "there is nothing" | none | CLI-E13, CLI-E17 |
| 1 | It was tried and it failed | `failed`, `wrong_state`, `no_such_issue` | CLI-E13, CLI-E20 |
| 2 | The command was typed wrongly | `usage` | CLI-E13 |
| 3 | Something this command needs cannot be reached (the log, the board, the engine) | `unreachable` | CLI-E18 |
| 4 | Not allowed here | `not_allowed` | CLI-E14 |
| 5 | Not built yet | `not_built` | CLI-E13 |

**Example CLI-E13.** Eight answers that are not a result, typed in the story: exit codes 0, 1, 1, 1, 2, 2, 2 and 5. Status: target.
<!-- not run: target example; today "say" and "show" do not exist, and "steer" with no session and "init" exit 0 -->
```text
$ dev-org transcript 17
no transcript for #17: no attempt has started
$ dev-org say 15 "Use the card provider."
error: nothing is running on #15, so nobody would hear this
  why:  #15 needs you: its session stopped at 08:50 to ask a question
  next: dev-org answer 15 "<your answer>"
[exit 1]
$ dev-org show 99
error: example/shop has no issue #99
  why:  GitHub knows no issue with that number
  next: dev-org status
[exit 1]
$ dev-org deliver 10
error: #10 was refused: it is not a slice marked ready
  why:  #10 is an epic: it only collects other issues
  next: dev-org next
[exit 1]
$ dev-org statsu
error: there is no command "statsu"
  why:  the nearest command is "status"
  next: dev-org status
[exit 2]
$ dev-org show #13
error: show needs an issue number
  why:  nothing came after "show"; bash reads an unquoted # as a comment
  next: dev-org show --help
[exit 2]
$ dev-org answer 15 "<your answer>"
error: "<your answer>" is a placeholder, not an answer
  why:  the command was copied as it stands
  next: put your own words between the quotes
[exit 2]
$ dev-org init
error: "init" is not built yet
  why:  the specification names it; this generation does not have it
  next: dev-org --help
[exit 5]
```

**CLI-R7** `target` An error is at most three lines. `error:` says what is wrong, `why:` gives the cause when it is known, and `next:` gives one step: a command wherever one exists. See CLI-E13.
Today: one line on stdout, often with no cause and no step.

**CLI-R8** `target` "There is nothing", "it could not be read" and "you may not read it" are three answers. The first is a line on stdout with exit code 0, the second an error with 3, the third an error with 4. See CLI-E13, CLI-E14 and CLI-E18.
Today: the first two get the same sentence with exit code 0: `session --task` prints "no engine session recorded" in both cases. The third is another line on stdout, with exit code 1.

**Example CLI-E14.** May not read: typed on a laptop whose login, `laptop`, was taken back. Status: target.
<!-- not run: target example; today identity is typed, and a refusal goes to stdout with exit code 1 -->
```text
$ dev-org transcript 13
error: you may not read the transcript of #13
  why:  this client's login was taken back
  next: on the hub: dev-org login laptop
[exit 4]
```

### The shape of every view

**CLI-R9** `built` The first line answers the question that was asked. In `status` it counts what needs the operator: `1 needs you`, and `need you` for any other count. One word may stand in front of the count, the first of these that holds: `LOOP LOST:`, `LOOP PAUSED:`, `LOG DOWN:`, `loop stopped:`. The list is closed. An alarm is in capitals; a state the operator chose is in small letters. The loop is lost when its lock names a process that is gone and nobody asked it to stop. GitHub that cannot be reached pauses the loop (the delivery page), so it shows as `LOOP PAUSED:`. Any other source that is not `ok` is named in the header (CLI-R17). See CLI-E18, CLI-E19, CLI-E20 and CLI-E26.
Proof: `tests/test_cli_status.py::test_the_first_line_counts_what_needs_the_operator`, `tests/test_cli_status.py::test_a_stopped_loop_stands_in_front_of_the_count`, `tests/test_cli_status.py::test_a_lost_board_pauses_the_loop_and_shows_it` and `tests/test_cli_status.py::test_a_lost_log_is_named_before_the_count`.

**CLI-R10** `built` An issue is always the same two lines. Line one is mark, number and title. Line two starts with the state word, then gives the fact that matters in that state. A third line appears only where the table names one. `quiet` counts from the last sign of life, the time the board's `quiet since` gives. An attempt's count of failures stands apart from its number, because a stopped attempt keeps its number and is not counted (DEL-R14). See CLI-E1, CLI-E19, CLI-E24 and CLI-E25.
Proof: `tests/test_cli_status.py::test_an_issue_is_the_mark_number_and_title_then_its_state`.

| State | Line two | Line three, when there is one |
|---|---|---|
| running | `running 9m 58s of 30m, seen 20s ago` | while the loop is stopped: `runs on after the stop`; else from the second attempt: `attempt 2, 1 of 3 failed: checks failed on PR #22` |
| quiet | `quiet 10m 20s, running 19m 58s of 30m` | the same |
| checking | `checking 10m 20s: PR #22` | |
| ready | `ready, priority 3`, then `next to be picked`, or what holds it: `loop stopped`, `loop lost`, `loop paused`, `shares files with #13`, `2 of 2 running`; nothing more when another ready issue comes first | |
| waiting | `waiting for #12 to merge`, `waiting for the loop to start again`, or what it lacks: `waiting to be marked ready`, `waiting for its list of files` | `attempt 1 stopped at 09:33: no credit` |
| needs you | `needs you: asked 41m ago`, `needs you: approve PR #22`, `needs you: 3 of 3 attempts failed`, `needs you: stopped by you at 09:31`; for the loop, `needs you: paused 50s ago` | a question in quotes; why an approval is needed, as `it changes a protected file (ci): .github/workflows/checks.yml`; what a stop kept, as `kept: 1 commit, 1 file not committed`; or the fix in words ending `then:`. Then the command |
| partial | `partial since yesterday: must be split` | the command |
| failed | `failed 30s ago: checks failed on PR #22` | `attempt 2 follows, 1 of 3 failed` |
| done | `done: PR #21 merged at 09:20` | |

**CLI-R11** `built` `status` prints RUNNING, CHECKING, NEXT, TODAY and NEEDS YOU, in that order, each with its count, also when it is 0. Every open issue that is not an epic is in exactly one block: quiet in RUNNING, failed in NEXT, partial in NEEDS YOU. An issue not marked ready, or lacking its list of files, is waiting in NEXT. RUNNING and CHECKING list the longest-standing first, and a quiet delivery counts in `1 of 2`. NEXT is in pick order, ready before waiting. TODAY lists the issues done since local midnight, the newest last; its failed and partial counts point to issues in other blocks. A block shows at most five issues, then `  and 4 more`; NEEDS YOU is never shortened. When nothing runs and nothing is ready, a `hint:` line names the cause. See CLI-E1 and CLI-E16.
Proof: `tests/test_cli_status.py::test_the_blocks_come_in_one_order_each_with_its_count`, `tests/test_cli_status.py::test_every_zero_block_still_shows_its_count`, `tests/test_cli_status.py::test_every_open_issue_that_is_not_an_epic_stands_in_exactly_one_block`, `tests/test_cli_status.py::test_a_block_shows_at_most_five_issues_then_says_how_many_more`, `tests/test_cli_status.py::test_needs_you_is_never_shortened` and `tests/test_cli_status.py::test_nothing_running_and_nothing_ready_gives_a_hint`.

**CLI-R46** `built` When the loop runs and every pick since it started was refused, `status` gives a `hint:` with the newest refusal's words and its `next:` line. These are the words `deliver` prints for the same refusal. The log's `refused` line is to carry them too (LOG-R28 on the log page).
Proof: `tests/test_status_refusal_hint.py::test_status_names_the_newest_refusal_when_every_pick_was_refused`, `tests/test_status_refusal_hint.py::test_no_refusal_hint_when_a_delivery_started_or_the_loop_is_stopped` and `tests/test_status_refusal_hint.py::test_the_hint_and_deliver_use_the_same_words`.

**CLI-R12** `target` What waits on the operator is listed last, after one blank line. Each item says what is asked, in full, and ends with the command that answers it. A split ends with two commands: `show`, because its proposal must be read before the yes, then `approve`. The newest item is last. A paused loop that needs the operator, for lack of credit or a refused key (`no_credit`, `no_access`), is an item of its own, named `loop`, last of all. Any other pause ends by itself and is no item. Nothing that waits on the operator lapses or is answered by default, and dev-org sends no reminder: the item stays, and its age grows. See CLI-E1, CLI-E20 and CLI-E25.
Today: `status` lists what waits last, each item with its command. No test checks the `loop` item, or that an item outlives a day.

**CLI-R13** `built` A command the operator is meant to run stands alone on its line, after two spaces. It is never cut and never wrapped. See CLI-E2.
Proof: `tests/test_cli_status.py::test_a_command_stands_alone_on_its_line_after_two_spaces`.

**CLI-R44** `target` Every command that a view, a `next:` line or a NEEDS YOU item suggests is accepted as printed, once its placeholder is filled in. A test runs each one against the fixture, so a rename breaks a test and not the operator.
Today: the needs-you view once suggested an answer command that did not exist.

**CLI-R14** `built` No line is wider than 80 columns. The width is the terminal's, or `COLUMNS` when stdout is not a terminal, or else 80, and never more than 80. A width under 80, or `--narrow`, gives the narrow form, at 40 columns even on a narrower screen. The narrow form is the same view. In a list a title that does not fit keeps one column less than the width, drops trailing spaces, and ends with `…`. In `show` a title wraps, and goes on two spaces in. Any other long line wraps at the last space that fits, under the first character of the text it continues. See CLI-E2 and CLI-E6.
Proof: `tests/test_cli_views.py::test_the_width_is_the_terminals_or_columns_or_eighty`, `tests/test_cli_views.py::test_a_width_under_eighty_or_the_flag_gives_the_narrow_form`, `tests/test_cli_views.py::test_a_title_is_cut_to_the_width_with_an_ellipsis` and `tests/test_cli_views.py::test_a_long_line_wraps_under_its_text`.

**CLI-R15** `built` Every state is shown as its mark and its word. No fact lives only in a mark, a colour or a column, so a view makes sense read aloud. Colour is used only when stdout is a terminal and `NO_COLOR` is not set. When `LC_ALL`, else `LC_CTYPE`, else `LANG` does not name UTF-8, the ASCII marks of the vocabulary are used (waiting is `.`). A cut title then keeps three columns less and ends with `...`. See CLI-E1 and CLI-E2.
Proof: `tests/test_cli_views.py::test_every_state_is_its_mark_and_word`, `tests/test_cli_views.py::test_colour_only_on_a_terminal_and_never_with_no_color`, `tests/test_cli_views.py::test_the_ascii_marks_where_the_locale_is_not_utf8` and `tests/test_cli_views.py::test_a_cut_title_where_the_locale_is_not_utf8_keeps_three_columns_less`.

**CLI-R16** `built` People see local time as `HH:MM`, and each view names the zone once. An age has one unit, cut down: `20s ago` under a minute, `41m ago` under an hour, then `3h ago`. A duration has its two largest units, the second cut down and written with two digits: `9m 58s`, `5m 05s`, `1h 05m`. A limit keeps its own unit: `of 30m`. Another day is named. In line two of an issue it is the day alone, `since yesterday`; in a `show` row it is day and time, `yesterday 16:40`, then `30 Nov 16:40`. See CLI-E1 and CLI-E5.
Proof: `tests/test_cli_views.py::test_a_view_names_the_zone_once`, `tests/test_cli_views.py::test_an_age_has_one_unit`, `tests/test_cli_views.py::test_a_duration_has_two_units_with_the_second_in_two_digits`, `tests/test_cli_views.py::test_a_limit_keeps_its_own_unit` and `tests/test_cli_views.py::test_another_day_is_named`.

### Truth

**CLI-R17** `target` Every view that reads the board, the log or the engine says when it read them. That is its second line, or the line after the title when the title wraps. In `status` a header follows, in this order. First the loop: `loop running`, `loop stopped at 09:26, as you asked`, `loop paused since 09:33:` with the cause on the next line, or, for a lost loop, `the loop ended at 09:24 without a stop`. Then the sources that are `ok`, after `loop running; ` or on a line of their own. Then every other source: `board stale, read 09:12`, or `log unreachable since 09:28:` with the cause on the next line. A command follows when NEEDS YOU does not already hold the fix: `dev-org start` for a stopped or lost loop. A source is `stale` when its last good read is older than two looks: 120s with the default limit (DEL-R11). `status` and the voice tools use this one threshold. Other views name a source only when it is not `ok`. A stale source does not change the exit code. See CLI-E1, CLI-E18, CLI-E19, CLI-E20 and CLI-E26.
Today: `status`, `show` and `next` exist, but no test checks this header, its order or the stale threshold.

**CLI-R45** `target` `status`, `next` and `show` answer within 5 seconds from a cold start, whatever the number of open issues.
Today: `status` answers in seconds, where it once took 52 seconds; no test holds it to 5.

**CLI-R18** `target` When a source cannot be read, `status`, `show` and `next` give the alarm of CLI-R9 and the header of CLI-R17, and print what the other sources give. A fact only the lost source knows, by the table below, reads `unknown since 09:28`, and a count that may be too low reads `at least 2`. Every other command prints only the error, whose `why:` names the cause. The exit code is 3. See CLI-E18.
Today: `follow --task` and `follow --since` print the degraded-source banner (t-GH-614) instead of "durable log unreachable; nothing to show.", and exit 0. Plain `follow` opens with the same banner and shows the temporary trace's rows marked `partial`, also with exit code 0. `status` opens with the same banner when the log is down; `log` and `flow` still print only the error and exit 3.

| Source | What only it knows |
|---|---|
| board | issues, titles, labels, priority, what an issue depends on; pull requests, their checks and merges |
| log | when an attempt started, its signs of life and commits, what was asked; failed and partial today |
| engine | whether a session is alive now |

**CLI-R19** `target` What only the engine reported ends with `(claimed)`, and a transcript says in its header whose account it is. See CLI-E4 and CLI-E7.
Today: `tmux` marks engine-reported progress `(claimed)`, and `transcript` says whose account it is (CLI-R23). No test names this rule.

**CLI-R20** `built` An issue is shown as running only while its attempt is in flight: from `started` until its pull request opens or the attempt ends. The local checks and the push after the engine's turn count as running. It is shown as quiet after 10 minutes without a sign of life. See CLI-E1.
Proof: `src/dev_org/entries/commands/status/tests/test_running_only_in_flight.py::test_status_lists_the_issue_under_running_from_start_through_checks_and_push`, `src/dev_org/entries/commands/status/tests/test_running_only_in_flight.py::test_status_moves_the_issue_out_of_running_when_its_pull_request_opens`, `src/dev_org/entries/commands/status/tests/test_running_only_in_flight.py::test_status_moves_the_issue_out_of_running_when_its_attempt_ends_without_one`, `src/dev_org/entries/commands/status/tests/test_running_only_in_flight.py::test_status_shows_the_issue_quiet_after_ten_minutes_without_a_sign` and `src/dev_org/entries/commands/status/tests/test_running_only_in_flight.py::test_status_shows_the_issue_running_again_at_the_next_sign`.

### What each command holds

**CLI-R21** `built` `next` makes the checks the loop makes before a start (DEL-R33, DEL-R34). Pick order is priority, lowest number first, then issue number; an issue with no priority comes last. `why:` names what decided, and every other open issue is counted once, on the line of its cause. `when:` reads `at the next look, within 60s`, or `when the loop starts again`. When nothing is ready the first line says so, `soonest:` names the waiting issue whose blocker is furthest on, or `none`, and the exit code is 0. With no open issue at all, the block of causes is the one line `no open issues`. See CLI-E3, CLI-E17 and CLI-E27.
Proof: `tests/test_cli_status.py::test_next_names_the_pick_with_why_and_when`, `tests/test_cli_status.py::test_next_with_several_ready_names_what_decided`, `tests/test_cli_status.py::test_next_when_the_loop_is_stopped_says_when_it_would_start`, `tests/test_cli_status.py::test_next_counts_every_other_open_issue_once_on_the_line_of_its_cause`, `tests/test_cli_status.py::test_next_when_nothing_is_ready_says_soonest_and_exits_zero` and `tests/test_cli_status.py::test_next_with_no_open_issues_says_so`.

**CLI-R22** `built` `show` prints the issue, the read line, then the rows below in this order. A row with no answer yet says so in words. See CLI-E4, CLI-E5 and CLI-E6.
Proof: `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_show_prints_the_issue_then_the_read_line_then_the_rows_in_order`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_show_rows_hold_the_story_facts`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_a_row_with_no_answer_yet_says_so_in_words`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_show_of_a_waiting_issue_shows_waits_and_ready_and_no_attempt_rows`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_show_of_a_needs_you_issue_reads_the_question_and_the_command` and `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_show_of_a_partial_issue_shows_the_split_above_its_yes`.

| Row | Shown | Holds |
|---|---|---|
| `state` | always | line two of CLI-R10, with the time of another day, and its cause in full |
| `waits` | while it is waiting | what it waits for; an issue is shown as its own two lines |
| `ready` | before the first attempt | marked ready, lists its files, depends on nothing open: how many hold, and which are missing |
| `attempt` | from the first attempt | its number, then how many of the limit have failed, as `1, 0 of 3 failed`; engine, model, node; how an ended attempt ended |
| `used` | from the first attempt | what the engine reported for the attempts that have ended, summed: engine time, tokens and money, in the forms the log page gives an attempt's end, then `(claimed)`; never an estimate. `not reported yet` before one has ended, `unknown` for what no attempt reported, and `at least` before a sum that lacks one attempt's report |
| `branch`, `commits` | from the first attempt | the delivery branch; `<count>: "<newest subject>", <n> files, <time>`, or `none yet` |
| `checks`, `PR` | from the first attempt | `local: <result>, <time>`, then `; PR: <result>` once CI ran, or `not run yet`; number, draft or not, labels joined with `, ` and a last ` and `, or `none yet` |
| `latest` | while it is running or quiet | the newest line of `dev-org log <issue>`: time, word, text |
| `you` | always | what is asked, in full, then the command; or `nothing is asked of you` |

**CLI-R23** `built` `transcript` prints the newest five entries of the newest attempt, oldest first, under a header that says whose account it is. It never shows a password, token, key or connection string: `[REDACTED]` stands in its place. It never shows the value of an environment variable, the content of a file, or another project's transcript. `--all` prints every entry of the attempt, and adds the engine's private reasoning, which the header's count leaves out. See CLI-E7.
Proof: `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_transcript_prints_the_newest_five_of_the_newest_attempt_oldest_first`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_transcript_header_says_whose_account_it_is`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_transcript_redacts_every_secret`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_transcript_shows_no_environment_value_and_no_file_content`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_transcript_all_prints_every_entry_and_adds_the_reasoning`, `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_transcript_reads_only_the_attempt_own_session` and `src/dev_org/entries/commands/status/tests/test_cli_show.py::test_transcript_of_an_issue_with_no_attempt_says_so_and_exits_zero`.

**CLI-R24** `target` `doctor` makes the checks DEL-R32 names, one row each: name, state and what was found. The state is `ok`, `note` or `MISSING`, in a column as wide as the widest state shown, plus two. Rows come in the order of DEL-E2, then notes, then what is missing, with the way to fix it. The two generation lines of GEN-R38 follow, after a blank line. The first line is `all 14 in place` or `1 of 14 missing: model`, then `, 1 note` when there are notes. The exit code is 1 when a delivery needs what is missing. A source that is down is a finding here, so `doctor` never exits 3. A credential's place is named, never its value. `whoami` says who the caller is, how dev-org knows, and which action classes the caller may use. See CLI-E11 and CLI-E20.
Today: `doctor` exists and makes every check DEL-E2 shows, its rows proven by `src/dev_org/entries/commands/status/tests/test_cli_show.py`; `whoami` does not exist yet.

### Commands that change something

**CLI-R25** `target` A command that changes one issue says on its first line what was done and when, then shows the issue in its new state. Indented lines may follow: the engine and the branch for `deliver`, the operator's words read back for `say` and `answer`. `seen` moves only with a sign of life as the vocabulary defines it. The operator's words are not one, so after `say` it is unchanged. `approve` of a merge waits for GitHub's answer, at most five seconds, and then shows the issue `done`. When the merge cannot go on at once, as while the loop is stopped, the yes is kept, the issue shows `checking`, and the merge follows at a look (DEL-R22). `answer`, `approve` and `stop <issue>` end with the count of what still needs the operator. See CLI-E9, CLI-E10, CLI-E24 and CLI-E25.
Today: `steer` prints a session identifier and a message identifier.

**CLI-R26** `target` `start` and `stop` return at once and report the state that now holds. Asking for a state that already holds changes nothing and exits 0 (DEL-R9). The loop is `stopped` from the moment `stop` is asked: nothing new starts and nothing merges. An attempt already running runs on to its own end, until its pull request opens or it ends. Its line says `runs on after the stop`, and the loop's process ends with the last such attempt (DEL-R19). A `start` before then takes the stop back, and the same loop runs again. See CLI-E8 and CLI-E19.
Today: `start` and `stop` set a durable run-state and report it, idempotently; `stop` also writes the shared `loop-stop` marker for a foreground `work --loop`.

**CLI-R47** `target` `dev-org update` upgrades the engine program only while the loop is stopped and no attempt runs. Otherwise it changes nothing and exits 1, naming what still runs. Afterwards it checks the engine's new version, and a failed upgrade changes nothing else. It never touches the operator's own engine sessions. `dev-org restart` is `stop`, then `start` once no attempt runs.
Today: the operator upgrades the engine by hand and picks the moment; neither command exists.

**CLI-R37** `target` `dev-org stop <issue>` ends that issue's running attempt now. The work so far stays on its branch and in its working copy (DEL-R37). The issue then needs the operator, of the kind `stopped`, with line two `needs you: stopped by you at 09:31`. The loop picks it again only after `dev-org deliver <issue>`. The attempt is not counted as failed, and the log writes its end with the reason `stopped_by_operator` (the log page). The exit code is 0 when an attempt was ended. Otherwise it is 1, with `error: #17 has no attempt running` and `code` `wrong_state`. Voice cannot do this: it refuses and gives this command. `dev-org stop` with no issue stops the loop (CLI-R26). See CLI-E24.
Today: `stop <issue>` ends the running attempt through the state-folder attempt store; the real hub's running session is not ended, and `deliver <issue>` clears the stopped hold.

**CLI-R39** `target` `dev-org start --once` starts the loop for one look, then stops it as `stop` does. It returns when that look is done, and an attempt the look started runs on after the stop. Typed again while such an attempt runs, it takes the stop back for one more look. Its first line says that the loop looked once and stopped; the lines under it say what the look found, as `start` does. It exits as `start` does. A test uses it with the seams of GEN-R44 to make a look happen when the test chooses. See CLI-E27.
Today: plain `work` makes one pass of the loop in the foreground, and waits until the delivery it started ends.

**CLI-R27** `target` `deliver` answers within five seconds, because the checks of DEL-R33 come first: the attempt has started, or a guard refused it. A refusal is an error with exit code 1, `code` `wrong_state` and the guard's `reason` (DEL-E8). With `--wait` it then prints what `dev-org log <issue> --follow` prints until the attempt ends, and exits 1 unless a pull request was opened. See CLI-E9 and CLI-E13.
Today: `deliver <issue>` refuses a not-clear issue first with exit code 1, `code` `wrong_state` and its reason; with `--wait` it follows the issue's log while the attempt runs.

**CLI-R28** `target` A command that is allowed, but not possible in the present state, changes nothing and exits 1. The error names that state, and `next:` names the command that fits it. See CLI-E13.
Today: `steer` with no session prints "no engine session recorded" and exits 0.

### Help, and names that come and go

**CLI-R29** `target` Every help text has the same parts in this order: purpose, usage, at most three sentences, examples, options, exit codes, see also. Its examples can be typed as they stand. It cites no issue and no code name. `dev-org --version` prints the version. See CLI-E11 and CLI-E12.
Today: the help of `follow` cites three issues and a code name. `dev-org --version` prints the version.

**CLI-R30** `built` The argument parser and shell completion take every command and every option from one table, so both name the same commands and options. An option that belongs to another command is refused. See CLI-E15.
Proven by `tests/test_cli_completion.py::test_the_command_table_is_one_consistent_set`, `tests/test_cli_completion.py::test_bash_completion_lists_every_commands_options` and `tests/test_cli_completion.py::test_a_foreign_option_is_refused_for_a_command_that_does_not_take_it`.

**CLI-R49** `target` `dev-org --help --json` prints the command table of CLI-R30 as one `dev-org.commands.v1` object: each command, its options and its exit codes.
Today: only shell completion reads the table.

**CLI-R31** `built` A command cannot be added without an example that a test runs. See CLI-E15.
Proven by `tests/test_documented_commands.py::test_every_verb_the_command_has_appears_in_a_worked_example`.

**Example CLI-E15.** Shell completion, made from the same table as the help; this block is run as it stands. Status: built.
```console
$ dev-org completion bash | head -n 3
# bash completion for dev-org (generated from the command's own table)
_dev-org() {
    local cur sub i
```

**Example CLI-E32.** `answer` is a command: the suggestion a `status` NEEDS YOU item prints, run as it stands. The placeholder is refused with exit 2 (a copied suggestion sends nothing), and the command's own parser — not an "unknown command" — is what says so, so a renamed or removed `answer` breaks this block. Status: built.
```console
$ dev-org answer 15 "<your answer>"
error: "<your answer>" is a placeholder, not an answer
  why:  the command was copied as it stands
  next: put your own words between the quotes
```

**CLI-R32** `target` A command the specification names and the product lacks prints an error and exits 5, and help marks it `(not built yet)`. See CLI-E12 and CLI-E13.
Today: `init` prints "not implemented yet" and exits 0.

**CLI-R33** `target` Every old name below works for one generation. It runs the new command, accepts the old spelling of the issue, and first prints one warning on stderr. `work` delivers what `next` would pick. `--watch <n>` becomes `--follow`, and its number is ignored. `--cursor` and the four identity options are accepted, ignored and named in the warning. See CLI-E7.
Today: the new names exist beside the old ones. Each old name still runs its own code, and its warning names the new command.

| Today | From now on |
|---|---|
| `work --loop`, `work --dry-run`, `work` | `start`, `next`, `next` then `deliver <issue>` |
| `interrupt`, `deliver --issue 17` | `stop`, `deliver 17` |
| `follow`, `follow --task t-GH-13`, `follow --watch 5` | `log`, `log 13`, `log --follow` |
| `follow --since`, `follow --until` | `log --since`, `log --until` |
| `session --task t-GH-13`, `steer --task t-GH-13 --text "..."` | `transcript 13`, `say 13 "..."` |
| `ready-check 17`, `tmux`, `tmux --apply` | `show 17`, `status`, `attach` |
| `message`, `sessions` | `send`, `login` |

**CLI-R34** `target` Beside the commands of the table at the top, dev-org has the commands below; six of them are not built yet. They keep today's names and follow this page on streams, exit codes, errors, identity and `--json`. CLI-R38 fixes the layout of `flow`, CLI-R48 the content of `health`, and CLI-R47 what `update` and `restart` do. The others, and `send`, `inbox` and `thread`, have no example on any page yet, so this page does not fix their layout. Until a page gives one an example, GEN-R45 counts it as not core, and OD-GEN-8 decides whether it stays. See CLI-E12 and CLI-E29.
Today: `audit`, `graph`, `update`, `restart`, `api serve` and `mcp serve` do not exist. The others print to stdout only, and only `flow` takes `--json`.

| Group | Commands | What they are for |
|---|---|---|
| Reports | `workload`, `compare`, `flow`, `health` | how the work went and how it goes now |
| Reports | `audit`, `graph` | one pass that checks the board against itself; the issues and their dependencies as a graph |
| Administration | `knowledge`, `cooperate`, `reconstruct`, `node`, `model`, `roles` | as today |
| Administration | `merge`, `sandbox`, `issue-check` | arm or switch off the merging of one pull request; run one job on a rented machine; check an issue's text against the form of a slice |
| Administration | `update`, `restart` | upgrade the engine while nothing runs; stop and start the loop |
| Servers | `api serve`, `mcp serve` | let a client that is not the hub read and send through the hub (CLI-R40) |

`check` stays under Setup, as in the table at the top.

**CLI-R48** `target` `health` is a report. It fits one screen of 80 by 24. It says which deliveries are live, which views are stale, what is next, which claims hold, and whether the chain of ready issues moves. It reads the log and the running processes, and changes nothing.
Today: built for the night watch, with no example on any page.

**CLI-R38** `target` `flow` says how the work flows, from the log alone: today from local midnight, or from `--since <time>`. Line 1 counts what merged and gives the lead time. Six rows follow, in this order. `now` counts running, checking, ready, waiting and need you, as `status` does. `lead time` is the median time from `picked` to `merged`. `at once` is the most deliveries running at the same moment, of the limit. `conflicts` counts the `merge blocked` lines for a conflict. `checks` is the median time the checks on a pull request took, then the pull request that has waited longest. `stuck` counts quiet deliveries and what waits on the operator, with the oldest. A measure with nothing to measure reads `unknown`, never 0. See CLI-E29 and CLI-E30.
Today: `flow` prints two lines that start `dev-org flow:`. Its lead time is a mean in seconds from when the product first recorded the issue, and its CI time is a sum.

**CLI-R50** `target` `flow --stages` says where the work waits. Each issue passes through stages, and dev-org writes an event with its time at every move from one stage to the next: `ready`, `picked`, `PR opened`, `checks passed` or `CHECKS FAILED`, `merged`, and the parked stages `need you`, `merge blocked` and `waiting`. One row per stage gives the median time an issue spent in it over the period, how many are in it now, and the oldest of them. The stage with the longest median, or the most issues now, is where the work piles up. A stage nobody passed reads `unknown`, never 0. See CLI-E31. Today: no stage times; the log has no event for an issue marked ready, and `flow` counts every `loop.delivered`, failures and test runs included.

**Example CLI-E31.** `dev-org flow --stages` over one day. Status: target.
<!-- not run: target example; the product has no --stages option yet -->
```text
$ dev-org flow --stages --since yesterday
14 merged since yesterday 00:00, lead time 1h 12m
example/shop, read 09:31 CET

stage          median   now  oldest
ready          41m        6  #31, since 07:02
picked         18m        2  #28, 24m
PR opened      3m         0
checks         8m 05s     1  PR #44, 6m
merge queue    22m        4  PR #40, 1h 05m
need you       2h 10m     2  #19, since yesterday 16:40
merge blocked  unknown    0
```

How to read it: the time from picked to PR opened is the engine's work, checks is CI, and merge queue is the wait for the one-at-a-time merge after the checks passed. Here four green pull requests wait in the merge queue, and the oldest for over an hour: that is where to look first.

## When things go wrong

**Example CLI-E16.** `dev-org status` in the variant `empty`. Status: target.
<!-- not run: target example; the product has no status command yet -->
```text
$ dev-org status
0 need you
example/shop, read 09:31 CET
loop running; board, log, engine ok

RUNNING 0 of 2
CHECKING 0
NEXT 0 ready, 0 waiting
TODAY 0 merged, 0 failed, 0 partial

NEEDS YOU 0
hint: nothing is ready; mark an issue ready on the board
```

**Example CLI-E17.** `dev-org next` when nothing is ready: the story with #17 lacking its list of files. Status: target.
<!-- not run: target example; today "work --dry-run" prints one line with no reason and exits 0; plain "work" lists a reason per open issue and exits 1 -->
```text
$ dev-org next
nothing is ready
example/shop, read 09:31 CET

all 7 open issues, by cause
  2 in flight   #12 #13
  2 waiting     #14 for #12 to merge
                #17 for its list of files
  2 need you    #15 #16
  1 epic        #10 collects the others

soonest: #14, when #12 merges
```

**Example CLI-E27.** Variant `empty` at 09:00, when no issue is ready: one look for a test, the start of the loop, and the old name `work`; every exit code is 0. Status: target.
<!-- not run: target example; today "work --loop" stays in the foreground, and plain "work" exits 1 when nothing is clear -->
```text
$ dev-org start --once
loop looked once at 09:00 CET, and stopped
  no issue is ready
hint: nothing is ready; mark an issue ready on the board
$ dev-org start
loop started at 09:00 CET
  looks at the board every 60s
  runs at most 2 deliveries at once
  no issue is ready
hint: nothing is ready; mark an issue ready on the board
$ dev-org work
warning: "work" is "next" then "deliver"; the old name ends with this generation
nothing is ready
example/shop, read 09:00 CET

no open issues

soonest: none
```

How to read it: a loop with nothing to do is no failure, so each command exits 0 and its `hint:` says what would change that. `work` prints what `next` prints and delivers nothing.

**Example CLI-E18.** The variant `log-down`: the overview, with the rest as in CLI-E1, then a command that needs the log. Status: target.
<!-- not run: target example; today an unreadable log looks like an empty one, with exit code 0 -->
```text
$ dev-org status
LOG DOWN: at least 2 need you
example/shop, read 09:31 CET
loop running; board, engine ok
log unreachable since 09:28:
connection refused
  dev-org doctor

RUNNING 1 of 2
● #13 Prices show two decimals everywhere
  running, seen unknown since 09:28
...
TODAY 1 merged, the rest unknown
✓ #11 The cart total includes shipping
  done: PR #21 merged at 09:20

NEEDS YOU at least 2
...
[exit 3]
$ dev-org log 13
error: the log cannot be read
  why:  the log store has refused the connection since 09:28
  next: dev-org doctor
[exit 3]
```

How to read it: the first two words are the alarm, and the header says what is down, since when, why, and what to run. The board and the engine still answer, so their facts are shown: #13's session is alive, and #11 merged. When #13 started and when it last moved are in the log, so they read `unknown`, and both counts read `at least`. Nothing became zero, and no block went missing.

**Example CLI-E19.** The variant `loop-stopped`: the lines of the overview that differ from CLI-E1, then `dev-org start`. Status: target.
<!-- not run: target example; the product has no status command yet, and "work --loop" stays in the foreground -->
```text
$ dev-org status
loop stopped: 2 need you
example/shop, read 09:31 CET
loop stopped at 09:26, as you asked
  dev-org start
board, log, engine ok

RUNNING 1 of 2
● #13 Prices show two decimals everywhere
  running 9m 58s of 30m, seen 20s ago
  runs on after the stop
...
○ #17 The order confirmation e-mail shows the delivery date
  ready, priority 3, loop stopped
...
$ dev-org start
loop started at 09:31 CET
  looks at the board every 60s
  runs at most 2 deliveries at once
  1 issue is ready: #17
```

**Example CLI-E20.** The variant `no-credit` at 09:34: the overview, with the rest as in CLI-E1 three minutes on, then `dev-org doctor`, where `...` stands for its other 14 rows. Status: target.
<!-- not run: target example; today nothing notices a refused provider: the watch script outside the product only restarts a loop that stopped or went silent, and merges green pull requests -->
```text
$ dev-org status
LOOP PAUSED: 3 need you
example/shop, read 09:34 CET
loop paused since 09:33:
the model provider has no credit left
board, log, engine ok

RUNNING 0 of 2
CHECKING 1
◷ #12 An empty cart says so instead of showing a blank page
  checking 13m 20s: PR #22
NEXT 1 ready, 2 waiting
○ #17 The order confirmation e-mail shows the delivery date
  ready, priority 3, loop paused
… #13 Prices show two decimals everywhere
  waiting for the loop to start again
  attempt 1 stopped at 09:33: no credit
...

NEEDS YOU 3
...
? loop No credit at the model provider
  needs you: paused 50s ago
  add credit at the provider, then:
  dev-org start
$ dev-org doctor
1 of 14 missing: model, 1 note
example/shop, checked 09:34 CET

...
  model       MISSING  deepseek-v4-flash refuses: no credit left
                       add credit at the provider, then:
  dev-org start
[exit 1]
```

How to read these two:

- A loop the operator stopped is said in small letters and does not count as needing you. A pause dev-org chose itself is an alarm, and this one counts, because only the operator can add credit.
- In CLI-E19 the loop has been stopped since 09:26, and #13, which was running then, runs on after the stop. `dev-org start` takes the stop back.
- The paused loop is the last item, because nothing else moves until it is answered. `loop` stands where the number of an issue would.
- #13 keeps its commit and waits. #17 stays `ready`, and its line says why it is not picked. The missing check is last in `doctor`, after the note, with the way to fix it.
- The header of the paused loop names no command, because the item in NEEDS YOU holds it. The stopped loop of CLI-E19 is no item, so its header does.

**Example CLI-E26.** The variant `loop-killed` at 09:25, after the kill and before dev-org starts the loop again: the first lines of the overview. Status: target.
<!-- not run: target example; the product has no status command yet, and nothing tells a loop that died from one that was stopped -->
```text
$ dev-org status
LOOP LOST: 2 need you
example/shop, read 09:25 CET
the loop ended at 09:24 without a stop
  dev-org start
board, log, engine ok
...
```

How to read it: the loop's lock names a process that is gone, and nobody asked it to stop, so the first word is an alarm. Nothing new starts and nothing merges until a loop runs again. dev-org starts it again within 60 seconds (DEL-R17); `dev-org start` does it now. A lost loop is no item of NEEDS YOU, so the header holds the command.

## For programs

**CLI-R35** `target` With `--json` a command prints one object on stdout, with `"schema": "dev-org.<name>.v1"`. `log` and `transcript` print one object for each line. An error is one `dev-org.error.v1` object on stderr, with the same exit code, also when the command was typed wrongly. When a source is lost, `status`, `show` and `next` still print their object on stdout, exit 3, and print nothing on stderr: the object's `sources` says what is down. Every other command then prints only the error object (CLI-R18). When there is nothing, a stream prints no object and exits 0, and `next` prints its object with `"pick": null`. See CLI-E21, CLI-E22, CLI-E23 and CLI-E28.
Today: `flow` and `ready-check` take `--json`, in two shapes with no schema name.

**CLI-R36** `target` Within one schema version, fields are only added. The object holds the same facts as the view, in full: titles are never cut, times are ISO 8601 in UTC, and unknown is `null`, never 0. `line` is line two exactly as people see it, so every surface can say the same sentence. See CLI-E21.
Today: no object carries a schema name, and the shapes differ.

**Example CLI-E21.** `dev-org status --json`, the twin of CLI-E1; printed as one line, wrapped here for reading. Status: target.
<!-- not run: target example; the product has no status command yet -->
```json
{"schema": "dev-org.status.v1", "project": "example/shop", "read_at": "2026-12-02T08:31:00Z",
 "needs_you_count": 2, "count_is_complete": true,
 "loop": {"state": "running", "since": "2026-12-02T08:00:00Z", "why": null},
 "sources": {"board": {"state": "ok", "read_at": "2026-12-02T08:31:00Z", "why": null},
  "log": {"state": "ok", "read_at": "2026-12-02T08:31:00Z", "why": null},
  "engine": {"state": "ok", "read_at": "2026-12-02T08:31:00Z", "why": null}},
 "running": {"count": 1, "limit": 2, "issues": [
  {"issue": 13, "title": "Prices show two decimals everywhere", "state": "running",
   "line": "running 9m 58s of 30m, seen 20s ago", "line3": null, "priority": 2, "attempt": 1,
   "since": "2026-12-02T08:21:02Z", "seen_at": "2026-12-02T08:30:40Z", "pr": null,
   "waits_for": [], "reason": null, "needs": null, "task_id": "t-GH-13"}]},
 "checking": {"count": 1, "issues": [{"issue": 12, "state": "checking", "pr": 22}]},
 "next": {"ready": 1, "waiting": 1, "pick": 17, "issues": [
  {"issue": 17, "state": "ready", "line": "ready, priority 3, next to be picked"},
  {"issue": 14, "state": "waiting", "waits_for": [12], "reason": "depends_on_open_issue"}]},
 "today": {"merged": 1, "failed": 0, "partial": 0, "issues": [{"issue": 11, "state": "done", "pr": 21}]},
 "needs_you": {"count": 2, "issues": [
  {"issue": 16, "state": "partial", "since": "2026-12-01T15:40:24Z", "pr": 19,
   "needs": {"kind": "split", "asks": "a split is proposed",
    "read_first": "dev-org show 16", "answer_with": "dev-org approve 16"}},
  {"issue": 15, "state": "needs you", "since": "2026-12-02T07:50:00Z",
   "needs": {"kind": "question", "read_first": null,
    "asks": "Which payment provider should invoices use: the card provider's own invoice product, or a separate one?",
    "answer_with": "dev-org answer 15 \"<your answer>\""}}]}}
```

An issue object has the fourteen fields that #13 shows, wherever it appears. A field that does not apply is `null`, and none is left out; the example shows the other issues in short. `line3` is the third line of CLI-R10. `since` is when the present state began. `reason` says why an issue is not in flight: one of the reasons of `delivery.refused` on the delivery page, `loop_stopped` or `loop_lost`. `needs` always holds `kind`, `asks`, `read_first` (the command to read first, or `null`) and `answer_with`; every page that says how to answer uses this shape. The paused loop in NEEDS YOU is an issue object with `"issue": null`, its cause as `title`, and `needs.kind` `stopped`. `loop.state` is `running`, `paused`, `stopped` or `lost`. A source holds its state, the time of its last good read, and why it is not `ok`; one that is not `ok` adds `since`, when that began. In the variant `log-down` the object keeps its shape: the log's `state` is `unreachable`, `count_is_complete` is `false`, and `null` stands where the view says `unknown` (CLI-E28).

**Example CLI-E28.** `dev-org status --json` in the variant `log-down`, the twin of CLI-E18, with the fields that differ from CLI-E21; it goes to stdout, stderr stays empty, and the exit code is 3. Status: target.
<!-- not run: target example; the product has no status command yet -->
```json
{"schema": "dev-org.status.v1", "project": "example/shop", "read_at": "2026-12-02T08:31:00Z",
 "needs_you_count": 2, "count_is_complete": false,
 "sources": {"log": {"state": "unreachable", "read_at": null, "since": "2026-12-02T08:28:00Z",
   "why": "connection refused"}},
 "running": {"count": 1, "limit": 2, "issues": [
  {"issue": 13, "state": "running", "line": "running, seen unknown since 09:28",
   "attempt": null, "since": null, "seen_at": null}]},
 "today": {"merged": 1, "failed": null, "partial": null}}
```

**Example CLI-E22.** What `--json` prints for the `answer` of CLI-E10, and for three errors of CLI-E13 and CLI-E14; one object for each command. Status: target.
<!-- not run: target example; the product has no result object and no error object yet -->
```json
{"schema": "dev-org.result.v1", "command": "answer", "issue": 15, "done": true, "dry_run": false,
 "at": "2026-12-02T08:31:00Z", "line": "answered #15 at 09:31 CET", "needs_you_count": 1,
 "issues": [{"issue": 15, "state": "ready", "line": "ready, priority 2, next to be picked"}]}
{"schema": "dev-org.error.v1", "code": "usage", "exit": 2, "error": "there is no command \"statsu\"",
 "why": "the nearest command is \"status\"", "next": "dev-org status"}
{"schema": "dev-org.error.v1", "code": "not_allowed", "exit": 4, "error": "you may not read the transcript of #13",
 "why": "this client's login was taken back", "next": "on the hub: dev-org login laptop"}
{"schema": "dev-org.error.v1", "code": "not_built", "exit": 5, "error": "\"init\" is not built yet",
 "why": "the specification names it; this generation does not have it", "next": "dev-org --help"}
```

Every command that changes something prints a `dev-org.result.v1` like the first object, with the issue objects it shows in `issues`.

**Example CLI-E23.** `show 13 --json`, the twin of the first half of CLI-E4; then `next --json` of CLI-E3, the newest entry of `transcript 13 --json`, and `whoami --json` of CLI-E11. Each is one line, wrapped here. Status: target.
<!-- not run: target example; the product has none of these objects yet -->
```json
{"schema": "dev-org.issue.v1", "project": "example/shop", "read_at": "2026-12-02T08:31:00Z",
 "issue": 13, "title": "Prices show two decimals everywhere", "state": "running",
 "line": "running 9m 58s of 30m, seen 20s ago", "line3": null, "priority": 2, "attempt": 1,
 "since": "2026-12-02T08:21:02Z", "seen_at": "2026-12-02T08:30:40Z", "pr": null,
 "waits_for": [], "reason": null, "needs": null, "task_id": "t-GH-13",
 "rows": {"attempt": {"number": 1, "failed": 0, "limit": 3, "engine": "opencode",
   "model": "deepseek-v4-flash", "node": "local", "ended": null}, "used": null,
  "branch": "devorg/13-two-decimal-prices",
  "commits": {"count": 1, "newest": {"subject": "fix: Format every price with two decimals",
   "files": 4, "at": "2026-12-02T08:27:55Z"}},
  "checks": {"local": null, "pr": null}, "ready": null, "waits": null,
  "latest": {"at": "2026-12-02T08:30:40Z", "word": "edited",
   "text": "shop/templates/cart.html", "claimed": true}}}
{"schema": "dev-org.next.v1", "project": "example/shop", "read_at": "2026-12-02T08:31:00Z",
 "pick": 17, "why": "the only ready issue (priority 3)", "when": "at the next look, within 60s",
 "by_cause": {"in_flight": [12, 13], "waiting": [14], "needs_you": [15, 16], "epic": [10]}}
{"schema": "dev-org.transcript-entry.v1", "issue": 13, "attempt": 1,
 "at": "2026-12-02T08:30:40Z", "kind": "does", "text": "edit shop/templates/cart.html"}
{"schema": "dev-org.whoami.v1", "project": "example/shop", "who": "operator", "where": "hub",
 "known_by": "you run dev-org as the operator's user", "may": ["look", "steer", "decide"]}
```

Every read object also carries `sources`, as in CLI-E21; it is left out here. `show` adds `rows`, the rows of CLI-R22 that the issue object lacks. `used` is `null` until an attempt has ended; then it holds what the engine reported, in the fields the log page gives the end of an attempt. `dev-org.doctor.v1` holds `checked_at`, `missing`, `notes` and `rows`, each row with `name`, `state` and `found`. The log page owns `dev-org.event.v1`, which `log` prints.

Stable: the schema names, the field names shown, the state words, the four kinds of "needs you", the values of `code` and `reason`, and the exit codes. Free to change: the order of fields, and every word of the human view, together with its example. Programs read `--json` and never that text.

## Today

| This page requires | Generation 1 does |
|---|---|
| One overview, also printed by `dev-org` alone | No such command. The operator combines `tmux`, `follow`, `work --dry-run` and the board in a browser. |
| Only live work is listed as running | `tmux` lists every attempt in its record as running, test data included. |
| The issue number as the first argument | `--issue 17` on `deliver`, `--task t-GH-17` on seven commands; only `ready-check` takes the plain number. |
| Identity is never typed | Four typed options on `session` and `steer`, marked verified by the code. |
| Results on stdout, the rest on stderr | Nearly every line on stdout. |
| Six exit codes with one meaning each | 0 also for "could not read", "not sent" and "not built". |
| A read time and a 40-column form in every view | No view says when its data was read. No narrow form; a `follow` row read from the log is 111 columns or more. |
| State as a word and a mark, local time with the zone | No marks; colour codes even in a file; `NO_COLOR` ignored. `follow` prints UTC with no zone. |
| `next` gives the reason and accounts for every open issue | `work --dry-run` names one issue and gives no reason. |
| `deliver` answers within five seconds | Silent until the delivery ends: up to 30 minutes of engine time, then the checks and the push. |
| `stop 13` ends one attempt; `stop` stops the loop at once | Nothing ends one delivery. `interrupt` asks the loop to stop at its next boundary, and says "requested" whether or not a loop runs. |
| A loop that died is named as lost | Nothing tells a loop that died from one that was stopped; a script outside the product starts a missing loop. |
| What an attempt used, as the engine reported it | Cost is not recorded. |
| `flow` in six rows, with a median lead time from picked to merged | Two lines, with a mean lead time in seconds and a summed CI time. |
| `--json` on every command, with named shapes | `flow` and `ready-check` only, in two shapes. |
| Help in one fixed form, with examples that work | `--help` still lists the commands flat, but each `--help` adds a fixed block (purpose, examples, options, exit codes, see also) from `dev_org.entries.commands.help`, and `init` is marked `(not built yet)`. The full grouped listing of CLI-E12 is not there yet. |
| `doctor`, `whoami`, `--version` | `dev-org --version` prints the version; `whoami` does not exist. |

## Decisions

> **Open decision OD-CLI-1.** What `dev-org` prints with no command.
> Default: the status overview. Alternative: the help text; today it prints one line of advice.
> Depends on it: CLI-R2, CLI-E12.

> **Settled decision OD-CLI-2.** Whether the daily commands are renamed now.
> Settled by the owner on 4 December 2026: the default.
> Default: rename now, and keep each old name as an alias for one generation.
> Alternative: keep today's names and change only what they print and return.
> Depends on it: CLI-R33, CLI-E12, and the command names on every page.

> **Open decision OD-CLI-3.** The width of the narrow form.
> Default: 40 columns, chosen automatically below 80.
> Alternative: the width of the operator's own phone terminal, once it is measured.
> Depends on it: CLI-R14, CLI-E2, CLI-E6.

> **Open decision OD-CLI-4.** Which clock people see.
> Default: local time, with the zone named once in each view.
> Alternative: UTC everywhere, as `follow` prints today.
> Depends on it: CLI-R16, and every time in every example.

> **Open decision OD-CLI-5.** Where the operator's identity comes from on the hub.
> Default: whoever runs the program as the operator's user is the operator.
> Alternative: a login on the hub too, given once by `dev-org login`.
> Depends on it: CLI-R3, CLI-E11, CLI-E14.

> **Open decision OD-CLI-6.** When `dev-org deliver` returns.
> Default: when the attempt has started; `--wait` stays until it ends.
> Alternative: stay until the attempt ends, as today, with progress on stderr.
> Depends on it: CLI-R27, CLI-E9.

> **Open decision OD-CLI-7.** Where the lead time of `dev-org flow` starts.
> Default: at `picked`, which the log holds, so `flow` reads the log alone.
> Alternative: when the issue was marked `ready`, as the owner asked; that time
> comes from GitHub, and the story must give it for each issue.
> Depends on it: CLI-R38, CLI-E29, CLI-E30.

## How this page is checked

- **The story is a fixture.** A test loads the reference project through the seams of GEN-R44, which names them. They give the board, and the pull requests with their checks, from folders; a scripted engine; a clock that stands still at 09:31:00 CET; and the folders dev-org reads and writes. A test makes the loop look with `dev-org start --once` (CLI-R39). GEN-R21 says how the suite reaches the program. A named variant is a small change to that fixture.
- **Each `text` example will be run** once the seams exist; until then its marker skips it. The runner that compares belongs to the parent generation, out of the candidate's reach (the generations page). Every line after `$` is run by `bash --noprofile --norc -c`, in order, against one copy of the fixture. Colour is off (`NO_COLOR=1`), and stdout is not a terminal. `COLUMNS` is 80, or 40 when the caption says `40 columns`. The clock reads 09:31:00, or the time the caption names. Output and exit code are compared character for character, and a line `...` accepts any lines.
- **The version is masked.** The program version an example prints, `1.0.0` in the story, is replaced by the version under test before comparing, the way a commit hash is masked. So CLI-E11 holds for every version of every generation.
- **Streams are checked apart.** Expected stderr is every `error:`, `warning:` and `hint:` line, with the `why:` and `next:` lines under an `error:`. Expected stdout is every other line. Each stream is compared in its own order.
- **A client is a second home folder.** CLI-E14 runs with a home folder that holds the token of `laptop`, which the fixture has taken back.
- **Each `json` example is parsed** and compared as data: every field shown must be there with that value. Each object is also checked against the schema file of its name.
- **Width is tested apart.** Every view is run with a title of 200 characters and a question of 500. No line may pass the limit, no command line may be cut, and the question must come out whole.
- **A phone is simulated.** CLI-E2 and CLI-E6 are printed into a real terminal of 40 by 30, read back and compared, to prove that nothing wraps by accident.
- **Every read command meets every empty answer.** Nothing there, source down and not allowed must give exit codes 0, 3 and 4.
- **Rules with no line to compare** get a test named by the rule. Stdin is closed and no command hangs (CLI-R4). `NO_COLOR` is set and no colour code is printed (CLI-R15). `dev-org` alone prints what `dev-org status` prints (CLI-R2). Each old name gives the result of the new one, plus its one warning (CLI-R33). Any text that is one pair of angle brackets is refused with exit code 2 by `say` and `answer` (CLI-R1). An item that waits on the operator is still there after the clock moves a day on (CLI-R12). Every command a view, a `next:` line or a NEEDS YOU item suggests is run with its placeholder filled in, and must not exit 2 (CLI-R44). Each long-running command gets a Ctrl-C and must exit 130 with no traceback (CLI-R42).
- **The built example.** CLI-E15 is fenced `console`, so the repository's documentation test runs it as it stands.
- **No test touches the operator's files.** A test fails if anything under `~/.config/dev-org` or `~/.local/state/dev-org` changed while it ran.
- **The gap is counted.** The examples here with `Status: target` are the measured distance to the product: 29 of 30 today.
