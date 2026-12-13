# tmux

tmux is where the operator watches dev-org work, at a desk or in a 40-column
terminal on a phone. This page fixes what dev-org puts there, row by row, and
what it may do to the operator's tmux. It is for the operator, who looks for
ten seconds, and for the agent that builds the views and their tests.

## In short

- One tmux session, `devorg`, holds all of dev-org: the overview in window 0, the log in window 1, and one window for each delivery.
- The status line starts with how many things need you, after any alarm, then shows every window with the mark of its state.
- A delivery window answers in three fixed places: what it is and how it stands (rows 1 and 2), and whether it needs you (the last bar).
- What the engine reported (`seen`) and what dev-org checked itself (`checked`) are two rows from two sources.
- Every view says when it last read the log. A broken or stuck view says so, and never shows a blank.
- A window is only a view. Closing it, or losing tmux, never stops work, and every fact is also in `dev-org status` and `dev-org log`.
- dev-org touches only what it created and marked `@devorg`, and it installs no key bindings.

## What the operator sees

All examples show the reference story at 09:31:00 CET, unless the caption
names a variant or another time. A pane is shown as `tmux capture-pane -p`
returns it, without trailing blank rows. A row `...` stands for rows left out.
Colour is left out: every state is a mark and a word first. A line that starts
with `$` is typed, and `[exit N]` is the exit code. A line that starts with
`error:`, and the indented lines under it, go to stderr.

### One session and its windows

**Example TMUX-E1.** The windows of `devorg` at 09:31, with the state each one carries. Status: target.
<!-- not run: target example; the product does not create these windows yet -->
```text
$ tmux list-windows -t '=devorg' -F '#I #W|#{@devorg_state}|#{@waiting}'
0 status|ok|
1 loop|running|
12 12|checking|
13 13|running|
15 15|needs you|box
16 16|partial|box
```

How to read it:

- `devorg` is dev-org's only session. Windows 0 and 1, the overview and the log, are always there. Every other window is one delivery, named and numbered by its issue: #13 is window 13.
- State is a tmux option, never part of the name. `box` marks the two windows that wait on you: #15 asks a question, and #16 must be split.
- #11 has no window: it merged at 09:20 and was cleaned up. #14 and #17 have none, because no attempt has started on them.

### The status line

**Example TMUX-E2.** The status line on a phone, 40 columns, in window 13. Status: target.
<!-- not run: target example; the product draws no status line yet -->
```text
2 need you status loop 12◷ [13●] 15? 16◐
```

**Example TMUX-E3.** The same status line at 80 columns. Status: target.
<!-- not run: target example; the product draws no status line yet -->
```text
2 need you status loop 12◷ [13●] 15? 16◐                                  devorg
```

How to read them:

- The left part is line 1 of `dev-org status`, word for word, and it is never cut. An alarm stands in front of the count, as it does there: `LOG DOWN: at least 2 need you`. When the alarm leaves no room for the whole list, the list keeps only the windows that wait on you (TMUX-E22).
- Each window shows its name and the mark of its state: `12◷` is checking and `13●` running. `?` and `◐` wait on you, and there are two of them.
- Brackets mark the window you are in, and from 80 columns the session name stands at the right. Colour only adds: each mark takes the colour of its state.

### Window 0: the overview

**Example TMUX-E4.** Window 0 on a phone, 40 columns by 21 rows: the pane and the status line. Status: target.
<!-- not run: target example; the product has no overview window yet -->
```text
2 need you
example/shop, read 09:31:00 CET
loop running; board, log, engine ok

RUNNING 1 of 2
CHECKING 1
NEXT 1 ready, 1 waiting
TODAY 1 merged, 0 failed, 0 partial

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
2 need you [status] loop 12◷ 13● 15? 16◐
```

These are the words of `dev-org status` (CLI-E2), drawn again in place every 5
seconds; the seconds in the read time show a stuck view. CLI-E2 has 30 rows
and the pane 20, so the four blocks above NEEDS YOU keep only their heading
and count. What needs you is never shortened.

### Window 1: the log

**Example TMUX-E5.** Window 1 at 80 columns: the last nine rows of its pane. Status: target.
<!-- not run: target example; the product has no window for the log yet -->
```text
09:20:40  #12  PR opened      #22; waits for checks; no model runs
09:21:00  #13  picked         Prices show two decimals everywhere
                              why: priority 2, ready, depends on nothing open
09:21:02  #13  started        attempt 1: opencode, deepseek-v4-flash, local
09:22:00       idle           no other issue is ready
09:22:10  #13  edited         6 edits in 4 files, last at 09:27:31 (claimed)
09:27:55  #13  committed      fix: Format every price with two… (4 files)
09:30:40  #13  edited         shop/templates/cart.html (claimed)
now 09:31:00, 2 need you
```

This is `dev-org log --follow` over the whole log, as LOG-E3 and LOG-R19 show
it; the log page owns these lines, the live line at the bottom included. It is
the one window that scrolls. The loop does not run in it (OD-TMUX-5), so
closing it stops nothing.

### A delivery window

**Example TMUX-E6.** Delivery #13 running, on a phone: 40 columns by 20 rows, the pane and the status line. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
● #13 running                since 09:21
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, ends by 09:51
opencode, deepseek-v4-flash, local
seen    09:30 edited …/cart.html
checked 09:27 fix: Format every price w…
next    engine turn, then local checks
-- log ok, read 09:31:00 CET -----------
09:21:00 picked
  Prices show two decimals everywhere
09:21:02 started
  attempt 1: opencode, deepseek-v4-flas…
09:22:10 edited
  6 edits in 4 files, last at… (claimed)
09:27:55 committed
  fix: Format every price with two deci…
09:30:40 edited
  shop/templates/cart.html (claimed)
-- #13 needs nothing from you ----------
2 need you status loop 12◷ [13●] 15? 16◐
```

How to read it:

- In ten seconds: row 1, row 2 and the last bar of the pane. #13 is running since 09:21, it is about prices, and it needs nothing from you.
- Rows 3 and 4 say who works, how many attempts failed, and when the attempt runs out of time at the latest. `next` is what dev-org does next by itself.
- `seen` is the newest thing the engine reported; dev-org has not checked it. `checked` is the newest thing dev-org checked itself: the commit is on the branch. At 40 columns the word `committed` is left out, because the commit subject says it.
- The truth bar under the header says when the log was read. Below it are #13's own log rows, newest last; at 40 columns each takes two rows, the time and the word, then the text. Nothing on this screen scrolls.

**Example TMUX-E7.** The same window at 80 columns by 19 rows, the pane alone. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
● #13 running                                                        since 09:21
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, ends by 09:51
opencode, deepseek-v4-flash, local
seen    09:30 edited shop/templates/cart.html
checked 09:27 committed fix: Format every price with two decimals (4 files)
next    engine turn, then local checks
-- log ok, read 09:31:00 CET ---------------------------------------------------
09:21:00 picked        Prices show two decimals everywhere
09:21:02 started       attempt 1: opencode, deepseek-v4-flash, local
09:22:10 edited        6 edits in 4 files, last at 09:27:31 (claimed)
09:27:55 committed     fix: Format every price with two decimals (4 files)
09:30:40 edited        shop/templates/cart.html (claimed)





-- #13 needs nothing from you --------------------------------------------------
```

**Example TMUX-E8.** The transcript pane, 39 columns by 19 rows, at the right of TMUX-E7 on a client of 120 columns by 20 rows: its first three rows and its last. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
● #13 Prices show two decimals everywh…
example/shop, read 09:31:00 CET
attempt 1, as the engine tells it
...
09:30 does  edit …/templates/cart.html
```

The left pane stays exactly 80 columns and shows TMUX-E7. The second shows
what `dev-org transcript 13` prints at its width (CLI-E7), drawn again every 5
seconds, with seconds in its read time. A phone gets no second pane: there
`dev-org transcript 13` prints the transcript, and `dev-org say 13` speaks to
the delivery. That is the cost of OD-TMUX-2 and OD-TMUX-7.

## Rules

Today: generation 1 lays the session `devorg` beside its older sessions, one
for each delivery. Where a rule gives no "Today:" of its own, the table under
"Today" says what it does instead.

### One session, one window per delivery

**TMUX-R1** `target` While the loop runs and a tmux server is up, one session
named `devorg` must exist on it. Only `dev-org start`, `deliver` and `attach`
may start a tmux server, and they create the session. See TMUX-E1.
Today: `dev-org start` and `deliver` lay the session `devorg` and a window
for the issue, and they do so only when the operator has asked and the
`devorg` session is still open (TMUX-R32). Each delivery still gets a
session of its own as well, `devorg-t-GH-13`.

**TMUX-R32** `target` dev-org lays out tmux only when the operator asks. No delivery, loop or start opens a tmux session or window, and no view runs, until the operator runs `dev-org attach` or `dev-org tmux --apply`. Then the rules on this page hold until the operator closes the session `devorg`; after that dev-org again opens nothing. A delivery with no tmux runs the same and writes the same log (TMUX-R28), and `dev-org follow` shows it. The owner asked for this on 13 December 2026: the windows had been of no use, while `follow` was. Today: every delivery opens a session and a window of its own, and on 13 December 38 windows kept views running that used about four processor cores (#769, #770).

**TMUX-R2** `target` Window 0 is `status` and window 1 is `loop`, whatever
`base-index` the operator has set. A delivery window is named by its issue
number and sits at the index of that number. When that index is taken, as for
issue #1, it takes the first free index above 99 and keeps its name. dev-org
sets `renumber-windows off` on its own session, so an index never moves. No
issue ever has two windows, even when two dev-org programs set up tmux at
once. See TMUX-E1.

**TMUX-R3** `target` An issue has a window from its first `delivery.started`
until it is merged and cleaned up, or has ended with nothing left for the
operator. The operator may close it sooner. A closed window comes back when
its state changes, or with `dev-org attach <issue>`. See TMUX-E1 and TMUX-E18.

**TMUX-R31** `target` While dev-org runs a lead session (VOICE-R2), the
session `devorg` has one window for it, named `lead`, at the first free index
above 99. It shows the words the lead session received and its replies, drawn
from the log. Closing the window stops nothing.
Today: no command starts a lead session, so no window shows one.

**TMUX-R32** `target` dev-org lays out tmux only when the operator asks. A
delivery, the loop and `dev-org start` open no tmux session or window and
start no view, unless the operator has run `dev-org attach` or `dev-org tmux
--apply` and the one `devorg` session is still open. Once asked, deliveries
get their windows as before; once the operator closes the `devorg` session,
dev-org opens nothing again. The two ask commands are the only things that
mark the ask. See TMUX-E11.
Today: `dev-org start` and `deliver` lay the session and the issue's window,
and the loop keeps them in order, only while an ask is open — `dev-org`
attach or `dev-org tmux --apply` — with the `devorg` session still dev-org's.

**TMUX-R4** `target` A window's name never changes and never carries state.
State lives in tmux options and in the mark the status line draws. Today: in
`devorg` the name is the issue number alone, but the delivery's older session
still reads `devorg-t-GH-13 [running] starting session`. It is written when the
session is made, and again only by a new attempt or `dev-org tmux --apply`. It
still said so after the delivery had ended without a result. See TMUX-E1.

### The status line and the marks

**TMUX-R5** `target` dev-org draws the status line of its own session. It
holds line 1 of `dev-org status`, never cut, then one space and each window as
its name and mark, one space apart, the current one in brackets. Windows 0 and
1 carry no mark, except on `loop` while a pause needs the operator (reason
`no_credit` or `no_access`): it shows `loop?`. Any other pause shows `loop`
with no mark; the alarm `LOOP PAUSED:` says it. From 80 columns `devorg` stands at the right. When line 1 and
the whole list do not fit the client's width, the list keeps only the windows
that wait on the operator, `loop?` among them. They stay in index order, the
current one in brackets if it is one of them. Only a list that still does not
fit is cut by tmux with `<` or `>`. See TMUX-E2, TMUX-E3, TMUX-E19 and TMUX-E22.

**TMUX-R6** `target` A window that waits on the operator carries
`@devorg_need`, set to the kind of need, and `@waiting`, set to `box`.
`@waiting` is an option an operator's own tmux setup may already read, and
`box` is its value for "a question waits for you" (OD-TMUX-4). The count is
the one in line 1 of `dev-org status`, never a count of windows. Both options
are gone within 5 seconds of the answer. Today: no window is marked. See
TMUX-E1, TMUX-E13 and TMUX-E15.

**TMUX-R7** `target` The view in a window writes that window's options as it
draws, so mark and screen never disagree. dev-org sets options only on its
own session and windows, never a global option or the operator's
configuration, and it installs no key binding. Text from outside dev-org, such
as a title, a question or a commit subject, never becomes part of a tmux
format: every `#` in it is doubled. Its control characters and escape
sequences are drawn as `?`. See TMUX-E1.

**TMUX-R8** `target` Each view writes `@devorg_drawn` on its window whenever
it draws: the real time in whole seconds since 1970, never the fixture's time.
When that is more than 30 seconds behind tmux's own clock, the status line
shows a space and `stale` in place of the window's mark. tmux works this out
itself, so the mark stays honest when no dev-org process is left. When window
0 is stale, the status line starts with `STALE:`. A view that draws but cannot
read the log is not stale: it is broken (TMUX-E16). See TMUX-E9.

**Example TMUX-E9.** The view of #13 has drawn nothing for 30 seconds, seen from window 0, 80 columns. Status: target.
<!-- not run: target example; the product draws no status line yet -->
```text
2 need you [status] loop 12◷ 13 stale 15? 16◐                             devorg
```

**TMUX-R9** `target` A mark and its state word take the colour of the state,
and nothing else is coloured. Colour is off when the loop or `dev-org attach`
runs with `NO_COLOR` set. The status line draws the ASCII form of each mark
for a client without UTF-8 (`#{client_utf8}`). The panes draw the ASCII forms,
and `...` for the cut, when the loop's locale is not UTF-8. Today: only the
printed listing has colour, also under `NO_COLOR`. See TMUX-E2 and TMUX-E21.

### Every view

**TMUX-R10** `target` No row wraps, at any width from 40 columns. A column is
one display cell, and each mark takes one. Text that does not fit is cut at
the right and ends in `…`, with no space before it. A path in the working copy
is cut at the left, at a `/` if it has one, so the file name stays. A branch
name is not a path. `(claimed)` is never cut: the text before it is. Only the sentences of a
needs block wrap. A command is never cut; one wider than the pane gives way to
`dev-org show 13`. Window 1 follows the log page (LOG-R11, LOG-R15). Today: a
log row is at least 111 columns, so it takes 3 rows or more of a 40-column
pane. See TMUX-E6.

**TMUX-R11** `target` A view draws in place. No row scrolls away, and the
scrollback does not grow. No blank screen shows between drawings: a new pane
shows its name and `view starting`, such as `#13 view starting`, until its
first drawing. Only window 1 grows, from the newest `loop started`, up to
tmux's `history-limit`. Today: while the log store could not be read, 367
lines of scrollback built up in about 40 seconds. See TMUX-E6.

**TMUX-R12** `target` A view draws again within 5 seconds of a new event, and
at least every 5 seconds. Its bar under the header, the truth bar, reads
`-- log <state>, read HH:MM:SS <zone> `, filled with `-` to the width. The
state is `ok`; `stale` when the last good read is more than 15 seconds old;
`unreachable` when the last read failed. In window 1 the live line does the
same (LOG-R19). See TMUX-E6 and TMUX-E16.

**TMUX-R13** `target` Window 0 shows what `dev-org status` prints at its width,
with seconds in the read time. When that is taller than the pane, TODAY, NEXT,
CHECKING and RUNNING shrink to their heading, in that order, until it fits.
NEEDS YOU is never shortened. When it alone is taller than the pane, it shows
the needs that fit, oldest first, and its last row reads
`and 3 more: dev-org status`. Window 1 shows `dev-org log --follow`. Today:
neither window exists. See TMUX-E4 and TMUX-E5.

### The delivery window

**TMUX-R14** `target` A delivery window shows its own delivery only: eight
header rows, its log rows, and the needs block, which ends on the pane's last
row. Blank rows fill the space above the needs block. The rows and their order
are the same at every width; only the cut moves. It reads no keys and ignores
Ctrl-c: the operator speaks with `dev-org say 13 "<your words>"` from any shell. Row
1, row 2 and the needs bar answer by themselves what it is, how it stands, and
whether it needs the operator. Today: the view pane follows every delivery.
See TMUX-E6 and TMUX-E7.

Rows that do not fit give way in this order. First the oldest log rows go,
and one row `earlier: dev-org log 13` takes their place; the two rows of an
event in the narrow form go together. Then rows 7, 6, 5, 4,
3 and 8 go. Rows 1 and 2 and the needs bar never give way. A needs block that
is still too tall cuts its sentences, and their last row reads
`more: dev-org show 13`. Its commands are never cut.

**TMUX-R15** `target` The header holds these rows, in this order. What cannot
be read is `unknown`, and a true nothing is `nothing yet`; never a placeholder
or a default. Today: the model row can read `default`. See TMUX-E13 and
TMUX-E16.

| Row | Shows | Comes from | When it is not known |
|---|---|---|---|
| 1 | mark, `#13` and state word from the first column; `since 09:21` ending at the last | the newest event that changed the state, and its time, as `dev-org status` reads them; for quiet, the time of the last sign of life | `#13 view broken`, with no mark, `since` the first failed read |
| 2 | the title | the issue title, as recorded at `delivery.picked` | `title unknown` |
| 3 | `attempt 1, 0 of 3 failed`, the failed attempts counted apart as the vocabulary says, then `, ends by 09:51` while the engine runs as far as the log knows, or `, no model runs` | `delivery.started`, its end time with the minute cut down, and later events | `attempt unknown` |
| 4 | engine, model and node | `delivery.started` | `model unknown`, and so on, in its place |
| 5 | `seen`: time, word and text | the time of the newest sign of life, as the vocabulary defines it; then the word and text of the newest `work.edited` or `session.ended` at or before it: what the engine reported | `nothing yet`, or `unknown since 09:28` |
| 6 | `checked`: time, word and text | the newest `work.committed`, `checks.local`, `branch.pushed`, `pr.opened`, `pr.checks`, `pr.merged` or `issue.closed`: what dev-org checked | `nothing yet`, or `unknown since 09:28` |
| 7 | `next` | the state, as TMUX-R17 says | `unknown since 09:28` |
| 8 | the truth bar | the view's own last good read of the log | never: it is the view's own clock |

**TMUX-R16** `target` `seen` and `checked` come from different events and are
never copied from each other. Each is the newest log line of its kind in the
current attempt: the time as `HH:MM`, the log's word and its text, without
`(claimed)`. The time of `seen` is that of the newest sign of life, as row 5
says, so it agrees with `seen` in `dev-org status` (CLI-R25). A new attempt starts them at `nothing yet`. A delivery window
shows clock times, never ages, so a frozen screen is old but never false.
Another day is named as CLI-R16 says: `since yesterday 16:40`. In the narrow
form, rows 5 and 6 leave out the words `committed`, `engine done` and
`closed`, because their text already says what happened. A log row holds the
time as `HH:MM:SS`, the log's word padded to 13 columns, the width of the
longest word, and the text, one space apart. In the narrow form an event takes
two rows, as LOG-R11 draws them: the time and the word, then the text two
columns in, cut to one row. Detail lines such as `why:` are left out at every
width. The window names the issue, so the row does not. Today: both rows read
the engine's own claim, fixed when the session is made. See TMUX-E6 and
TMUX-E7.

**TMUX-R17** `target` `next` says what dev-org does next by itself. A failed
attempt with no attempt left is shown as needs you, it stopped. After
`dev-org stop`, an attempt already running runs on to its own end, and nothing
merges until the next `dev-org start`; `next` says so. See TMUX-E6, TMUX-E15,
TMUX-E19 and TMUX-E20.

| State | `next` reads |
|---|---|
| running | `engine turn, then local checks`; after `engine done`, `local checks, then push` |
| quiet | `wait for a sign of life` |
| checking | `checks on PR #22, then merge`; for a protected class, `checks on PR #22, then your approval` |
| needs you: a question | `nothing until you answer` |
| needs you: an approval or a split; partial | `nothing until you approve` |
| needs you: it stopped | `nothing until you deliver it again` |
| failed, with attempts left | `attempt 2 follows, 1 of 3 failed` |
| waiting on the paused loop | `attempt 2 when the loop resumes` |
| waiting on another issue | `attempt 2 when #12 merges` |
| done | `nothing: the delivery has ended` |
| running, after the loop stopped | `runs on after the stop; no merge` |
| checking, after the loop stopped | `no merge until dev-org start` |

**TMUX-R18** `target` The needs block comes last. Its bar is one of the four
below, filled with `-` to the width. Under it stand the question or the reason
in full sentences, and a blank row when commands follow. Each command stands
alone on its row, two columns in, under a line that says what it is for; one
line may serve two commands. A running, checking or done delivery has nothing
under its bar. See TMUX-E13, TMUX-E14 and TMUX-E20.

| When | The bar |
|---|---|
| the delivery needs the operator | `-- #15 needs you: ` and `a question`, `an approval`, `a split` or `it stopped` |
| it waits on the paused loop | `-- the loop needs you: it is paused` |
| the view cannot read the log | `-- the view cannot read the log` |
| otherwise | `-- #13 needs nothing from you` |

**TMUX-R19** `target` A failed attempt shows why in its needs block, and what
follows in `next`. An attempt ended by a fault of the work, such as failed
checks, shows `failed` until the next attempt starts. One ended by a cause
outside the work, such as a paused loop, shows `waiting`, and `next` names
what it waits for. A refusal before any engine runs opens no window; windows 0
and 1 show it. Today: tmux shows the reason for neither. See TMUX-E10 and
TMUX-E15.

**Example TMUX-E10.** Variant `checks-red` at 09:29:00: window 12 after attempt 1 failed, 40 columns by 19 rows. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
✗ #12 failed                 since 09:28
An empty cart says so instead of showin…
attempt 1, 1 of 3 failed, no model runs
...
checked 09:28 CHECKS FAILED PR #22: 1 t…
next    attempt 2 follows, 1 of 3 failed
...
-- #12 needs nothing from you ----------
Attempt 1 failed: checks failed on PR
#22: 1 test failed
(test_empty_cart_message).
```

**TMUX-R20** `target` A window of 120 columns or more gets a second pane at the
right, with the transcript (OD-TMUX-7). The left pane stays exactly 80
columns. From 80 to 119 columns the view draws 80 and leaves the rest empty.
Below 120 the second pane closes within 5 seconds. When clients, the
terminals attached to tmux, differ in width, the window follows the one used
last (`window-size latest`). Today: every window is split in two side by
side, whatever its width; at the 80 columns a new session gets, the panes are
40 and 39 columns. See TMUX-E8.

### How to move

Every key here is tmux's own default; dev-org adds none. The prefix is
`Ctrl-b` unless you changed it.

| You want to | Type | Whose |
|---|---|---|
| go to dev-org from anywhere | `dev-org attach` | dev-org |
| go to one delivery | `dev-org attach 13`; inside the session also `prefix '` then `13`, except for an issue such as #1 whose index is taken | dev-org; tmux |
| see the overview or the log | `prefix 0`, `prefix 1` | tmux |
| go to the next or the previous window | `prefix n`, `prefix p` | tmux |
| pick from the list | `prefix w`; each row shows the pane title | tmux |
| see only what needs you | your own key for a filter on `@waiting`, if you have one; else `prefix :` then `choose-tree -Zw -f '#{@waiting}'` | yours, or tmux |
| look without going there | `dev-org show 13`, `dev-org log 13` | dev-org |
| type a command | `prefix c` opens a shell in a new window that dev-org never touches; or `prefix d`, and type it where you are | tmux |
| leave without stopping work | `prefix d` | tmux |
| close a window you do not want | `prefix &`; the work goes on | tmux |
| stop one delivery | `dev-org stop 13`; closing its window does not stop it | dev-org |

**TMUX-R21** `target` `dev-org attach [<issue>]` first puts the session in
order: it creates what is missing and starts dead views. Inside tmux it
switches the calling client; outside it attaches. With an issue it shows that
window. For an issue with no window it opens one, which stays until the
operator closes it, or as TMUX-R3 says while the issue is in flight. No other
client is ever moved. Today: there is no such command. See TMUX-E18 and
TMUX-E11.

### Life cycle

**TMUX-R22** `target` Each row below must show in tmux within the time given,
counted from the event's time in the log. A row with no event counts from the
moment of the change. See TMUX-E1, TMUX-E9, TMUX-E16 and TMUX-E17.

| Event | What happens in tmux | Within |
|---|---|---|
| The loop starts (`loop.started`) | A session that carries `@devorg` is reused as it is. A new one gets windows 0 and 1, and a window for each issue in flight or waiting on the operator. | 2 s |
| An issue is picked or refused (`delivery.picked`, `delivery.refused`) | Window 1 shows the line. No window opens. | 5 s |
| An attempt starts (`delivery.started`) | The issue's window opens in the background, or goes on with `attempt 2, 1 of 3 failed`. No client is moved. | 2 s |
| Anything else happens to it | Its header and log rows are drawn again in place. | 5 s |
| It needs you (`operator.asked`) | Its mark in the list, `@devorg_need` and `@waiting` set, the count up, the needs block filled. The answer undoes it all. | 5 s |
| The loop pauses (`loop.paused`) | When the pause needs the operator (reason `no_credit` or `no_access`), window 1's mark is `?` and it carries `@waiting`. Any other pause leaves its mark empty, and sets no `@waiting`. The status line starts with `LOOP PAUSED:`. | 5 s |
| It merges and is cleaned up (`cleanup.done`) | Its window closes. | 5 s |
| You close a window | The work goes on. The window comes back when its state changes, or with `dev-org attach`. | - |
| The whole session `devorg` is closed while the tmux server is up | The work goes on. While the loop runs, the session comes back at once as a new one: windows 0 and 1, and a window for each issue in flight or waiting on the operator, as when the loop starts. No client is moved. | 5 s |
| A view process dies | The last screen stays, with `VIEW STOPPED` on its last row. While the loop runs, the view starts again. | 10 s |
| A view cannot read the log | Row 1 reads `view broken`. The status line starts with `LOG DOWN:`. | 5 s |
| A view hangs | The list shows `stale` for that window. | 30 s |
| The loop stops (`loop.stopped`) | The session and its windows stay. The status line starts with `loop stopped:`. An attempt already running runs on, and its `next` row says so (TMUX-R17). | 5 s |
| The loop's process is gone, and nobody asked it to stop | Window 1's `@devorg_state` is `lost`. The status line starts with `LOOP LOST:`. The windows stay, and their views go on drawing from the log. | 10 s |
| The tmux server is gone, or tmux is not installed | Deliveries run unchanged. Nothing is shown until `dev-org attach` or the next `dev-org start`. | - |

**TMUX-R23** `target` While the loop runs and a tmux server is up, the loop
puts the session in order at least every 5 seconds. It never starts a tmux
server by itself. A window the operator closed comes back only for a reason:
its state changed, or `dev-org attach` asked for it. A whole session that was
closed comes back at once, as TMUX-R22 says. Today: tmux is set up and kept
in order only when the operator has asked — `dev-org attach` or
`dev-org tmux --apply` — and the `devorg` session is still open (TMUX-R32). See TMUX-E18.

**TMUX-R24** `target` The start or end of one delivery never changes another
delivery's window. Today: each start removes every other `devorg-` session,
also one a client is attached to, and a test pins this. See TMUX-E1.

### Ownership

**TMUX-R25** `target` dev-org changes, moves and closes only what carries
`@devorg`. It never stops the tmux server or closes a session; it closes only
single windows of its own. A session named `devorg` without the mark is the
operator's. Then `dev-org attach` says so and exits with code 4, the loop runs
without tmux, and `dev-org doctor` says why on its `tmux` row. Today: the
prefix `devorg-` is the only mark. `dev-org tmux --apply` removes every
`devorg-` session when its record of deliveries is empty or missing. See
TMUX-E11.

**Example TMUX-E11.** `dev-org attach` where it cannot go: first on a machine without tmux, then beside the operator's own session named `devorg`; every line goes to stderr. Status: target.
<!-- not run: target example; the command does not exist yet -->
```text
$ dev-org attach
error: tmux is not installed on this machine
  why:  dev-org draws its views in tmux 3.2 or newer, and finds none
  next: dev-org status
[exit 3]
$ dev-org attach
error: a tmux session named devorg exists, and dev-org did not make it
  why:  dev-org changes only what carries its mark @devorg
  next: tmux rename-session -t '=devorg' mine
[exit 4]
```

**TMUX-R26** `target` Every tmux target is exact. A session is named as
`=devorg`. A window is found by `@devorg_view` and, for a delivery,
`@devorg_issue`. It is addressed by its window id, never by its name or its
position. Today: a session is looked up by prefix, so `devorg-t-GH-1` finds
`devorg-t-GH-13`, whose window is then renamed. See TMUX-E1.

**TMUX-R27** `target` A test talks only to a tmux server it started itself,
and names that server's socket with `-S` in every call. First it removes
`TMUX` and `TMUX_PANE` from its environment, because tmux takes its socket
from `TMUX` before `TMUX_TMPDIR`. A tmux call from a test without `-S`, or
with `TMUX` set, fails before it is sent. Today: the tests fake tmux, and the
one test that runs real tmux commands sets its own `TMUX_TMPDIR`. See TMUX-E1
and TMUX-E11.

### Without tmux

**TMUX-R28** `target` tmux is never needed. A delivery runs the same with tmux
and without it, and every fact a window shows is also in `dev-org status`,
`dev-org show`, `dev-org log` and `dev-org transcript`. dev-org needs tmux 3.2
or newer, and treats an older one as missing. See TMUX-E11.

**TMUX-R29** `built` When tmux refuses to create a delivery's session or its
second pane, dev-org reports it and the delivery goes on. Proven by
`tests/test_tmux_sessions.py::test_a_creation_failure_is_surfaced_never_raised`
and `tests/test_tmux_sessions.py::test_a_split_failure_is_surfaced_never_raised`.

**TMUX-R30** `target` Every other refusal from tmux is reported the same way,
and a missing tmux is reported once, never as an error that stops anything.
Today: a refused rename or removal passes in silence, a delivery skips a
missing tmux without a word, and `dev-org tmux --apply` without tmux ends in
a Python error. See TMUX-E11.

## When things go wrong

**Example TMUX-E12.** Variant `empty`: the status line on a phone, 40 columns, in window 0. Status: target.
<!-- not run: target example; the product draws no status line yet -->
```text
0 need you [status] loop
```

`0 need you` is a true zero: the log and the board were read. Window 0 shows
CLI-E16, and window 1 shows `loop started` and one folded `idle` line (LOG-E9).

**Example TMUX-E13.** Delivery #15 needs you: window 15 on a phone, 40 columns by 19 rows. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
? #15 needs you              since 08:50
Choose between card and invoice at chec…
attempt 1, 0 of 3 failed, no model runs
opencode, deepseek-v4-flash, local
seen    08:50 turn ended after 18m 50s:…
checked nothing yet
next    nothing until you answer
-- log ok, read 09:31:00 CET -----------
earlier: dev-org log 15

-- #15 needs you: a question -----------
Which payment provider should invoices
use: the card provider's own invoice
product, or a separate one?

answer with
  dev-org answer 15 "<your answer>"
read what led to it
  dev-org transcript 15
```

The window is marked three ways: `15?` in the list, `@waiting` set to `box`,
and the last bar. The question stands in full, and each command alone on its
row, ready to copy into a shell (`prefix c`); the log rows give way to it. `no model runs`: nothing costs
money while it waits for you.

**Example TMUX-E14.** Variant `quiet` at 09:41: window 13 on a phone, 40 columns by 19 rows. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
‖ #13 quiet                  since 09:30
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, ends by 09:51
opencode, deepseek-v4-flash, local
seen    09:30 edited …/cart.html
checked 09:27 fix: Format every price w…
next    wait for a sign of life
-- log ok, read 09:41:00 CET -----------
earlier: dev-org log 13
09:27:55 committed
  fix: Format every price with two deci…
09:30:40 edited
  shop/templates/cart.html (claimed)
09:40:40 QUIET
  no sign of life for 10m 00s; the engi…
-- #13 needs nothing from you ----------
look, speak to it, or wait
  dev-org transcript 13
  dev-org say 13 "<your words>"
```

Last seen at 09:30, found quiet at 09:40, out of time at 09:51 at the latest.
Row 1 dates quiet from the last sign of life, as every view does. Quiet is not
"needs you": the list shows `13‖`, and no `@waiting` is set.

**Example TMUX-E15.** Variant `no-credit` at 09:34: window 13 on a phone, 40 columns by 19 rows. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
… #13 waiting                since 09:33
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, no model runs
opencode, deepseek-v4-flash, local
seen    09:33 turn ended after 12m 08s:…
checked 09:27 fix: Format every price w…
next    attempt 2 when the loop resumes
-- log ok, read 09:34:00 CET -----------
earlier: dev-org log 13
09:33:10 engine done
  turn ended after 12m 08s: no credit;…
09:33:10 stopped
  attempt 1 after 12m 08s: no credit at…
-- the loop needs you: it is paused ----
The model provider has no credit left.
#13 keeps its work and waits.

add credit at the provider, then:
  dev-org start
```

Attempt 1 stopped through no fault of its own, so #13 waits, as in CLI-E20
and LOG-E11. Its last bar points at what does need you: the paused loop. So
window 1 carries the `?` and `@waiting`, and at 80 columns the status line
reads `LOOP PAUSED: 3 need you status loop? 12◷ [13…] 15? 16◐`. At 40 columns
it is TMUX-E22.

**Example TMUX-E16.** Variant `log-down`: the view of #13 is broken and the delivery is not, 40 columns by 19 rows. Status: target.
<!-- not run: target example; today the panes discard their errors -->
```text
#13 view broken              since 09:28
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, ends by 09:51
opencode, deepseek-v4-flash, local
seen    unknown since 09:28
checked unknown since 09:28
next    unknown since 09:28
-- log unreachable, read 09:27:58 CET --
earlier: dev-org log 13
09:27:55 committed
  fix: Format every price with two deci…

-- the view cannot read the log --------
The log store has refused the connection
since 09:28. Only this view is affected:
the delivery does not run through it.

find the cause
  dev-org doctor
```

Row 1 has no mark, and `@devorg_state` is `unknown`. Rows 3 and 4 were read
before 09:28 and still hold: no event ended the attempt, and its latest end
cannot move. What may have changed since reads `unknown`. The view tries
again every 5 seconds. `@waiting` stays as it was on every window, and the
status line starts with `LOG DOWN: at least 2 need you` (CLI-E18).

**Example TMUX-E17.** The view process of window 13 has died at 09:31: the last row of its pane, 40 columns. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
VIEW STOPPED 09:31. dev-org attach 13
```

The rows above it keep the last drawing. While the loop runs, the view starts
again within 10 seconds; otherwise `dev-org attach 13` starts it.

**Example TMUX-E18.** A delivery that has ended: after `dev-org attach 11` at 09:31, window 11 on a phone, 40 columns by 19 rows. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
✓ #11 done                   since 09:20
The cart total includes shipping
attempt 1, 0 of 3 failed, no model runs
opencode, deepseek-v4-flash, local
seen    09:10 turn ended after 10m 43s;…
checked 09:20 done in 19m 57s, 1 attemp…
next    nothing: the delivery has ended
-- log ok, read 09:31:00 CET -----------
earlier: dev-org log 11
09:19:30 checks passed
  PR #21: 6 of 6, in 7m 42s
09:20:02 merged
  PR #21 by dev-org
09:20:02 closed
  done in 19m 57s, 1 attempt; the board…
09:20:03 cleaned up
  working copy, local branch, the branc…

-- #11 needs nothing from you ----------
```

`seen` and `checked` tell the story: the engine said it was done at 09:10, and
dev-org had proven the result by 09:20. `dev-org attach 11` drew the window
again from the log after its clean-up, and it stays until you close it.

**Example TMUX-E19.** Variant `loop-stopped`: the status line in window 0, 80 columns. Status: target.
<!-- not run: target example; the product draws no status line yet -->
```text
loop stopped: 2 need you [status] loop 12◷ 13● 15? 16◐                    devorg
```

A stopped loop is no alarm and puts no mark on `loop`: line 1 says it in small
letters, as in CLI-E19. The loop stopped at 09:26:10, when the operator asked.
#13 was running then, so it runs on after the stop and keeps its `●`; its
window's `next` row reads `runs on after the stop; no merge` (TMUX-R17).

**Example TMUX-E20.** Delivery #16 must be split: window 16 on a phone, 40 columns by 19 rows. Status: target.
<!-- not run: target example; the product does not draw this yet -->
```text
◐ #16 partial      since yesterday 16:40
Orders can be exported as a spreadsheet
attempt 1, 0 of 3 failed, no model runs
...
next    nothing until you approve
-- log ok, read 09:31:00 CET -----------
...
-- #16 needs you: a split --------------
Out of time with 2 of 4 criteria met
(claimed). Proposed: #16 keeps criteria
1 and 2, and a new issue takes 3 and 4.

read the proposed split
  dev-org show 16
then say yes
  dev-org approve 16
```

The proposal is read first, with `dev-org show 16` (CLI-E5), and then
approved. Window 0 lists #16 with the same two commands, as CLI-E2 does.

**Example TMUX-E21.** The story's status line in window 13, on a client without UTF-8, 40 columns. Status: target.
<!-- not run: target example; the product draws no status line yet -->
```text
2 need you status loop 12~ [13*] 15? 16%
```

Without UTF-8 each mark takes its ASCII form, and the line keeps its width.

**Example TMUX-E22.** Variant `no-credit` at 09:34: the status line on a phone, 40 columns, in window 13. Status: target.
<!-- not run: target example; the product draws no status line yet -->
```text
LOOP PAUSED: 3 need you loop? 15? 16◐
```

With the alarm, line 1 and the whole list would take 54 columns, so the list
keeps only the three windows that wait on you (TMUX-R5). Line 1 is whole, and
each of its three needs has its window in view. Window 13 waits on the loop,
not on you, so it leaves the list; its own row 1 says where you are.

## For programs

A program never reads the drawn rows. It reads the tmux options below, as
TMUX-E1 does, or the `--json` of `status`, `show` and `log`.
`tmux list-windows -a -f '#{@devorg}'` finds every window dev-org owns.

| Option | Set on | Value | Meaning |
|---|---|---|---|
| `@devorg` | the session and every window | `1` | dev-org made it; the number is the version of this table |
| `@devorg_head` | the session | `2 need you` | line 1 of `dev-org status`, the left part of the status line |
| `@devorg_view` | every window | `status`, `loop` or `delivery` | what the window shows |
| `@devorg_issue` | a delivery window | `13` | the issue, digits only |
| `@devorg_state` | every window | a state word; for `loop`: `running`, `paused`, `stopped` or `lost`; for `status`: the worst of the log, the board and the engine, `ok`, `stale` or `unreachable` | the state now; `unknown` when the view cannot read |
| `@devorg_mark` | every window | the mark of that state | empty when the state is unknown, and on windows 0 and 1, except on `loop` while it is paused: `?` when the pause needs the operator |
| `@devorg_need` | a window that waits on the operator | `question`, `approval`, `split` or `stopped` | the kind of need; unset otherwise |
| `@devorg_read` | every window | `2026-12-02T08:31:00Z` | the view's last good read, in UTC |
| `@devorg_drawn` | every window | `1796200260` | the real time of the view's last drawing, in seconds since 1970; only for the `stale` mark |
| `@waiting` | a window that waits on the operator | `box` | the operator's own option (OD-TMUX-4) |
| pane title | every pane dev-org starts | row 1 of its view and the title, at most 80 columns: `● #13 running, Prices show two decimals everywhere` | what `prefix w` shows beside the name |

Exit codes of `dev-org attach`, in the meanings of CLI-R6:

| Code | When |
|---|---|
| 0 | It attached, or switched the client |
| 1 | The issue is not on the board, or there is no terminal to attach |
| 2 | The argument is not an issue number |
| 3 | tmux is not installed, or is older than 3.2 |
| 4 | A session named `devorg` exists without `@devorg` |

Stable: the session and window names, the indexes, the options and their
values, the labels `seen`, `checked` and `next`, and these exit codes. A
change to the options raises the number in `@devorg`. A drawn row changes only
together with its example here. Free to change: tmux commands, formats,
colours, window ids, and the rhythm within the 5 seconds.

## Today

Generation 1, as seen on the evening of 3 December 2026. The first two rows
were corrected on 11 December 2026.

| This page requires | Generation 1 does |
|---|---|
| One session `devorg`, with a window per delivery | `dev-org start` and `deliver` lay `devorg` and a window for the issue, which opens a plain shell. Beside it, each delivery still gets a session of its own, `devorg-t-GH-13`, made at 80 by 24 and split in two side by side |
| Windows for the overview and the log | Window 0 shows the overview and window 1 follows the log. The loop itself runs in no terminal |
| The issue number as the name, state in options | The name is `devorg-t-GH-13 [running] starting session`, 41 characters, written when the session is made; it said so after the delivery had ended without a result |
| A window shows its own delivery, under a header that never moves | The view pane follows every delivery. Its 7-line banner is printed once and scrolls away; while the log store could not be read, 367 lines of scrollback built up in about 40 seconds |
| `seen` and `checked` from different events, kept current; `unknown` when unknown | `action` and `verified` both read the engine's own claim, fixed when the session is made. The model can read `default` |
| No wrapped row at 40 columns | A log row is at least 111 columns, so it takes 3 rows or more |
| Ended work is not shown as running | `dev-org tmux` listed every attempt as `[running]`: 30 rows, later 51, while one or none ran, some issues three times, test data among them |
| A broken view says so | Both panes throw their errors away. After its delivery ended, the second pane was blank or said "no engine session recorded" |
| A mark, a word and `@waiting` in tmux | No colour, mark or option inside tmux. Only the printed listing is coloured, and its rows of both colours read `[running]` |
| `dev-org attach`, and windows that stay | No command to move. Each delivery start removes every other `devorg-` session, also one a client is attached to |
| Exact targets, only what carries `@devorg`, screens proven on a real tmux | Sessions are looked up by prefix. `dev-org tmux --apply` with no record of deliveries removes every `devorg-` session. Tests fake tmux and none reads a screen |
| `dev-org status` lists, `dev-org attach` creates | `dev-org tmux` lists, and `dev-org tmux --apply` creates the sessions; CLI-R33 keeps both as old names |

## Decisions

> **Open decision OD-TMUX-1.** One session with a window per delivery, or one
> session per delivery. Default: one session `devorg`, so one status line shows
> everything. Alternative: one session per delivery, as today.
> Depends on it: TMUX-R1, TMUX-R2, TMUX-R5, TMUX-E1, TMUX-E2.

> **Settled decision OD-TMUX-2.** dev-org's own view, or the engine's own screen.
> Settled by the owner on 4 December 2026: the default.
> The owner asked that sessions that matter run in tmux, where the voice
> bridge can see them and talk to them. Today's engine cannot: it talks to
> dev-org through its standard input and output, so it cannot also own a tmux
> pane. Default: dev-org's view, drawn from the log; the operator speaks to a
> delivery with `dev-org say` from any shell. Under the default the voice
> bridge's own session tools never see a delivery: the voice reaches one only
> through dev-org's plug-in, and speaking to it by voice works only once
> the bridge marks which calls come from the voice (OD-VOICE-6). Alternative: an
> engine that runs in the window, with its own screen and typed input. That
> needs a new way for dev-org to talk to the engine.
> Depends on it: TMUX-R14 to TMUX-R20, TMUX-E6.

> **Open decision OD-TMUX-3.** How long an ended window stays. Default: a merged
> delivery's window closes at its clean-up, as DEL-E1 shows. Alternative: it
> stays 10 minutes, so a glance at the phone shows `✓`.
> Depends on it: TMUX-R3, TMUX-R22, TMUX-E1, TMUX-E18.

> **Open decision OD-TMUX-4.** Using the operator's own option `@waiting`.
> Default: set it to `box` where something needs you, so the operator's own
> filter and colours find dev-org too. Alternative: set only `@devorg_need`.
> Depends on it: TMUX-R6, TMUX-E1, TMUX-E13.

> **Open decision OD-TMUX-5.** Whether the loop runs inside its tmux window.
> Default: no; window 1 is a view of the log, so closing it stops nothing.
> Alternative: the loop runs in window 1, and closing it stops the loop.
> Depends on it: TMUX-R13, TMUX-R22, TMUX-E5.

> **Open decision OD-TMUX-6.** Who draws the status line of `devorg`. Default:
> dev-org, in its own session only, so the line can be tested; there it
> replaces the operator's own status line. Alternative: dev-org sets options,
> and the operator's own format draws them, as outside practice favours.
> Depends on it: TMUX-R5, TMUX-R8, TMUX-E2, TMUX-E3, TMUX-E9.

> **Open decision OD-TMUX-7.** Whether a delivery window shows the transcript
> beside its view. Default: from 120 columns, a second pane with the
> transcript; below 120 columns, none. Alternative: never a second pane; the
> transcript is `dev-org transcript 13`.
> Depends on it: TMUX-R20, TMUX-E8.

## How this page is checked

Every example is a test, read from this page by its identifier; a `target`
example is expected to fail until the product meets it. A test that only
checks which tmux commands were sent cannot make an example `built`.

1. **The fixture.** The story's events in order, up to the time in the caption, plus the change of the named variant. What dev-org reads and prints uses the fixture's clock, in CET; tmux and `@devorg_drawn` use the real clock. For TMUX-E16 the fixture clock stands at 09:27:58 for one good read; then the log is cut off and the clock moves to 09:31:00. GEN-R44 names the parts a test may replace, the clock among them.
2. **A real tmux.** A server on its own socket, given with `-S` and a path in a new, empty folder, and started with `-f /dev/null`. `TMUX` and `TMUX_PANE` are removed from the environment, and the locale is UTF-8. The server also holds a session `mine` that dev-org did not make.
3. **A pane.** The window gets the caption's size; a 40 by 20 client gives a pane of 40 by 19. The test plays the events, waits until `@devorg_drawn` has changed twice after the last event, and runs `capture-pane -p`. It compares row by row, after removing trailing spaces and the blank rows at the end. A row `...` accepts any rows. `capture-pane -pJ` must give the same rows, which proves that nothing wrapped.
4. **A status line or a whole screen.** A client of the caption's size runs inside a pane of a second private server. That pane is captured, so the status line is compared too. This holds for TMUX-E2, E3, E4, E6, E9, E12, E19, E21 and E22. TMUX-E21 runs its client with a locale that is not UTF-8.
5. **Lists and commands.** TMUX-E1 runs its tmux command. TMUX-E11 runs with tmux off the path, then beside a session `devorg` the test made without `@devorg`. It compares the text, the stream and the exit code.
6. **The life cycle.** Each row of the table under TMUX-R22 is a test: play the event, or make the change, such as `kill-session -t '=devorg'` or killing the loop's own process, then look until the result shows, and fail when the time is used up. The view is stopped, killed, and cut off from the log: the screens must be TMUX-E9, TMUX-E17 and TMUX-E16.
7. **Ownership, and life without tmux.** After every test the session `mine` is unchanged, the server is the same process, and no test sent `kill-server`. The story is also played without tmux: the log must hold the same events.
