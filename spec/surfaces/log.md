# The log

The log is the one ordered record of everything the organization did: every pick, start, commit, check, merge, question and pause. The operator reads it with `dev-org log`, in a terminal, in a tmux pane, or on a phone for ten seconds. Status, tmux, voice and the board display are built from the same record. This page is for the operator who reads the lines, and for the agent who builds and tests them.

## In short

- One record in one order. Every view reads it, and nothing keeps a second account of what happened.
- One line, one fact: time, issue, a word from the list of events, then the text.
- Every start gets an end that says how it went. The log never says "delivered": it says `PR opened`, then `merged` and `closed`.
- It never says more than it knows. What only the engine said ends in `(claimed)`, also the time, tokens and money it says it used.
- Silence is written down. An idle loop says why nothing starts, and a silent delivery gets a `QUIET` line.
- A log that cannot be read says so and exits with code 3. It never looks empty.
- It fits 80 columns, or 40 on a phone. Times are local on screen and UTC in the record, and `--json` gives programs the same events.

## What the operator sees

All examples use the reference story: the shop `example/shop` on Wednesday 2 December 2026, read at 09:31:00 CET unless the caption says otherwise. A line that starts with `$` is what the operator types. A line `...` stands for lines left out. `[exit N]` under the output is the exit code; without it the code is 0. A line that starts with `error:` or `hint:`, and the indented lines under an `error:` line, go to stderr. Everything else goes to stdout.

**Example LOG-E1.** The delivery of #11 from picked to merged, closed and cleaned up, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log 11
✓ #11 The cart total includes shipping
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:00:05  #11  picked         The cart total includes shipping
                              why: priority 1, ready, depends on nothing open
09:00:07  #11  started        attempt 1: opencode, deepseek-v4-flash, local
09:01:30  #11  edited         4 edits in 3 files, last at 09:06:20 (claimed)
09:06:40  #11  committed      feat: Add shipping to the cart total (3 files)
09:08:30  #11  edited         tests/test_cart.py (claimed)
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

- Line 1 is the issue as `dev-org show 11` names it; `✓` means done. Line 2 says where and when the log was read, and in which zone.
- Each line is one fact in four columns: time, issue, a word from a closed list, the text. The word column alone tells the story.
- `(claimed)` marks what only the engine said. dev-org checked every other line itself: the commit is on the branch, the checks ran, GitHub merged.
- A step that took time says how long on the line that ends it. `closed` sums the delivery up, and `cleaned up` is the last line: nothing of #11 is left open.
- `used:` is what the engine reported it used: engine time, tokens and money. Only the engine says so, so it is `(claimed)` (LOG-R23).
- Four edits in a row became one `edited` line, with the time of the last one.

**Example LOG-E2.** The same delivery on a phone, 40 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log 11
✓ #11 The cart total includes shipping
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:00:05  #11  picked
  The cart total includes shipping
  why: priority 1, ready, depends on
  nothing open
09:00:07  #11  started
  attempt 1: opencode,
  deepseek-v4-flash, local
09:01:30  #11  edited
  4 edits in 3 files, last at 09:06:20
  (claimed)
09:06:40  #11  committed
  feat: Add shipping to the… (3 files)
09:08:30  #11  edited
  tests/test_cart.py (claimed)
09:10:15  #11  committed
  test: Cover a cart that… (1 file)
09:10:50  #11  engine done
  turn ended after 10m 43s; 2 commits
09:11:30  #11  checks passed
  local checks, in 38s
09:11:45  #11  pushed
  devorg/11-cart-total-shipping
09:11:48  #11  PR opened
  #21; waits for checks; no model runs
09:19:30  #11  checks passed
  PR #21: 6 of 6, in 7m 42s
09:20:02  #11  merged
  PR #21 by dev-org
  rule: checks green, complete, not
  protected
09:20:02  #11  closed
  done in 19m 57s, 1 attempt; the board
  shows done
  used: 10m 43s, 41k tokens, USD 0.12
  (claimed)
09:20:03  #11  cleaned up
  working copy, local branch, the branch
  on GitHub, tmux window 11
```

How to read it:

- The first line of each event holds time, issue and word, at the same places as at 80 columns. The text follows below, two columns in.
- A title or a commit subject that does not fit is cut after a whole word, with `…`. Any other text wraps. Nothing else is left out: it is the same view.

**Example LOG-E3.** The whole morning: #11, #12 and #13 interleaved, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log --since 09:00
2 need you
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:00:00       loop started   version 1.0.0; looks every 60s, up to 2 at once
09:00:05  #11  picked         The cart total includes shipping
                              why: priority 1, ready, depends on nothing open
09:00:07  #11  started        attempt 1: opencode, deepseek-v4-flash, local
09:01:05       idle           #12 and #13 wait: they share files with #11
09:01:30  #11  edited         4 edits in 3 files, last at 09:06:20 (claimed)
09:06:40  #11  committed      feat: Add shipping to the cart total (3 files)
09:08:30  #11  edited         tests/test_cart.py (claimed)
09:10:15  #11  committed      test: Cover a cart that qualifies for… (1 file)
09:10:50  #11  engine done    turn ended after 10m 43s; 2 commits
09:11:30  #11  checks passed  local checks, in 38s
09:11:45  #11  pushed         devorg/11-cart-total-shipping
09:11:48  #11  PR opened      #21; waits for checks; no model runs
09:12:05  #12  picked         An empty cart says so instead of showing a blank…
                              why: priority 1, ready, depends on nothing open
09:12:07  #12  started        attempt 1: opencode, deepseek-v4-flash, local
09:13:05       idle           #13 waits: it shares files with #12
09:13:20  #12  edited         4 edits in 2 files, last at 09:18:00 (claimed)
09:19:30  #11  checks passed  PR #21: 6 of 6, in 7m 42s
09:19:40  #12  committed      fix: Show a message when the cart is… (2 files)
09:20:02  #11  merged         PR #21 by dev-org
                              rule: checks green, complete, not protected
09:20:02  #11  closed         done in 19m 57s, 1 attempt; the board shows done
                              used: 10m 43s, 41k tokens, USD 0.12 (claimed)
09:20:03  #11  cleaned up     working copy, local branch, the branch on GitHub,
                              tmux window 11
09:20:03  #12  engine done    turn ended after 7m 56s; 1 commit
09:20:35  #12  checks passed  local checks, in 30s
09:20:37  #12  pushed         devorg/12-empty-cart-message
                              rebased: the main branch moved at 09:20:02
09:20:40  #12  PR opened      #22; waits for checks; no model runs
09:21:00  #13  picked         Prices show two decimals everywhere
                              why: priority 2, ready, depends on nothing open
09:21:02  #13  started        attempt 1: opencode, deepseek-v4-flash, local
09:22:00       idle           no other issue is ready
09:22:10  #13  edited         6 edits in 4 files, last at 09:27:31 (claimed)
09:27:55  #13  committed      fix: Format every price with two… (4 files)
09:30:40  #13  edited         shop/templates/cart.html (claimed)
hint: 2 need you; dev-org status lists them
```

How to read it:

- Line 1 is the first line of `dev-org status`: two things wait on the operator. Both were asked before 09:00, so their lines are not in view, and the hint on stderr says where they are listed.
- The issue column tells interleaved lines apart. Each issue's title stands on its `picked` line, and the loop's own lines leave the column empty.
- `idle` is the loop saying why nothing more starts. #11, #12 and #13 all expect `shop/templates/cart.html`. A delivery holds its files only while it runs; once its pull request is open it is checking and holds nothing (DEL-R15). So #12 starts after #11's `PR opened`, and #13 after #12's.
- At 09:22:00 no other issue is ready: #17 is marked ready only at 09:30:20 (the board page), and the next look picks it.
- #12 and #13 have no end yet. #12 is checking and #13 is running, and nothing claims more than that.

**Example LOG-E4.** `dev-org log 13 --follow` while #13 runs, the screen at 09:31:00, 40 columns. Status: target.
<!-- not run: target example; a view that keeps reading never ends -->
```text
$ dev-org log 13 --follow
● #13 Prices show two decimals everywhe…
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:21:00  #13  picked
  Prices show two decimals everywhere
  why: priority 2, ready, depends on
  nothing open
09:21:02  #13  started
  attempt 1: opencode,
  deepseek-v4-flash, local
09:22:10  #13  edited
  6 edits in 4 files, last at 09:27:31
  (claimed)
09:27:55  #13  committed
  fix: Format every price… (4 files)
09:30:40  #13  edited
  shop/templates/cart.html (claimed)
now 09:31:00, 2 need you
```

How to read it:

- Line 1 is printed once, cut as the overview cuts it. The last line is the live line. It is rewritten in place at least every 5 seconds, says what waits on the operator now, and never scrolls.
- A line is added only for a new fact. A new edit by #13 rewrites its `edited` event above, which may then take one more line. Ctrl-C ends the view, never the work.

## Rules

### One record

**LOG-R1** `target` The log is the only record of what dev-org did. Status, tmux, voice and the board display must take every fact about what happened from it, and keep no account of their own. Today: a database table, a file and a script's own text file each hold a part, and the views disagree. Checked by the property that line 1 of a whole-log view equals line 1 of `dev-org status`.

**LOG-R2** `target` One record shape. Every event, whatever part of dev-org writes it, must reach the store as one `dev-org.event.v1` record with every field of the field table under "For programs". The store is the log: the database that holds every event. While it cannot be written, the writer keeps each event on the hub, in the same shape, in `~/.local/state/dev-org/log/kept.jsonl`. When the store answers, the kept events are written in order before anything new, and the file is emptied (OD-DEL-1). See LOG-E17. The record's shape is checked by `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_record_carries_every_field_of_the_page_table`.
Today: the loop's events reach the store only when `reconstruct` runs. On 10 December the store held none of about 74,000 live events (#619).

**LOG-R32** `built` Each event is written whole or not at all, so a writer that is killed leaves no half line. The store appends each record in one whole `write` and, before appending, heals a torn tail a previous kill left (a partial line with no trailing newline), so the trace always ends with a whole, parseable line. A reader that meets such a last line — one that cannot be read where the file does not end in a newline — skips it with one `warning:` and reads the rest; a corrupt line anywhere else is still an error. The loop round never stops on a torn tail, and the next start and its journaling go on normally. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_writer_appends_each_line_in_one_write`, `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_reader_skips_a_torn_tail_and_reads_the_rest`, `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_corrupt_line_in_the_middle_is_still_an_error`, `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_writer_heals_a_torn_tail_so_the_trace_ends_with_a_whole_line`, `src/dev_org/core/observe/log/log/tests/test_log.py::test_log_warns_once_when_the_trace_ends_in_a_torn_line` and `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_loop_starts_and_journals_on_a_trace_with_a_torn_tail`.

**LOG-R3** `built` The envelope is fixed: every event is one `dev-org.event.v1` record, with its ids, its times and its cause, as the field table under "For programs" gives them. Every event name has the form `<area>.<what happened>`, in lower case, such as `loop.started` or `pr.merged`. The list of events is open in this generation, because this generation explores. The first table below lists the events the code writes. The second lists events that are wanted, with their meaning and fields, and not built yet. Code may write an event outside both tables only when the code marks it provisional. A test fails when the code writes an event that is neither listed nor provisional. It also fails when the first table and the code disagree, or when the code writes an event of the second table. At the freeze of the generation, each provisional event is either listed or removed. The list lives here, on this page; the code reads a file generated from the first table. Where the list lives is a first guess this page owns. `dev-org log` prints an event it does not know with the word `unknown event` and the name as the text, such as `unknown event  task.handover`, and never drops the record. See LOG-E1 and LOG-E18. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_the_catalogue_on_the_page_and_the_generated_file_agree`.
Today: the code marks no event provisional, and its writer refuses every name outside the first table.

**LOG-R33** `target` Every reader that builds a view from the log skips an event it does not know: `status`, `tmux`, the voice tools and `follow`. It never fails or stops on such an event, and draws no state from it. The line view of `dev-org log` still shows it as `unknown event` (LOG-R3), so nothing is hidden. A field or a code a reader does not know is skipped the same way (LOG-R22).
Today: a line with no type is read as `task.progress`, and no test gives each reader an event it does not know.

On a phone, read the Word and Text columns; the rest is for builders.

| Event | Word | Basis | Required fields in `payload` | Text, then detail lines |
|---|---|---|---|---|
| `loop.started` | `loop started` | checked | `version`, `interval_s`, `running_at_once`, `attempt_minutes`, `attempts`, `started_by` | `version <v>; looks every <n>s, up to <k> at once`, then `; started again by dev-org` after a loss |
| `loop.idle` | `idle` | checked | `reason`, `waiting`, `held_by`, `running`, `repeat` | the reason's words |
| `loop.paused` | `LOOP PAUSED` | checked | `reason`, `resumes` | the reason's words, `; nothing new starts`, and `; green pull requests still merge` unless GitHub is the cause |
| `loop.resumed` | `loop resumed` | checked | `paused_s`, `by` | `after <duration>: ` and what ended the pause, such as `the operator started the loop` |
| `loop.stopped` | `loop stopped` | checked | `reason`, `ran_s`, `last_event_at`, `runs_on` | the reason's words, then `; ran <duration>` when it is known; `then: #13 runs on after the stop` for each attempt that runs on |
| `loop.cycle_failed` | `look failed` | checked | `stage`, `error`, `in_a_row`, `pause_s` | A look of the loop failed, and the loop goes on to its pause: the stage's words, `: ` and the error; `then: next look in <duration>`. The first failure keeps the ordinary pause, each further one in a row doubles it, up to 10 minutes (issue #827) |
| `loop.unhealthy` | `loop unhealthy` | checked | `in_a_row`, `since_at` | Many looks in a row failed, 30 today, and the loop still goes on: `<n> looks in a row failed since HH:MM; the loop goes on looking`. It is written once per run of failures, for the watch and the supervisor to see (issue #827) |
| `delivery.picked` | `picked` | checked | `title`, `priority`, `reason` | the title; `why:` the reason's words |
| `delivery.refused` | `refused` | checked | `reason`, `detail` | the reason's words |
| `delivery.started` | `started` | checked | `engine`, `model`, `node`, `branch`, `of`, `failures`, `ends_by`, `kept`, `engine_session` | `attempt <n>: <engine>, <model>, <node>`; `kept:` when it continues from kept work. `<model>` is the model the attempt runs with, from the project settings or the operator's `--model`, never the engine's own default (DEL-R41). `engine_session` is the id the engine gave its session, so `say` and `transcript` find it (DEL-R44) |
| `work.edited` | `edited` | claimed | `files` | the path, or `<k> files` when one edit touches several; a fold as LOG-R17 says |
| `work.committed` | `committed` | checked | `commit`, `subject`, `files_changed`, `by` | the subject and ` (<n> files)`; a commit dev-org made for the engine: ` (<n> files, by dev-org)` |
| `session.ended` | `engine done` | checked; `used` claimed | `duration_s`, `stop_reason`, `ended_by`, `commits`, `used` | `turn ended after <duration>`, or `ended by dev-org after <duration>` when dev-org ended it; then `: ` and the stop reason unless the turn simply finished; then `; <n> commits` |
| `session.usage` | `usage` | checked; model, provider and the token/request-id fields claimed | `model`, `provider`, `tokens_in`, `tokens_out`, `tokens_per_s`, `latency_ms`, `request_id` | `<provider> <model>: <tokens> in, <tokens> out at <speed>; <latency>`; what dev-org could not learn reads `unknown` (LOG-R24) |
| `session.engine_error` | `engine error` | checked; `error` claimed | `model`, `provider`, `kind`, `status`, `error`, `gave_up` | A model call that failed (LOG-R25): `<provider> <model>: ` and the kind's words, then `, <status>` when the provider gave one; `then: retried`, or `then: the attempt ends` when `gave_up` is true |
| `checks.local` | `checks passed`, `CHECKS FAILED` | checked | `outcome`, `duration_s`, `command`, `failed` | `local checks, in <duration>`; failed: `local checks: <n> test failed (<first>), in <duration>`; out of time: `local checks did not end within <limit>` |
| `branch.pushed` | `pushed` | checked | `branch`, `commit`, `rebased_at` | the branch; `rebased:` when the main branch had moved |
| `pr.opened` | `PR opened` | checked | `pr`, `url`, `draft`, `labels` | `#<pr>; waits for checks; no model runs`; a draft: `#<pr>, a draft, labelled <labels>` |
| `delivery.work` | `work` | checked | `pr`, `commits`, `files_changed`, `lines_added`, `lines_removed` | How much work the delivery did, as dev-org read it from GitHub after `PR opened` (LOG-R27): `<n> commits, <k> files, +<a> -<r> lines on PR #<pr>`; a figure GitHub did not give reads `commits unknown`, `files unknown` or `lines unknown`, and when it gave none: `size unknown on PR #<pr>` |
| `pr.checks` | `checks passed`, `CHECKS FAILED` | checked | `pr`, `outcome`, `passed`, `total`, `duration_s`, `failed`, `commit` | `PR #<pr>: <passed> of <total>, in <duration>`; failed: `PR #<pr>: <n> test failed (<first>), in <duration>`; out of time: `PR #<pr>: the checks did not end within <limit>` |
| `pr.merged` | `merged` | checked | `pr`, `merge_commit`, `by`, `rule`, `approved_by` | `PR #<pr> by <by>`, where `operator` reads `the operator`; `rule:` the rule's words; `approved by:` who approved, as the merged comment names it (GIT-R23) |
| `pr.blocked` | `merge blocked` | checked | `pr`, `reason`, `detail` | `PR #<pr> ` and the reason's words |
| `issue.closed` | `closed` | checked; `used` claimed | `pr`, `duration_s`, `attempts`, `commits`, `board_state`, `used` | `done in <duration>, <n> attempt; the board shows <state>`; `used:` for every attempt together (LOG-R23) |
| `delivery.finished` | `PARTIAL`, `FAILED`, `stopped` | checked; `criteria` and `used` claimed | `outcome`, `reason`, `duration_s`, `used`, `kept`, `next`, and for `PARTIAL` `criteria` | `attempt <n> after <duration>: ` and the reason's words; `used:` for this attempt (LOG-R23); `kept:` on a `stopped` end that keeps anything; `then:` the words of `next` |
| `delivery.quiet` | `QUIET` | checked | `silent_s`, `last_sign_at`, `engine_alive`, `ends_by` | `no sign of life for <duration>; ` and `the engine still runs`, `the engine process has ended` or `unknown whether the engine runs`; `then: the attempt ends by <time>` |
| `operator.asked` | `NEEDS YOU` | checked | `kind`, `asks`, `read_first`, `answer_with` | `<kind>: ` and what is asked, a question in quotation marks; `next:` the command of `read_first` when there is one, then `next:` the command of `answer_with` |
| `operator.answered` | `answered` | checked | `asked_event`, `kind`, `text`, `by` | `the operator approved <what>`, `the operator ran <command>`, or `the operator answered: ` and the words in quotation marks |
| `operator.said` | `said` | checked | `text`, `session` | the words in quotation marks |
| `source.lost` | `LOG DOWN` | checked | `source`, `error` | `cannot reach the log store: <error>`; `then: events are kept on the hub` |
| `source.back` | `log back` | checked | `source`, `down_s`, `kept_events` | `after <duration>; <n> kept events written in order` |
| `cleanup.done` | `cleaned up` | checked | `removed`, `left_alone`, `created_by` | what was removed; `left alone:` what dev-org could not prove its own |
| `board.repaired` | `card repaired` | checked | `cause`, `was`, `now` | `the card moved from <was> to <now>: `, `the card was added in <now>: ` or `the card left <was>: `, then the cause's words |
| `issue.edited` | `issue edited` | checked | `change`, `by`, `next` | the words of each change, then `, by the operator` or `, by someone else`; `then:` the words of `next` |
| `inbox.decided` | `accepted`, `turned down` | checked | `decision`, `decided_by` | the decision's word, `accepted` or `turned down`, then `, by ` and who decided |

The events below are wanted, and the code does not write them yet. Each row gives the meaning, the fields and the text, so the code that writes one adds nothing new to decide. When the code writes one, its row moves to the table above. A row whose event is already above names only the fields it adds. `loop.stopped` is today's `loop.stopping`.

| Not built yet | Word | Basis | Fields in `payload` | Meaning, then the text |
|---|---|---|---|---|
| `session.ended` | `engine done` | checked | adds `retries` | How many failed calls a retry made good in the turn: `; <n> retries` after the commits, left out when it is 0 |
| `loop.parked` | `parked` | checked | `reasons`, `attempts` | The loop leaves the issue alone until it starts again, because a retry would fail the same way: `parked after <n> attempts: ` and the reasons' words |
| `loop.engine_unhealthy` | `engine unhealthy` | checked | `engine`, `in_a_row`, `resumes_at` | Deliveries on one engine failed in a row, so nothing new starts: `<engine>: <n> deliveries in a row failed; nothing new starts`; `then: starts again when a test call passes, or at HH:MM` |
| `loop.stopped` | `loop stopped` | checked | adds `requested_by` | Who asked for the stop (LOG-R26): after the reason's words, `, asked by ` and who |

| Field | Type, codes and their words |
|---|---|
| `retries`, `in_a_row`, `attempts` | integer; `null` when the engine did not give it |
| `status` | string or `null`: the provider's status code, such as `400` |
| `gave_up` | boolean: true when this failure ends the attempt |
| `kind` | `invalid_request`: `the request was refused as invalid`. `rate_limited`: `too many requests`. `server_error`: `the provider failed`. `timeout`: `no answer in time`. `connection`: `the provider cannot be reached`. `engine_failed`: `the engine call failed`, when the error names none of the others. |
| `stage` | `fetch`: `reading the board`. `pick`: `choosing an issue`. `lane_end`: `ending a delivery`. |
| `reasons` | list of codes: those of `delivery.finished` `reason`, and `message_table`: `the commit messages fail the message table`, `verify_failed`: `the work could not be verified`, `already_started`: `another worker had started it` |
| `engine` | the engine's name, as on `started` |
| `requested_by` | `{"by": <who>, "pid": <n>, "command": <program>, "at": <UTC time>}`, or `null` when the request names no author. `by` is `operator`, `test` or the program's name. On the line `operator` reads `the operator`, `test` reads `a test`, and `null` reads `someone unknown` |

The issue and the attempt number sit on the record itself, outside `payload`. A counted word follows its number: `1 attempt`, `2 attempts`. A list joins with `, ` and puts `and` before the last item, and one item takes the singular: `#13 waits: it shares files with #12`. The codes below are stable; their words are the text on the line. The codes of `delivery.refused` and `delivery.finished` are listed here, with their words; the delivery page says when each one applies. A code with no words here is printed as the code itself, and the catalogue test fails. BOARD-R21 writes `card repaired` for each card it repairs, with the card's issue in the issue column: `the card moved from Done to Checking: it was dragged by hand`. The board page says when `issue edited` is written: dev-org notices, at a look, that someone changed an issue whose delivery is in flight. Neither event carries an attempt number, so neither is a sign of life.

| Field | Codes and their words |
|---|---|
| `loop.idle` `reason` | `nothing_ready`: `no issue is ready`, or `no other issue is ready` while a delivery runs. `files_overlap`: `#12 and #13 wait: they share files with #11`. `at_limit`: `2 of 2 deliveries are running`. `paused`: `paused: ` and the pause's words. |
| `loop.paused` `reason` | `no_credit`: `no credit at the model provider`. `no_access`: `the model provider refuses the key`. `model_unknown`: `the model provider does not know the model`. `provider_limit`: `the model provider's limit is reached`. `github_unreachable`: `GitHub cannot be reached`. `look_failed`: `a look at the board failed`, then `: ` and the fault's words. |
| `loop.stopped` `reason` | `operator`: `the operator asked`, written at the moment the operator asks. `lost`: `ended without a stop request; last event HH:MM:SS`, written by the next start. |
| `delivery.picked` `reason` | `highest_priority`: `priority <p>, ready, depends on nothing open`. `operator`: `the operator asked for it`. |
| `delivery.refused` `reason` | `not_ready`: `it is not a slice marked ready`. `depends_on_open_issue`: `it depends on #12, which is still open`. `files_overlap`: `it shares files with #13, which runs`. `in_flight`: `a delivery of #13 is already in flight`. `at_limit`: `2 of 2 deliveries are running`. `loop_paused`: `the loop is paused`. `not_set_up`: `a check of dev-org doctor fails`. `done`: `the issue is closed`. `needs_operator`: `it waits for the operator`. `untrusted_text`: `someone other than the operator marked it ready or changed its text`. `node_unreachable`: `the node rented-1 does not answer`. |
| `delivery.finished` `reason` | `PARTIAL`: `out_of_time`: `out of time, 2 of 4 criteria met`. `FAILED`: `no_change`: `the engine changed nothing`. `engine_died`: `the engine process ended`. `local_checks_failed`: `local checks failed`. `pr_checks_failed`: `checks failed on PR #22`. `conflict`: `the branch conflicts with the main branch`. `stopped`: `no_credit`: `no credit at the model provider`. `no_access`, `model_unknown`, `provider_limit`: the words of `loop.paused`. `question`: `it asked the operator`. `pr_closed`: `PR #22 was closed without a merge`. `loop_ended`: `the loop went down`. `stopped_by_operator`: `stopped by the operator`. `ready_removed`: `ready was taken off the issue`. `issue_closed`: `the issue was closed`. |
| `session.ended` `stop_reason` | `finished`: no words. `question`: `a question`. `out_of_time`: `out of time`, as in `ended by dev-org after 30m 00s: out of time; 2 commits`. `no_credit`: `no credit`. `no_access`: `the model provider refuses the key`. `provider_limit`: `the model provider's limit is reached`. `stopped_by_operator`: `stopped by the operator`, as in `ended by dev-org after 9m 58s: stopped by the operator; 1 commit`. `ready_removed`: `ready was taken off`, as in `ended by dev-org after 9m 58s: ready was taken off; 1 commit`. `issue_closed`: `the issue was closed`. |
| `pr.merged` `rule` | `green_complete_unprotected`: `checks green, complete, not protected`. `operator_approved`: `approved by the operator (protected: <class>)`. `by_hand`: `none; the operator merged by hand`. `status_only`: `checks green, complete; only statuses in the specification changed`. |
| `pr.blocked` `reason` | `conflict`: `conflicts with the main branch in <n> file`. `protected`: `changes a protected class: <class>`. |
| `operator.asked` `kind` | `question`: answered with `dev-org answer`, as `dev-org answer 15 "<your answer>"`. `approval`: answered with `dev-org approve`. `split`: `read_first` is `dev-org show 16` and `answer_with` is `dev-org approve 16`, so the line has two `next:` lines. `stopped`: answered by the command on the `next:` line; a delivery the operator stopped reads `stopped: stopped by you at 09:31`, then `next: dev-org deliver 13`. |
| `board.repaired` `cause` | `missing`: `it was missing`. `dragged`: `it was dragged by hand`. `behind`: `it was behind the issue`. `closed_without_merge`: `the issue was closed without a merge`. |
| `issue.edited` `change` | `text`: `its text changed`. `title`: `its title changed`. `ready_removed`: `ready was taken off`. `closed`: `it was closed`. The `next` words: `attempt 1 goes on with the text it started with`, or, after `ready_removed` or `closed`, `attempt 1 ends; its work stays on its branch`. |

Every `payload` field has one type:

| Field | Type and values |
|---|---|
| `version`, `title`, `subject`, `branch`, `url`, `asks`, `answer_with`, `text`, `command`, `error`, `session` | string, whole and uncut |
| `resumes`, `next`, `read_first` | string or `null`: the command that ends a pause; the words of `then:`; the command whose output the operator reads before answering, `null` when there is none |
| `approved_by` | string or `null`: who approved a merge, in the words of the merged comment's `Approved by:` line, such as `no approval needed` or `the operator, by merging it`; `null` on a merge recorded before issue #5960 |
| `interval_s`, `running_at_once`, `attempt_minutes`, `attempts`, `of`, `failures`, `priority`, `pr`, `passed`, `total`, `files_changed`, `commits`, `kept_events` | integer; `of` is the limit on failed attempts, 3; `failures` is how many attempts of the delivery ended `FAILED` and count against that limit when this one starts (DEL-R14), so attempt 2 after a `stopped` attempt 1 has `failures` 0 |
| `lines_added`, `lines_removed` | integer or `null`; `null` when GitHub did not give it, as for `commits` and `files_changed` of `delivery.work` |
| every name that ends in `_s` | integer, whole seconds |
| every name that ends in `_at`, and `ends_by` | UTC time, `YYYY-MM-DDTHH:MM:SSZ` |
| `started_by`, `by`, `ended_by` | `operator` or `dev-org`; `ended_by` may be `engine`. `by` of `pr.merged` is `dev-org`, also when the operator approved, and `operator` only for a merge by hand. `by` of `issue.edited` is `operator` or `other`; an edit dev-org made itself is never an `issue.edited` |
| `reason`, `kind`, `rule`, `stop_reason`, `outcome`, `cause` | a code above; `outcome` is `passed` or `failed` for checks, and `partial`, `failed` or `stopped` for an attempt |
| `change` | list of codes above, in the order of the table |
| `was`, `now` | a column of the board, or `null` when the card was missing or has left the board |
| `used` | `{"engine_s": <n>, "tokens": <n>, "money": {"amount": "<decimal>", "currency": "<code>"}}`, as the engine reported it; a part it did not report is `null`; always named in `claimed` |
| `model`, `provider` | string: the model the delivery ran with and the provider that served it |
| `request_id` | string or `null`: the provider's per-request id, `null` when the provider sent none |
| `engine_session` | string or `null`: the id the engine gave its session, never empty and never one dev-org made up; `null` when the engine gave none (BOX-R6) |
| `tokens_in`, `tokens_out`, `tokens_per_s`, `latency_ms` | integer or `null`: tokens the request sent and received, tokens per second dev-org measured, and the call's latency in milliseconds; `null` when not measured (LOG-R24) |
| `waiting`, `held_by`, `running`, `runs_on` | list of issue numbers, `[]` when none |
| `repeat`, `draft`, `engine_alive` | boolean; `repeat` is true for the 10-minute repeat; the other two are `null` when unknown |
| `files`, `failed`, `labels` | list of strings: paths from the top of the repository; failed tests, the first failure first; label names |
| `commit`, `merge_commit` | 40 hex digits; `merge_commit` is the newest commit the merge put on the main branch, so after a rebase merge it is the last rebased commit (OD-GIT-1) |
| `kept` | `{"commits": <n>, "uncommitted_files": <n>}`, or `null` when nothing is kept |
| `criteria` | `{"met": <n>, "of": <n>}`, always named in `claimed` |
| `board_state` | a state word of the vocabulary |
| `detail` | the values the reason's words fill in, such as `{"files": 1}` or `{"class": "secrets"}` |
| `removed`, `left_alone` | list of `{"kind": <kind>, "name": <name>}`; the kinds are `worktree`, `local_branch`, `remote_branch`, `tmux_window` and `engine_process` |
| `created_by` | the mark that proved it dev-org's own, such as `@devorg` |
| `asked_event` | the `event_id` of the `NEEDS YOU` it answers |
| `source` | always `log` in this generation; another source that is lost pauses the loop |

**LOG-R4** `built` The log has one order, and it only grows. The store numbers each event as it arrives (`seq`), and every view shows the oldest first and the newest last, in `seq` order. A line whose time is earlier than the line above stays in that order, and the day line is repeated when its date differs. No event is ever changed or removed, and history is never cut to save space. A correction is a new event. Today: the database table refuses a delete, which `src/dev_org/foundation/state/tests/test_pg_store.py::test_events_cannot_be_deleted` checks, but the file beside it can be rewritten. See LOG-E3. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_the_store_numbers_each_event_as_it_arrives_and_reads_oldest_first`.

**LOG-R29** `target` The log store is backed up on a schedule, and each backup is kept for a stated time. A restore checks the backup before it removes anything. A test restores a backup into an empty store and finds every event, in `seq` order.
Today: a backup and restore library exists and is tested, but no command or schedule runs it.

### Truth

**LOG-R5** `target` Every start has an end, and the end says how it went. A start without an end is never shown as finished, and never as running for ever. An attempt's end also closes an open `QUIET`, and `loop stopped` closes an open `LOOP PAUSED`. The loop is stopped from the moment the operator asks, so `loop stopped` is written then, not when the process exits. An attempt already running runs on to its own end, and its lines follow `loop stopped` (LOG-E14). When the loop or the hub went down, the next start writes the missing ends, with the cause (DEL-E15). Today: an attempt's return is written as `loop.delivered`, and a crash as `loop.failed`, but no view reads either as an end. No event ends an engine session. The overview, `dev-org tmux`, listed 30 to 59 deliveries as running when one or none ran. A failure in the loop's own look is written as `loop.cycle_failed` and the loop goes on (issue #826), but one after an attempt returns still ends its lane, with no end written (issue #643). See LOG-E1, LOG-E10 and LOG-E16. Checked so far by `src/dev_org/core/observe/log/log/tests/test_log.py::test_every_loop_start_gets_its_end_even_after_a_loss` and `src/dev_org/core/observe/log/log/tests/test_log.py::test_an_attempts_end_closes_its_open_quiet`.

| A start | Its end | Until the end exists |
|---|---|---|
| `loop started` | `loop stopped`, with the cause and how long it ran | the loop runs, or it is lost as LOG-R7 says |
| `LOOP PAUSED` | `loop resumed`, or `loop stopped` | the loop is paused |
| `picked` | `started`, or `refused` with the reason | the issue is in flight |
| `started` | `merged`, or `PARTIAL`, `FAILED` or `stopped` with the reason (DEL-R2) | running until `PR opened`, then checking; quiet only while running |
| `QUIET` | the next line of the same attempt | quiet |
| `NEEDS YOU` | `answered` | it needs you |
| `LOG DOWN` | `log back` | the log is unreachable |

**LOG-R26** `target` A `loop stopped` line names who asked for the stop: `the operator asked`, `a test asked`, or the program that wrote the request. The stop request holds its author, its process and its time, and the record keeps them in `requested_by`. A request whose author is unknown still stops the loop, and reads `asked by someone unknown`.
Today: the stop request is an empty file. One night a test's stop looked like an engine death.

**LOG-R6** `built` The log never says more than is known. A word is written only after dev-org checked the fact at its source. So `committed` comes after it read the commit from the branch, `merged` after GitHub's answer, and `closed` after it read the issue back as closed. What only the engine stated is named in the record's `claimed` field, and its line ends in `(claimed)`. A value dev-org does not have is `unknown` on the line and `null` in the record, never 0: `turn ended after unknown; 1 commit`. Today: `loop.delivered` is written whenever an attempt returns. One evening, all 20 written for real issues were failures or refusals, and each line looked like a success. See LOG-E1 and LOG-E7. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_checked_word_is_never_the_engines_claim`.

**LOG-R28** `target` A `refused` line carries the `why:` and `next:` lines that `deliver` prints for the same refusal. So the log names the missing setting and the step that fixes it. `status` shows the newest of them when every pick was refused (CLI-R46).
Today: the log keeps only the short error, and the cause and the fix go to the loop's own output.

**LOG-R7** `built` Silence is an event. The loop writes `idle` with the reason at its first look that starts nothing, and whenever the words of the reason change. When the log has had no event for 10 minutes, a running loop writes `idle` again, so the newest event is never older than that. A pause is no change of reason: while paused, `idle` comes only as that repeat, and reads `paused: ` and the pause's words. An attempt is running from `started` until `PR opened` or its end; after `PR opened` it is checking. A running attempt with no sign of life for 10 minutes gets one `QUIET` line, from dev-org's own clock. A sign of life is what the vocabulary names one: any event of the attempt in the log, or any transcript entry of kind `says` or `does`. `QUIET` itself is not one. When `QUIET` and the repeated `idle` fall due together, only `QUIET` is written. The loop is `lost` when its lock names a process that is gone and nobody asked it to stop, as the vocabulary says. Then line 1 of a whole-log view carries `LOOP LOST:` (LOG-R12), until the next start writes `loop stopped` with the reason `lost`. Today: the idle event has no issue, and every view drops it. See LOG-E3, LOG-E9, LOG-E12 and LOG-E16. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_idle_is_written_at_the_first_silent_look_when_it_changes_and_every_ten_minutes`.

**LOG-R8** `built` Unreadable is not empty. When the log store cannot be read, `dev-org log` prints only the error of CLI-R18, and exits with code 3. Its `why:` names the cause and since when, the time of the `LOG DOWN` event kept on the hub; without one, the time is left out. A log that was read and holds nothing for the question prints the header and one line that says so, and exits with code 0. That line reads `no events for #17 yet`, or `no events yet` for an empty log, or names the newest time, with its day when that is not today. An issue the board does not know gives the error of `dev-org show 99` (CLI-E13), with exit code 1. When the hub holds kept events, line 2 ends in `; <n> events not yet in the log`. See LOG-E5 and LOG-E15. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_an_unreadable_log_prints_only_the_error_and_exits_three`.

**Example LOG-E5.** Two true "nothings": nothing happened to #11 after 09:25, and nothing yet to #17, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log 11 --since 09:25
✓ #11 The cart total includes shipping
example/shop, read 09:31 CET
no events for #11 since 09:25:00; the newest is from 09:20:03
$ dev-org log 17
○ #17 The order confirmation e-mail shows the delivery date
example/shop, read 09:31 CET
no events for #17 yet
```

**LOG-R9** `target` Tests never write to the operator's log. The place of the log, meaning the store and the folder for kept events, comes from one setting, and no message ever prints the store's address. A test sets a place of its own. The writer refuses to write while it runs under a test and either place is the operator's. It raises an error with the text of LOG-E6, for the test's author to read. After the whole test suite, the operator's store holds the same events and the kept file the same bytes (DEL-R38). See LOG-E6. The writer's refusal is checked by `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_writer_under_a_test_refuses_the_operators_place`. Today: the backlog regression suite still writes made-up `loop.picked` events into the live trace (#617). One evening, 124 of the first 399 lines came from test runs.

**Example LOG-E6.** What a test sees when it points the writer at the operator's log; the test fails at once, 80 columns. Status: built.
<!-- not run: proven by src/dev_org/core/observe/log/log/tests/test_log.py::test_a_writer_under_a_test_refuses_the_operators_place -->
```text
error: a test may not write to the operator's log
  why:  the log setting names the operator's store and folder
  next: give the test a store and a state folder of its own
```

**LOG-R30** `target` The log store's password is never in the source, in a test, on a command line or in the log. dev-org reads it from the environment, or from a file under `~/.config/dev-org/` that only the operator's user can read. A backup passes it the same way, never as an argument.
Today: the password is in the source and in two test files, and has been in the history since 29 November.

**LOG-R31** `target` No event record holds a secret. A password, token, key or connection string in any text dev-org writes to the log becomes `[REDACTED]` before it is stored, not only when it is shown.
Today: a closed issue reports this as built, but no test names this rule.

### The line

**LOG-R10** `built` One event starts one line of at most 80 columns, in four columns with two spaces between them: time, issue, word, text. The issue column is empty for the loop and the log itself. Who ran the work is said once, on `started`; internal identifiers appear only in `--json`. The issue column is as wide as the widest issue number among the lines in view, with its `#`, and never narrower than 3. The table shows width 3; a wider issue column moves the word and the text right by the difference. Every mark and `…` counts as one column. See LOG-E1. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_each_event_is_one_line_of_four_columns_at_80`.

| Columns | Holds |
|---|---|
| 1 to 8 | the local time of `occurred_at`, as `HH:MM:SS` |
| 11 to 13 | `#` and the issue number, or nothing |
| 16 to 28 | the word from the catalogue |
| 31 to 80 | the text, then `(claimed)` when it applies |

**LOG-R11** `built` The narrow form fits 40 columns. The first line of an event holds time, issue and word, at the same places as at 80. The text and every detail line follow below it, two columns in. Line 2 and a title line are cut like a title. The narrow form is chosen when the terminal is narrower than 80 columns, or with `--narrow` (CLI-R14). See LOG-E2, LOG-E4 and LOG-E12. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_the_narrow_form_fits_40_and_holds_time_issue_and_word`.

**LOG-R12** `built` Every view starts with two lines. In a view of one issue, line 1 is the issue as `dev-org show` names it: mark, number and title. In a view of the whole log, line 1 is the first line of `dev-org status` (CLI-R9). It counts what needs the operator, with the first alarm that holds in front: `LOOP LOST:`, `LOOP PAUSED:`, `LOG DOWN:` or `loop stopped:`. While the loop is lost, a whole-log view ends with the hint `hint: the loop ended at 09:24 without a stop; next: dev-org start`, before any other hint. Line 2 is the project, `read`, the time of reading and the zone. A view shows one project (OD-LOG-6). When `--since` is not given and the limit of LOG-R18 leaves older events out, line 3 reads `older events not shown: use --since`. In a view of several issues, an issue whose `picked` line is not in view gets a title line before its first line: `#`, number and title. When a `NEEDS YOU` line that still waits is not in view, a whole-log view ends with a hint on stderr: `hint: 2 need you; dev-org status lists them`. See LOG-E1, LOG-E3, LOG-E7, LOG-E11 and LOG-E16. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_every_view_opens_with_two_lines`.

**LOG-R13** `built` Times are local on screen and UTC in the record. Line 2 names the zone once. Event lines and the live line give `HH:MM:SS`; line 2 and the `why:` of an error give `HH:MM`, as other views do. A day line, `-- Wednesday 2 December 2026 --`, stands before the first event and again wherever the local date changes. See LOG-E7. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_times_are_local_and_the_zone_is_named_once`.

**Example LOG-E7.** Across a change of day: yesterday's partial delivery of #16, then this morning's question on #15, 80 columns. Status: target.
<!-- not run: target example; lines chosen from a longer view -->
```text
$ dev-org log --since 2026-12-01T16:40
2 need you
example/shop, read 09:31 CET
-- Tuesday 1 December 2026 --
#16 Orders can be exported as a spreadsheet
...
16:40:24  #16  PR opened      #19, a draft, labelled partial and needs:split
16:40:24  #16  PARTIAL        attempt 1 after 30m 54s: out of time, 2 of 4
                              criteria met (claimed)
                              used: 30m 00s, 96k tokens, USD 0.27 (claimed)
16:40:24  #16  NEEDS YOU      split: the local checks fail, so the work is not
                              finished; read the proposed split on #16
                              next: dev-org show 16
                              next: dev-org approve 16
...
-- Wednesday 2 December 2026 --
...
08:50:00  #15  stopped        attempt 1 after 18m 50s: it asked the operator
                              used: 18m 44s, 58k tokens, USD 0.17 (claimed)
08:50:00  #15  NEEDS YOU      question: "Which payment provider should invoices
                              use: the card provider's own invoice product, or a
                              separate one?"
                              next: dev-org answer 15 "<your answer>"
...
```

How to read it: the count of criteria met is the engine's claim, so the `PARTIAL` line says `(claimed)`. Neither end has a `then:` line, because a `NEEDS YOU` line follows and says what comes next. A split has two `next:` lines: the first shows the proposal, and the second says yes to it, so nothing is approved unseen. `<your answer>` is a placeholder, and `dev-org answer` refuses it as it stands (CLI-R1). 16:40:24 yesterday is `2026-12-01T15:40:24Z` in the record.

**LOG-R14** `built` The word column holds only the words of the catalogue, or `unknown event` (LOG-R3). Exactly seven words are in capitals: `LOOP PAUSED`, `CHECKS FAILED`, `PARTIAL`, `FAILED`, `QUIET`, `NEEDS YOU` and `LOG DOWN`. They mark work that broke by its own course, or a loop or log that holds back, so a reader who scans for capitals misses nothing. A stop from outside the work is in small letters: `stopped`, `refused`, `merge blocked`, `loop stopped`. When the operator must act, a `NEEDS YOU` line follows it. No event line carries a state mark; a mark stands only in line 1. Colour only adds, only on a terminal, and never with `NO_COLOR`. Green: `merged`, `closed`. Blue: `started`. Cyan: `PR opened`. Red: `FAILED`, `CHECKS FAILED`, `LOG DOWN`. Amber: `PARTIAL`, `QUIET`, `LOOP PAUSED`. Yellow: `NEEDS YOU`. Every other word has none. See LOG-E10 and LOG-E11. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_the_word_column_holds_only_the_catalogue_words`.

**LOG-R15** `built` No text is lost to the width. A title or a commit subject in an event line that does not fit is cut after its last whole word that leaves room, and ends in `…`. Line 1 is cut as the overview cuts a title in a list, at the width even inside a word (CLI-R14). When the locale does not name UTF-8, line 1 uses the ASCII mark and a cut ends in `...` (CLI-R15). Any other text wraps at a space and goes on at the text column; a word longer than the room is broken at the edge. A detail line starts with its label: `why:`, `rule:`, `rebased:`, `used:`, `usage:`, `kept:`, `left alone:`, `then:` or `next:`, and they stand in that order. `then:` says what dev-org does next. `next:` holds the exact command the operator runs, is never cut or wrapped, and is the only line that may be wider than its form (CLI-R13). In an error, `why:` takes two spaces so its text lines up with `next:`. See LOG-E2, LOG-E7 and LOG-E11. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_title_that_does_not_fit_is_cut_after_a_whole_word`.

**LOG-R16** `built` A step that takes time gets no line for its progress. The line that ends it says how long it took: `38s`, `7m 42s`, `30m 00s`, `1h 05m`. An attempt's end gives the attempt's time; an attempt that ends in a merge gets its total on `closed`. The record keeps whole seconds in `duration_s`. See LOG-E1 and LOG-E10. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_step_that_took_time_says_so_on_the_line_that_ends_it`.

**LOG-R23** `built` What the engine used is shown as it reported it, and never estimated. Each `engine done` record keeps the engine's report for its turn in `used`. An attempt's end without a merge (`PARTIAL`, `FAILED`, `stopped`) gets a `used:` line with the sum over the attempt's turns. `closed` gets a `used:` line with the sum over every attempt of the delivery, since its last attempt ends in the merge. The line reads `used: <engine time>, <tokens>, <money> (claimed)`, such as `used: 10m 43s, 41k tokens, USD 0.12 (claimed)`. The rules below hold, and `dev-org show` (row `used`) and the details of a pull request use the same form. See LOG-E1, LOG-E10, LOG-E16 and LOG-E19. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_used_is_shown_as_reported_and_summed_over_turns`.

| Part | Written as | When the engine reported nothing |
|---|---|---|
| engine time | a duration of LOG-R16, the engine's own count | `engine time unknown` |
| tokens | every token of the turn, in and out together: under 1,000 the number, as `950 tokens`; then whole thousands, rounded half up, as `41k tokens`; from a million, millions with one decimal, as `1.2M tokens` | `tokens unknown` |
| money | the currency code the engine names, a space, and the amount rounded half up to two decimals: `USD 0.12`; amounts in two currencies are never added, and read `USD 0.12 and EUR 0.05` | `money unknown` |

When the engine reported none of the three, the line reads `used: unknown`, without `(claimed)`. A sum over turns or attempts where some reported a part and others did not puts `at least` before that part: `at least 41k tokens`. The sum is made from the exact numbers, and rounded once.

**LOG-R27** `built` After `PR opened`, a `work` line gives the size of the delivery's work as dev-org read it from GitHub: commits, files changed, and lines added and removed. The figures are checked, never the engine's claim. A figure GitHub did not give reads `unknown`. Reading them never fails, slows or retries the delivery. `flow` sums them for its period. Proven by `tests/test_delivery_work_logged.py::test_a_delivery_leaves_one_work_record`, `tests/test_delivery_work_logged.py::test_the_log_shows_the_work_line` and `tests/test_delivery_work_logged.py::test_an_unread_size_is_unknown`.

**LOG-R24** `built` One `session.usage` record per engine session carries the request's performance, so a slow or failing provider is visible and a model switch is a data decision, not a feeling (t-GH-528, serves epic #481). It carries the model and provider of `delivery.started`'s `<model>`, the provider's own token counts (`tokens_in`, `tokens_out`), the provider's request id when it sent one (`request_id`), and the performance dev-org itself measured on the call: `latency_ms` and `tokens_per_s` (whole seconds and whole tokens per second, rounded). Every field is measured or the provider's own figure, and never estimated: a part no call reported reads `unknown`, never 0, matching LOG-R23. The model, provider, token counts and request id are the provider's reply and read `(claimed)`; latency and tokens per second are dev-org's own clock, checked. Writing one record is best-effort (A28): a failure to journal it never fails, slows or delays the delivery and is never retried, and a call that reported nothing still records the session with the fields it does know. The speed of a session is the tokens it reported per second dev-org measured, so a delivery that reported no tokens has no speed and reads `unknown speed`. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_session_usage_is_journaled_and_measured_and_never_estimated`.

**LOG-R34** `target` What an issue cost is known, phase by phase. Each usage record names the phase it belongs to: `work` for the engine's turns on an attempt, `fix` for an attempt after failed checks or a conflict, `review`, and `unstick` for a session that finds why dev-org is stuck (DEL-R59). It also carries the price per million input and output tokens that held for its model at that moment, with where the price came from. The cost of a record is its tokens times that price, so a later change of price never changes an old cost. `dev-org show` sums the cost of an issue over every attempt and phase, failed ones included, and `flow` gives the median cost of a merged issue and the cost of each phase over the period. A record with no tokens or no price has an `unknown` cost, never 0. Today: no usage record reaches the log at all; on 13 December neither the trace nor the store held one (#751).

**LOG-R25** `target` A model call that fails is written as one `engine error` record: model, provider, the kind of failure and the provider's own words. A retry that then succeeds is counted on the turn's `engine done` line, as `2 retries`. Only a call that gives up ends the attempt. Writing the record never fails, slows or retries the delivery, as for LOG-R24. Built so far (t-GH-833): an engine call that ends the delivery journals the record to the follow trace with the attempt's identity and `gave_up` true, and a delivery with no failed call journals none; the retry count is not built yet. Proven by `src/dev_org/core/delivery/steps/delivery/tests/test_engine_error.py`.
Today: a refused model call leaves no event, and retries are not counted.

**LOG-R17** `built` Repeats fold into one line, and the fold shows time, never a count of looks. Neighbours are lines next to each other in the view being printed. Neighbouring `edited` lines of one attempt become `<n> edits in <k> files, last at HH:MM:SS`, at the time of the first; one file reads `1 file`. Neighbouring `idle` lines with the same words become one, ending in `; again at HH:MM:SS`. Any other line between them ends the fold, and `--json` never folds. What an edit rests on is OD-LOG-5. See LOG-E1 and LOG-E9. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_neighbouring_repeats_fold_showing_time_never_a_count`.

### Following and looking back

**LOG-R18** `built` Without `--since`, `dev-org log` shows the newest 200 events that match the question, counted before folding, oldest first; `--since` lifts the limit, and `--json` has the same limit. `dev-org log 13` shows the events of #13 only, with #13 as line 1. The command reads the log and keeps no file of its own. `dev-org follow`, `--task t-GH-13` and `--watch <seconds>` stay as old names for one generation (CLI-R33). `--watch` means `--follow` and its number is ignored; `--cursor` is accepted with a warning and ignored. See LOG-E1 and LOG-E3. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_the_view_shows_the_newest_200_and_since_lifts_the_limit`.

**LOG-R19** `target` `--follow` prints what the same command prints without it, then keeps reading until Ctrl-C. Line 1 is printed once. A new event adds its line within 2 seconds of reaching the store, and a fold that grows rewrites its own lines. The last line is the live line, `now HH:MM:SS, <n> need you`, rewritten at least every 5 seconds. Nothing else is added while nothing happens. The live line carries the alarm of `dev-org status` when there is one. For example: `now 09:34:00, LOOP PAUSED, 3 need you`, `now 09:25:00, LOOP LOST, 2 need you`, or `now 09:31:00, LOG DOWN, retrying`. Output that is not a terminal gets no live line and no colour. There a fold is printed once it has ended, so a pipe gets the same lines as a look back. Ctrl-C ends with exit code 130, as every long-running command does (CLI-R42), or with 3 while the log cannot be read. See LOG-E4. The exit codes are checked by `src/dev_org/core/observe/log/log/tests/test_follow_interrupt.py::test_ctrl_c_ends_a_follow_with_130_quietly` and `src/dev_org/core/observe/log/log/tests/test_follow_interrupt.py::test_ctrl_c_while_the_log_cannot_be_read_ends_with_3`. The rest is checked by `src/dev_org/core/observe/log/log/tests/test_log.py::test_follow_prints_the_view_then_keeps_reading_until_ctrl_c`.

**LOG-R20** `built` `--since` and `--until` take the forms below. `--since` includes its moment and `--until` leaves it out, so equal times give an empty view. A time that cannot be read is a usage error, with exit code 2 and nothing on stdout. So are `--until` before `--since`, and `--follow` with `--until`. See LOG-E8. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_times_are_read_in_the_forms_the_page_names`.

| Form | Example | Means |
|---|---|---|
| `HH:MM` or `HH:MM:SS` | `09:00` | that time today, local; when that is later than now, the same time yesterday |
| `YYYY-MM-DD` | `2026-12-01` | the start of that day, local |
| `YYYY-MM-DDTHH:MM`, seconds optional | `2026-12-01T16:40` | local time; with `Z` or an offset such as `+01:00`, that exact moment |
| a number and `s`, `m`, `h` or `d` | `2h` | that long before now |
| `today` or `yesterday` | `today` | the start of that day, local |

**Example LOG-E8.** A time that cannot be read, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log --since teatime
error: cannot read "teatime" as a time for --since
  why:  a time reads like 09:15, 2026-12-01, 2026-12-01T09:15, 2h or today
  next: dev-org log --help
[exit 2]
```

## When things go wrong

**Example LOG-E9.** Variant `empty`: a new project, the loop runs and no issue is ready, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log
0 need you
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:00:00       loop started   version 1.0.0; looks every 60s, up to 2 at once
09:00:05       idle           no issue is ready; again at 09:30:05
```

How to read it:

- The loop wrote `idle` at 09:00:05, and again at 09:10:05, 09:20:05 and 09:30:05, each time after 10 minutes without an event. The four fold into one line.
- `again at 09:30:05` is the loop's newest event. A loop that died would leave this time behind, and views would show it as lost as soon as its process is gone (LOG-R7).

**Example LOG-E10.** Variant `checks-red`: checks fail on pull request #22, and attempt 2 on #12 starts, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log 12 --since 09:20
● #12 An empty cart says so instead of showing a blank page
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:20:03  #12  engine done    turn ended after 7m 56s; 1 commit
09:20:35  #12  checks passed  local checks, in 30s
09:20:37  #12  pushed         devorg/12-empty-cart-message
                              rebased: the main branch moved at 09:20:02
09:20:40  #12  PR opened      #22; waits for checks; no model runs
09:28:30  #12  CHECKS FAILED  PR #22: 1 test failed (test_empty_cart_message),
                              in 7m 50s
09:28:30  #12  FAILED         attempt 1 after 16m 23s: checks failed on PR #22
                              used: 7m 56s, 30k tokens, USD 0.09 (claimed)
                              then: attempt 2 follows, 1 of 3 failed
09:29:05  #12  started        attempt 2: opencode, deepseek-v4-flash, local
```

How to read it:

- `CHECKS FAILED` is the fact. `FAILED` is the end of attempt 1: how long it took, what the engine used, why it ended, and what follows.
- Attempt 2 has no `picked` line: the delivery was picked once, at 09:12:05. It works on the same branch and pull request. It runs beside #13, though both expect `shop/templates/cart.html`: a later attempt is not tested for overlap (DEL-R15).

**Example LOG-E19.** Variant `checks-red`, read at 09:44:00: attempt 2 on #12 pushed at 09:35:00, the checks on pull request #22 pass at 09:42:50, and a delivery of two attempts closes, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log 12 --since 09:42
✓ #12 An empty cart says so instead of showing a blank page
example/shop, read 09:44 CET
-- Wednesday 2 December 2026 --
09:42:50  #12  checks passed  PR #22: 6 of 6, in 7m 50s
09:43:05  #12  merged         PR #22 by dev-org
                              rule: checks green, complete, not protected
09:43:05  #12  closed         done in 31m 00s, 2 attempts; the board shows done
                              used: 12m 46s, 49k tokens, USD 0.15 (claimed)
09:43:06  #12  cleaned up     working copy, local branch, the branch on GitHub,
                              tmux window 12
```

How to read it:

- `done in 31m 00s` counts from the pick at 09:12:05, over both attempts. `used:` on `closed` is the sum of both attempts.
- The engine reported 7m 56s, 30,410 tokens and USD 0.0912 for attempt 1, and 4m 50s, 18,820 tokens and USD 0.0571 for attempt 2. The sum is rounded once: 49,230 tokens read `49k`, and USD 0.1483 reads `USD 0.15`.
- Attempt 2's own use stands in its `engine done` record, and `dev-org show 12` gives it in its row `used`.

**Example LOG-E11.** Variant `no-credit`: the provider refuses #13 and the loop pauses, read at 09:34:00; then the operator runs `dev-org start` at 09:40:00, read at 09:41:00, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log --since 09:33
LOOP PAUSED: 3 need you
example/shop, read 09:34 CET
-- Wednesday 2 December 2026 --
...
#13 Prices show two decimals everywhere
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
hint: 3 need you; dev-org status lists them
$ dev-org log --since 09:40
2 need you
example/shop, read 09:41 CET
-- Wednesday 2 December 2026 --
...
09:40:00       answered       the operator ran dev-org start
09:40:00       loop resumed   after 6m 50s: the operator started the loop
#13 Prices show two decimals everywhere
09:40:05  #13  started        attempt 2: opencode, deepseek-v4-flash, local
                              kept: 1 commit, 1 file not committed
09:40:05  #17  picked         The order confirmation e-mail shows the delivery…
                              why: priority 3, ready, depends on nothing open
09:40:07  #17  started        attempt 1: opencode, deepseek-v4-flash, local
hint: 2 need you; dev-org status lists them
```

How to read it:

- Four lines in one second, one cause: the turn ended, the attempt stopped, the loop paused, and the operator is asked. Line 1 went from 2 to 3 and carries the alarm.
- `stopped` is in small letters: the work did not fail by its own fault, and it is kept. The title line names #13, because its `picked` line is not in view.
- `dev-org start` answers the question and ends the pause. Attempt 2 starts from what attempt 1 kept, and says so. The same look picks #17, which starts at 09:40:07, as the story says.

**Example LOG-E12.** Variant `quiet`: #13 has shown no sign of life since 09:30:40, read at 09:41:00, 40 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log 13 --since 09:27
‖ #13 Prices show two decimals everywhe…
example/shop, read 09:41 CET
-- Wednesday 2 December 2026 --
09:27:55  #13  committed
  fix: Format every price… (4 files)
09:30:40  #13  edited
  shop/templates/cart.html (claimed)
09:40:40  #13  QUIET
  no sign of life for 10m 00s; the
  engine still runs
  then: the attempt ends by 09:51:02
```

How to read it:

- dev-org writes `QUIET` from its own clock, 10 minutes after the last sign of life. It states a fact, not a cause, and stops nothing. #12 is checking, so it gets no `QUIET`.
- The next line of #13 ends the quiet; no "back" line is written. The time budget ends the attempt at 09:51:02 at the latest.

**Example LOG-E13.** Variant `deliver-waiting`: at 09:31 the operator runs `dev-org deliver 14`, and it is refused, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log 14
… #14 Checkout keeps the cart when the connection drops
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:31:00  #14  picked         Checkout keeps the cart when the connection drops
                              why: the operator asked for it
09:31:00  #14  refused        it depends on #12, which is still open
```

How to read it:

- There is no `started` line, because no attempt started. `refused` ends the pick and says why.
- Work left uncommitted by an earlier attempt never refuses a delivery. The next attempt starts from it, and its `started` line says so with `kept:` (DEL-R37, LOG-E16).

**Example LOG-E14.** Variant `loop-stopped`: the loop's first and last line, and #13 running on after the stop, 80 columns. Status: target.
<!-- not run: target example; lines chosen from a longer view -->
```text
$ dev-org log --since 09:00
loop stopped: 2 need you
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
09:00:00       loop started   version 1.0.0; looks every 60s, up to 2 at once
...
09:26:10       loop stopped   the operator asked; ran 26m 10s
                              then: #13 runs on after the stop
09:27:55  #13  committed      fix: Format every price with two… (4 files)
...
hint: 2 need you; dev-org status lists them
```

How to read it: `loop stopped` ends the `loop started` line and says why. It is written when the operator asks: from then on nothing new starts and nothing merges. #13's attempt was already running, so it runs on to its own end, and its lines follow. A stop the operator chose is in small letters, in the log and in line 1. A loop that died without this line gets it from the next start, with `lost` (LOG-E16).

**Example LOG-E15.** Variant `log-down`: the log at 09:31:00, then again at 09:37:00 after the store is back at 09:36:20, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log --since 09:00
error: the log cannot be read
  why:  the log store has refused the connection since 09:28
  next: dev-org doctor
[exit 3]
$ dev-org log --since 09:27
2 need you
example/shop, read 09:37 CET
-- Wednesday 2 December 2026 --
#13 Prices show two decimals everywhere
09:27:55  #13  committed      fix: Format every price with two… (4 files)
09:28:00       LOG DOWN       cannot reach the log store: connection refused
                              then: events are kept on the hub
09:30:40  #13  edited         shop/templates/cart.html (claimed)
...
09:36:20       log back       after 8m 20s; 2 kept events written in order
hint: 2 need you; dev-org status lists them
```

How to read it:

- At 09:31 nothing is printed but the error, and the exit code is 3. It is never an empty log, and never "nothing to show".
- #13 worked on while the store was down. Its edit and the `LOG DOWN` line itself were kept on the hub, then written in order before `log back`.
- A `--follow` that loses the log keeps its lines, and its live line reads `now 09:31:00, LOG DOWN, retrying`.

**Example LOG-E16.** Variant `loop-killed`: the loop process is killed at 09:24:30; the log read at 09:25:00, before the restart, then at 09:31:00, after the next start gave every open start its end, 80 columns. Status: target.
<!-- not run: target example; the product has no log command yet -->
```text
$ dev-org log --since 09:21
LOOP LOST: 2 need you
example/shop, read 09:25 CET
-- Wednesday 2 December 2026 --
09:21:00  #13  picked         Prices show two decimals everywhere
                              why: priority 2, ready, depends on nothing open
...
hint: the loop ended at 09:24 without a stop; next: dev-org start
hint: 2 need you; dev-org status lists them
$ dev-org log --since 09:24
2 need you
example/shop, read 09:31 CET
-- Wednesday 2 December 2026 --
#13 Prices show two decimals everywhere
...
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
...
hint: 2 need you; dev-org status lists them
```

How to read it:

- At 09:25:00 the loop's lock names a process that is gone, and nobody asked it to stop: line 1 says `LOOP LOST`, and the hint says when it ended and how to start it. The log itself has no line for the loss yet.
- The new loop writes the end the old one never wrote, with the time of its last event, so nothing is listed as running for ever. dev-org stops only the engine process it can prove it started. Attempt 2 continues from the kept files.
- The engine was ended before it reported what it used, so attempt 1 reads `used: unknown`, never 0.

## For programs

**LOG-R21** `built` `--json` prints the same events in the same order, one `dev-org.event.v1` object per line. Nothing else goes to stdout: no header, no day line, no fold, no live line. With `--follow` it is a stream. An error is one `dev-org.error.v1` object on stderr (CLI-R35). Programs read this and the exit code, never the lines for people and never a file. See LOG-E17 and LOG-E18. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_json_prints_one_object_per_line_and_nothing_else`.

| Field | Holds | When it is not known |
|---|---|---|
| `schema` | always `dev-org.event.v1` | never missing |
| `seq` | the store's number for the event; it only grows, and it is the order | `null` while the event is kept on the hub |
| `event_id` | `ev-` and 12 hex digits, given once by the writer | never missing |
| `event_type` | a name from the catalogue | never missing |
| `occurred_at` | when it happened, UTC, `YYYY-MM-DDTHH:MM:SSZ` | never missing |
| `recorded_at` | when the store took it, in the same form | `null` while the event is kept on the hub |
| `project` | `owner/name` | never missing |
| `issue` | the issue number | `null` for the loop and the log itself; never 0 |
| `attempt` | the attempt number, from 1 | `null` outside an attempt |
| `source` | who stands behind the fact: `dev-org`, `engine` or `operator` | never missing |
| `claimed` | the `payload` fields that only the engine stated | `[]` when dev-org checked everything |
| `causation_id` | for an end in the LOG-R5 table, the `event_id` of its start: an attempt's end names `started`, never `QUIET`, and `loop stopped` names `loop started`; for `answered`, the `NEEDS YOU` it answers | `null` for every other event |
| `payload` | the required fields of the catalogue | a field dev-org could not learn is `null`; never left out, never 0 |
| `ids` | internal names: `task` as `t-GH-11`, `attempt` as `a-t-GH-11-` and 12 hex digits, `session` as `ses-` and 12 hex digits | a name not known is `null` |
| `word`, `text`, `details` | the line for people, before cutting and wrapping; `text` never holds `(claimed)` | `details` is `[]` when there are none |

**Example LOG-E17.** One full record: the merge of pull request #21. Status: built.
<!-- not run: proven by src/dev_org/core/observe/log/log/tests/test_log.py::test_the_record_examples_on_the_page_are_valid_records -->
```json
{
  "schema": "dev-org.event.v1",
  "seq": 4125,
  "event_id": "ev-7c1f0a93b2de",
  "event_type": "pr.merged",
  "occurred_at": "2026-12-02T08:20:02Z",
  "recorded_at": "2026-12-02T08:20:02Z",
  "project": "example/shop",
  "issue": 11,
  "attempt": 1,
  "source": "dev-org",
  "claimed": [],
  "causation_id": "ev-2a6f4d0c91b3",
  "payload": {
    "pr": 21,
    "merge_commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
    "by": "dev-org",
    "rule": "green_complete_unprotected",
    "approved_by": "no approval needed"
  },
  "ids": {
    "task": "t-GH-11",
    "attempt": "a-t-GH-11-3b9d1f6c2e80",
    "session": null
  },
  "word": "merged",
  "text": "PR #21 by dev-org",
  "details": ["rule: checks green, complete, not protected", "approved by: no approval needed"]
}
```

How to read it: 09:20:02 CET on screen is `08:20:02Z` in the record. `causation_id` names the `started` event of attempt 1, which this merge ends.

**Example LOG-E18.** `dev-org log 11 --json --until 09:02`: the first three events of #11, one object per line. Status: built.
<!-- not run: proven by src/dev_org/core/observe/log/log/tests/test_log.py::test_the_record_examples_on_the_page_are_valid_records -->
```json
{"schema": "dev-org.event.v1", "seq": 4102, "event_id": "ev-8f1c2e07a9b4", "event_type": "delivery.picked", "occurred_at": "2026-12-02T08:00:05Z", "recorded_at": "2026-12-02T08:00:05Z", "project": "example/shop", "issue": 11, "attempt": null, "source": "dev-org", "claimed": [], "causation_id": null, "payload": {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"}, "ids": {"task": "t-GH-11", "attempt": null, "session": null}, "word": "picked", "text": "The cart total includes shipping", "details": ["why: priority 1, ready, depends on nothing open"]}
{"schema": "dev-org.event.v1", "seq": 4103, "event_id": "ev-2a6f4d0c91b3", "event_type": "delivery.started", "occurred_at": "2026-12-02T08:00:07Z", "recorded_at": "2026-12-02T08:00:07Z", "project": "example/shop", "issue": 11, "attempt": 1, "source": "dev-org", "claimed": [], "causation_id": "ev-8f1c2e07a9b4", "payload": {"engine": "opencode", "model": "deepseek-v4-flash", "node": "local", "branch": "devorg/11-cart-total-shipping", "of": 3, "failures": 0, "ends_by": "2026-12-02T08:30:07Z", "kept": null, "engine_session": "ses_2f9a71c0e4b8"}, "ids": {"task": "t-GH-11", "attempt": "a-t-GH-11-3b9d1f6c2e80", "session": "ses-51c9e0a7d3f2"}, "word": "started", "text": "attempt 1: opencode, deepseek-v4-flash, local", "details": []}
{"schema": "dev-org.event.v1", "seq": 4105, "event_id": "ev-c07d95e1b2a6", "event_type": "work.edited", "occurred_at": "2026-12-02T08:01:30Z", "recorded_at": "2026-12-02T08:01:30Z", "project": "example/shop", "issue": 11, "attempt": 1, "source": "engine", "claimed": ["files"], "causation_id": null, "payload": {"files": ["shop/cart.py"]}, "ids": {"task": "t-GH-11", "attempt": "a-t-GH-11-3b9d1f6c2e80", "session": "ses-51c9e0a7d3f2"}, "word": "edited", "text": "shop/cart.py", "details": []}
```

Number 4104 is the loop's `idle` of 09:01:05, which belongs to no issue. The edit is one event here; LOG-E1 folds it with the three that follow.

**LOG-R22** `built` Within `dev-org.event.v1` the field names, the event names, the required `payload` fields and their types, the codes and the exit codes change only by adding. A removal or a new meaning is `dev-org.event.v2`. A provisional event (LOG-R3) is outside this promise until it is listed. A program must accept a field, an event or a code it does not know. `word`, `text`, `details` and every line for people may change, but only together with the examples on this page, in the same pull request. Today: one writer sets a schema version on the database rows. No line in the file has one, so a reader cannot tell an old shape from a new one. See LOG-E17 and LOG-E18. Proven by `src/dev_org/core/observe/log/log/tests/test_log.py::test_a_reader_accepts_unknown_fields_events_and_codes`.

| Exit code | When |
|---|---|
| 0 | events were printed; or the log was read and holds none for the question |
| 1 | the issue is not on the board |
| 2 | the command was typed wrongly, such as a time that cannot be read; the line is checked before the store is reached |
| 3 | the log cannot be read, also when a follow ends while it is down |
| 4 | this client may not read the log |
| 130 | a follow ended with Ctrl-C (LOG-R19) |

## Today

Generation 1 has no `dev-org log`. Its nearest command is `dev-org follow`, and the overview that lists deliveries is `dev-org tmux`.

| This page requires | The product does today |
|---|---|
| `dev-org log [<issue>]`, with `--follow` | `dev-org follow`, with `--task t-GH-13` and `--watch <seconds>` |
| One record that every view reads | A database table, the file `~/.config/dev-org/follow.jsonl`, and a script's own text file; the views disagree |
| One shape, with an id, a version and an arrival time | Three writers and three shapes; no line in the file has an id, a schema version or an arrival time |
| A list of events, open in this generation, with provisional events marked | A list of 29 events the writer checks; some names in the file are built from a pattern; a line with no type is read as `task.progress` |
| An end for every start | `loop.delivered` or `loop.failed` after each pick and `loop.stopping` when the loop ends, but no view reads them as ends, and nothing ends a session; `dev-org tmux` listed 30 to 59 deliveries as running when one or none ran |
| `merged` and `closed`; never "delivered" | `loop.delivered` after every attempt; one evening, all 20 written for real issues were failures or refusals |
| Claimed told apart from checked | `agent_reported: true` on everything from the engine side, also the commit dev-org read itself |
| `idle` says why, and every view shows it | `loop.no_eligible` is written, and every view drops it |
| An unreadable log says so and exits with 3 | A look back prints "durable log unreachable; nothing to show." and exits 0; a plain `follow` switches to a status table read from the file |
| Tests cannot write to the operator's log | 124 of the first 399 lines one evening came from test runs |
| 80 or 40 columns: time, issue, word, text | 111 columns or more, internal identifiers on every line, UTC with no zone and no date |
| One event per fact; a fold shows time | A commit is written again at every 5-second look: 208 of 399 lines one evening were repeats; a fold shows `x188` |
| `--since 2h`, `--since 09:00`, `--since today`, `--json` | ISO 8601 times only, and a time without a zone cannot be compared; no `--json` |
| Merges and restarts are events | A shell script merges and restarts, writes free text to its own file, and reads the log file with a pattern |

Today's event names, and where each goes:

| Today | Becomes | What changes |
|---|---|---|
| `loop.picked` | `delivery.picked` | says why this one |
| `loop.delivered` with result "0" | `pr.opened`, later `pr.merged` and `issue.closed` | the word "delivered" is no longer used |
| `loop.delivered` with result "1" | `delivery.refused`, or `delivery.finished` | the outcome and the reason are on the line |
| `loop.failed` | `delivery.finished`, then `loop.stopped` | says why |
| `loop.no_eligible` | `loop.idle` | says why, and is shown |
| `loop.stopping` | `loop.stopped` | says why and how long the loop ran |
| `session.started`, written by the command after its own checks but before the delivery's guards, such as the one for left-over work | `delivery.started` | written only after every guard passes |
| `session.started`, written by the engine adapter | no event of its own | the session's name goes into `ids` |
| `task.progress` with files | `work.edited` | once per edit, not once per 5-second look; claimed |
| `task.progress` with a commit | `work.committed` | once per commit |
| `ci.result` | `pr.checks` | written on the path a delivery takes |
| `reconcile.<kind>.repaired` | `cleanup.done` | one name; says what was removed and what was left alone |
| `reconcile.<kind>.found`, `reconcile.<kind>.unhandled` | `operator.asked`, when the operator must act | |
| `steer.admitted`, `steer.consumed` | `operator.said` | one event, when the words reach the session |
| `task.question`, `task.answer` to or from the operator | `operator.asked`, `operator.answered` | |
| Other messages between roles | not log events | see OD-LOG-4 |
| `task.dispatched`, `task.waiting`, `task.reprocessing`, `task.completed`, `task.handover`, `a2a.*`, `candidate.failed`, `access.refused`, `task.tool`, and the `task.progress` of the Claude Code and Codex adapters | not in the list | written by code a delivery never runs; adding one changes this page |
| Lines in the supervision script's own file | `pr.merged`, `pr.blocked`, `loop.stopped`, `loop.started` | see OD-LOG-3 |
| none | `loop.started`, `loop.paused`, `loop.resumed`, `session.ended`, `checks.local`, `branch.pushed`, `pr.opened`, `pr.merged`, `pr.blocked`, `issue.closed`, `delivery.quiet`, `source.lost`, `source.back`, `board.repaired`, `issue.edited` | new |

## Open decisions

What dev-org does while the log store cannot be written is OD-DEL-1 on the delivery page; this page is written to its default (LOG-R2, LOG-R8, LOG-E15). Where the list of events lives (LOG-R3) is a first guess this page owns, not a decision for the owner. The owner settled on 11 December that the list stays open in this generation (LOG-R3), and that Ctrl-C ends with 130 (LOG-R19).

> **Open decision OD-LOG-3.** Whether supervision actions are events.
> Default: yes. A merge is `merged`, with who merged and under which rule; a restart is `loop stopped` and `loop started`; a pause is `LOOP PAUSED`; a removal is `cleaned up`. Alternative: supervision stays a script outside the product, with its own text file, as today.
> Depends on it: LOG-R1, LOG-R5, LOG-E1, DEL-R16, OD-GIT-2 (who merges and under which rule), and whether the log can answer "who merged this, and under which rule".

> **Open decision OD-LOG-4.** Whether messages between roles are events.
> Default: no. What waits on the operator is an event, `NEEDS YOU`; messages between roles stay with `dev-org send`, `inbox` and `thread`. Alternative: events for a message sent and a message read, as today.
> Depends on it: LOG-R3, and the table of today's names above.

> **Open decision OD-LOG-5.** What an `edited` line rests on.
> Default: the engine's report of each edit, marked `(claimed)`, as the vocabulary says. Alternative: dev-org's own look at the working tree, as today: checked, with no `(claimed)`, counting files, such as `3 files changed, last at 09:06:20`.
> Depends on it: the `work.edited` row, LOG-R17, LOG-E1 to LOG-E4, LOG-E12, LOG-E15 and LOG-E18.

> **Settled decision OD-LOG-6.** How the log shows more than one project.
> Settled by the owner on 13 December 2026: both. A hub's views keep the
> default, since a hub serves one project (OD-BOX-2). The parent's views
> take the alternative, and write each issue as `shop#13` (P11).
> Default: a view shows one project, named on line 2, chosen as `dev-org status` chooses it. Alternative: one view of every project, with each issue written `shop#13`.
> Depends on it: LOG-R10, LOG-R12, and the width of the issue column.

## How this page is checked

A fixture is a saved copy of the story's events. A seam is a place where a test gives the program a stand-in for the board, GitHub, the engine or the clock (GEN-R44).

- **The story is a fixture.** The reference story is kept as `dev-org.event.v1` records, with a clock and the zone CET. There is one file for the base story and one for each variant. The records of LOG-E17 and LOG-E18 are records of that file. No example can run before the seams exist.
- **Line examples are run.** For each fence that starts with `$ dev-org log`, a test loads the caption's variant into a log store of its own. It sets the width to 40 when the caption says so, else 80. It sets the clock to the time on the `read` line, at second 0. A command whose output has no `read` line runs at the time the caption names for it, in caption order. The test runs each `$` line and compares output and exit code character for character. Before comparing, the program version on a `loop started` line is replaced by the version under test, as the command-line page masks it for every example. A line `...` accepts any number of lines, zero included, in order.
- **Streams are checked.** An `error:` line and the lines under it, and a `hint:` line, must arrive on stderr, and every other line on stdout.
- **The live view is checked in a terminal.** LOG-E4 runs in a pseudo-terminal 40 columns wide. The events are fed one at a time, and the screen is compared after each. A repeated edit may change the lines of its own event and adds no event line. An empty minute changes only the live line.
- **JSON examples are parsed** and compared as data. Every record of every fixture is checked against the field table, the catalogue and the types of its `payload`.
- **The list is checked both ways.** The names the code can write must equal the first table under LOG-R3, apart from events the code marks provisional. No event of the second table may be in the code yet, and every listed name must have a writer.
- **The writer is checked on the path that runs.** A scripted delivery uses stand-ins for the engine, GitHub and the clock. It must write the fixture's records, apart from `seq`, `event_id` and `ids`.
- **Properties hold over every variant.** Every start has its end, or is still open at the read time. No line is wider than its form, apart from a `next:` line. Line 1 of a whole-log view equals line 1 of `dev-org status`. `dev-org log 11 --since <t> --json` equals the lines of `dev-org log --since <t> --json` whose `issue` is 11. With the store stopped, every correctly typed form of the command exits with code 3, and a typing error exits with 2.
- **Every reader skips what it does not know.** `status`, `tmux`, the voice tools and `follow` each get an event, a field and a code they do not know. Each must go on as if it were not there (LOG-R33).
- **The operator's log is never touched.** The suite runs with a marker in the operator's place for the log, and fails if it changed (LOG-R9, DEL-R38).
- **The gap is counted.** 3 of the 19 examples here are `built` (LOG-E6, LOG-E17 and LOG-E18, proven in `src/dev_org/core/observe/log/log/tests/test_log.py`); the other 16 are `target`.
