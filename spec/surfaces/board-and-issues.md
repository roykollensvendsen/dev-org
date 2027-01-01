# The board, issues and slices

The board is where the operator says what dev-org must do, and where dev-org shows how far it has come. This page fixes how an issue is written, which labels steer the loop, which column each card stands in, and what dev-org writes back on GitHub. The operator reads it to know what the phone will show; a builder reads it to make the parser, the selection, the board keeper and their tests.

## In short

- Issues and their labels steer. The GitHub project board only shows the result, and dev-org keeps it true.
- The loop picks only slices the operator marked `ready`: the lowest priority number first, then the lowest issue number. Every other issue says why it waits.
- A slice follows one template, and one program, the parser, reads it: four headings, two or three criteria, a list of files, a list of what it depends on.
- Six columns hold the nine states, with `Needs you` first. A card moves within 10 seconds of dev-org's own event.
- A card says what every other surface says: number, title, and one line with a mark and a state word. A stamp says when the board was last made true.
- dev-org comments only when something needs you, is answered, ends, or cannot start. The first paragraph is the whole message, and the last line is the way to answer.
- Work that ran out of time is kept under a tag, and its issue is picked again. A split waits for the operator's yes only when the operator asked for one. dev-org never closes an epic, changes a priority, marks an issue ready on its own, or deletes a label.

## What the operator sees

All examples use the reference story: the project `example/shop` at 09:31 CET on Wednesday 2 December 2026, unless the caption names a variant.

### The board on a phone

The example stacks the columns in the order of the swipes. It draws the data dev-org keeps on GitHub, not the pixels of the app. Not yet checked: that the GitHub app shows one column at a time, opens at the first, and shows the short description and the field `Now`. A check on a real phone settles it before BOARD-R3 and BOARD-R17 are built.

**Example BOARD-E1.** The project board at 09:31, 40 columns. Status: target.
<!-- not run: target example; today the project board is not kept -->
```text
example/shop
2 need you · 09:30 CET

Needs you · 2
#16 Orders can be exported as a spreads…
  ◐ partial: must be split, PR #19
#15 Choose between card and invoice at…
  ? needs you: which payment provider?

Running · 1
#13 Prices show two decimals everywhere
  ● running since 09:21, attempt 1

Checking · 1
#12 An empty cart says so instead of sh…
  ◷ checking since 09:20, PR #22

Ready · 0

Waiting · 2
#14 Checkout keeps the cart when the co…
  … waiting for #12 to merge
#17 The order confirmation e-mail shows…
  … waiting: not marked ready

Done · 1
#11 The cart total includes shipping
  ✓ done: PR #21 merged at 09:20
```

How to read it: line 1 is the project's title, and line 2 dev-org's stamp: how many things need you, and when dev-org last made the board true. A running loop renews it every 60 seconds, so a stamp more than two minutes old means the loop is not running or cannot write to the board. Here it is from the look at 09:30 (the story). #17 was marked ready at 09:30:20, after that look, so its card moves at the next look (BOARD-R20); `dev-org status` already lists it as next, because status reads the labels.

A card is two lines. The first is the number and the title, which the app cuts. The second is the field `Now`, which dev-org writes: mark, state word, and what matters in that state. It can be read aloud as it stands. `Needs you` is the first column, with the oldest ask on top, as in `dev-org status`. The epic #10 has no card: its progress stands on the epic itself (BOARD-E3).

### One slice

**Example BOARD-E2.** The complete body of issue #13, a slice labelled `type:delivery`, `prio:2` and `ready`, in the milestone `Iteration 1`. Status: target.
<!-- not run: an issue body; the reference project holds this text byte for byte -->
```markdown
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
```

How to read it: a person reads from the top, why and then how to tell that it is done. dev-org reads the first two lines and four headings, spelled exactly so (BOARD-R4); the short name gives the branch `devorg/13-two-decimal-prices` (GIT-R1). `## Out of scope` is for people. `- nothing` is written out, because a missing list is a fault, never a silent "none". The e-mail is out of scope, so #13 and #17 share no file and may run at the same time.

### One epic

**Example BOARD-E3.** The body of epic #10 at 09:31, with the progress block dev-org keeps; its one label is `type:epic`. Status: target.
<!-- not run: target example; today an epic's progress is found by searching issue texts -->
```markdown
## Outcome

A customer goes from a full cart to a paid order and can trust every step.

## Done when

- A test order with two products and shipping shows one total everywhere.
- No step of checkout shows a blank page or loses the cart.
- The customer can pay by card or by invoice.

<!-- devorg:progress -->
## Progress

**1 of 6 done.** Last change on 2 Dec at 09:20 CET: #11 is done.

- [x] #11 The cart total includes shipping
- [ ] #12 An empty cart says so instead of showing a blank page
- [ ] #13 Prices show two decimals everywhere
- [ ] #14 Checkout keeps the cart when the connection drops
- [ ] #15 Choose between card and invoice at checkout
- [ ] #17 The order confirmation e-mail shows the delivery date
<!-- /devorg:progress -->
```

How to read it: `## Outcome` is one sentence someone can check, and `## Done when` says how, in plain bullets. The operator wrote everything above the first marker; dev-org writes only between the two markers. Only the six boxes count, so the issue list on the phone shows "1 of 6". #16 is not among them: it names no epic.

### When an issue is done

**Example BOARD-E4.** The closing note dev-org writes on #11 at 09:20. Status: target.
<!-- not run: target example; today nothing is written on an issue when its pull request merges -->
```markdown
**Done.** Pull request #21 was merged on 2 Dec at 09:20 CET.
All 3 acceptance criteria are checked, and their boxes are ticked.

1. The cart total is the sum of the items and shipping.
   Checked: `test_cart_total_includes_shipping` passed.
2. The cart page shows shipping on a line of its own above the total.
   Checked: `test_cart_page_shows_a_shipping_line` passed.
3. A cart of 500.00 or more shows shipping as 0.00.
   Checked: `test_free_shipping_at_the_limit` passed.

Local checks on the hub passed in 38s, with each test above.
Checks on pull request #21: 6 of 6 passed, in 7m 42s.
1 attempt: 10m 43s of engine time, opencode with deepseek-v4-flash on local.

<!-- devorg:done -->
```

How to read it: the first paragraph is the whole message, and it is meant to be what the notice on the phone shows. The criteria are the issue's words. `Checked:` means the engine named a test for the criterion, and dev-org saw it pass in local checks it ran itself (BOARD-R25). A merged pull request always has every criterion checked (GIT-R15, GIT-R19). dev-org ticks the three boxes in the body of #11 in the same step, so the closed issue reads "3 of 3".

## Rules

### What steers and what shows

**BOARD-R1** `target` dev-org must decide from the issues (their labels, their bodies, and whether and how they were closed), their pull requests and its own log. It never reads the project board to decide. Today: the product never reads the project board, and no test proves it. See BOARD-E6.

**BOARD-R2** `target` Every open issue that is not an epic must be exactly one card on the project board, in the column of its state. An epic, and an issue closed without a merge, has no card. The six columns exist from the first day, so they say 0. Today: 24 of 185 issues are on the board, and none of the 50 open ones. See BOARD-E1 and BOARD-E11.

dev-org's board is the GitHub project its settings name. `dev-org init` is to set it up, but it is not built in this generation (CLI-R32, CLI-E13). Until it is, the operator creates the project, its six `Status` values and the field `Now` by hand. Once built, `init` creates the project, titled with the repository, when none is named. On a project it did not create, `init` changes `Status` only after the operator's yes, shown first by `--dry-run`. It adds the six values and the field `Now`. Cards on another value move, and the old values stay for the operator to remove.

**BOARD-R3** `target` The project's short description must be dev-org's stamp: line 1 of `dev-org status`, word for word (CLI-R9), then ` · <HH:MM> <zone>`. So it counts the cards in `Needs you`, and a loop dev-org paused when the pause needs the operator (reason `no_credit` or `no_access`). It reads `1 needs you` for one, and may carry one alarm of CLI-R9 in front. The time is the minute of the newest look whose writes all reached GitHub. The loop writes the stamp at every look, paused or stopped too, and once more as it pauses, stops or exits; a card moved between looks does not change it. A loop that died writes nothing, so the stamp never shows `LOOP LOST:`: its age says it (BOARD-E1). On a later day the date stands before the time. Today: nothing on the board says how old it is. See BOARD-E1 and BOARD-E12.

### How an issue is written

**BOARD-R4** `target` One parser must read every issue body, with the grammar below. Today: one parser reads every body with this grammar, and the loop and `ready-check` both judge by it. See BOARD-E2.

| Part | Exact form | Required | Read as |
|---|---|---|---|
| Epic line | the first line of the body, exactly `Part of epic #<number>` | no | the one epic of this issue |
| Short-name line | `Short name: <words>`, the next line after the epic line, or the first line when there is none | no | the issue's short name, which voice says and the branch is made from (GIT-R1) |
| `## Why` | free text | yes | for people: what is wrong or missing, in words a stranger can follow; a word a newcomer would not know is explained at its first use, or linked to its entry in [the vocabulary](../vocabulary.md) (GIT-R5) |
| `## Source` | free text: where the need was seen, and the rule or rules it moves, by identifier; or a line that starts `No rule yet:`, with a short proposal (BOARD-R44). A source outside the repository is quoted, never named by path | no | for people; dev-org looks only for a rule identifier or `No rule yet:` |
| `## Acceptance criteria` | items `- [ ] <text>` or `- [x] <text>`; a line indented by two spaces continues its item | yes | the criteria, numbered from 1 in body order |
| `## Out of scope` | free text | no | for people |
| `## Expected files` | items `- <path>`, the path plain or inside backticks | yes | the files the delivery may touch |
| `## Depends on` | items `- #<number>`, then words for people if wished; or the single item `- nothing` | yes | the issues that must be closed as completed first; the only edges of the dependency graph, each to an issue, never to a pull request |

- The parser first turns `\r\n` into `\n` and drops spaces at the end of each line. Blank lines, and lines that are an HTML comment, are ignored everywhere. The first line is the first one left.
- A section starts at a line that is exactly `## <Name>`, and runs to the next line that starts with `## `. Names match exactly, capitals included. Other `##` headings, and text before the first one other than the epic line and the short-name line, are for people. In the three sections with items, any other line is a fault.
- A criterion's text is its item without `- [ ] ` or `- [x] `; `- [X] ` is ticked too. A continuation line loses its two spaces and joins the text after one space. An item with no text is another line.
- A path is relative to the repository root, with `/` between its parts. It has no space, no `\`, no `.` or `..` part, no leading `/`, and none of `*`, `?` and `[`. A path that ends in `/` means everything under that directory.
- Words after `- #<number>` start with a space and a letter, so `- #16, #17` is another line. A number in those words is not read. Lines such as `Blocked by #12`, `Size: S`, `Parallel: yes` or `Executor: deepseek` are not read anywhere.
- As in a pull request, a line of free text ends where a sentence or an item ends, never inside one, since GitHub shows every line break (GIT-R13).
- An issue an engine wrote ends with one hidden line, `<!-- devorg:made-by engine=<engine> model=<model> session=<session> -->`, the issue's form of the trailers of GIT-R7. Being a comment, the parser ignores it; the record of GEN-R47 reads it.
- The template is the body of BOARD-E2 with the words taken out. Once built, `dev-org init` proposes it in a pull request as `.github/ISSUE_TEMPLATE/slice.md`, so the GitHub app offers it; until then the operator adds that file by hand; the parser, not the form, is the rule.

**BOARD-R5** `target` A slice is an issue that follows BOARD-R4. It should keep three counts: a title of at most 60 characters, counted in Unicode code points; two or three acceptance criteria; and one to eight expected files. The three numbers are a first guess, judged by BOARD-R26. An issue over a count is a large slice: it may still be picked, and `dev-org show` says so (OD-BOARD-6). The title states one outcome someone could check; that part is the writer's, and no program judges it. Today: nothing counts. See BOARD-E2 and BOARD-E8.

**BOARD-R44** `target` An issue's `## Source` must name the rule or rules it moves, by identifier, such as `BOARD-R16`. When no rule says it yet, the section holds a line that starts `No rule yet:`, followed by a short proposal for one. When neither is there, the parser gives the note `no_rule` of BOARD-R6, never a fault. So a new idea reaches the specification instead of living only in an issue. Today: nothing reads `## Source`.

**BOARD-R6** `target` The parser must report every fault it finds, once for each code, in the order of the table. An issue with no fault is a slice. Today: `ready-check` reports five of the loop's checks and leaves out `needs:human` and the policy labels; the newest main branch reports all of them, each in its own words. See BOARD-E5.

| Code | Words shown | When |
|---|---|---|
| `no_type` | `not exactly one type label` | not exactly one of `type:delivery` and `type:epic` |
| `no_priority` | `not exactly one priority` | a delivery without exactly one of `prio:1`, `prio:2`, `prio:3` |
| `long_title` | `title over 60 characters` | a note: the title is longer |
| `bad_epic` | `#10 is not an epic` | the epic line names an issue not labelled `type:epic` |
| `twice` | `a section stands twice` | a heading of BOARD-R4 appears more than once; neither copy is read |
| `no_why` | `does not say why` | `## Why` is missing or empty |
| `no_criteria` | `no acceptance criteria` | the section is missing, holds no item, or holds another line |
| `criteria_count` | `4 criteria, not 2 or 3` | a note: one item, or more than three; never beside `no_criteria` |
| `no_files` | `no list of files` | the section is missing or holds no item |
| `bad_file` | `a file line is not a path` | an item breaks the path rule or repeats a path, or the section holds another line |
| `too_many_files` | `9 files, at most 8` | a note: more than eight items |
| `no_depends` | `no Depends on list` | the section is missing, holds no item, holds another line, or holds `- nothing` beside another item |
| `bad_depends` | `#99 is not an issue here` | a number that is no issue of this repository; a pull request or an epic is no issue here |
| `circle` | `a circle of dependencies` | following the dependencies leads back to the issue |
| `no_rule` | `names no rule it moves` | a note: `## Source` names no rule and has no line that starts `No rule yet:` |

Four codes are notes, not faults: `long_title`, `criteria_count`, `too_many_files` and `no_rule`. A note is shown and never holds an issue back (OD-BOARD-6). When a code holds for several numbers, its words name the first in body order. One criterion reads `1 criterion, not 2 or 3`.

**Example BOARD-E5.** A body in the shape of the newest open issues today (12 of 50), titled `The confirmation e-mail shows the delivery date`, labelled `type:delivery`, `ready` and `area:policy`; it is no issue of the story. Status: target.
<!-- not run: target example; today's parser accepts or rejects such a body for other reasons -->
```text
the body
    ## Part of epic #10
    ## Acceptance criteria
    - [ ] the e-mail shows the delivery date;
    - [ ] a test covers an order with two delivery dates.
    ## Expected files
    `shop/mail.py`, `tests/test_mail.py`.
    Blocked by #12. Size: S. Parallel: yes. Executor: deepseek.
what the parser reports, in order
    no_priority  not exactly one priority
    no_why       does not say why
    no_files     no list of files
    bad_file     a file line is not a path
    no_depends   no Depends on list
```

How to read it: the body is shown indented by four spaces; the issue holds it without them. A missing priority is a fault, never a guess, and `area:policy` changes nothing. `## Part of epic #10` is a heading, not the exact first line, so it names no epic. The prose and the last line stand in the file section, and give `bad_file` once. `Blocked by` is not read at all.

**BOARD-R7** `target` Text that dev-org or an agent writes on GitHub must hold at most 80 characters on a line. A line ends where a sentence or an item ends, or after a colon. Where that leaves a line over 80 characters, it breaks at the last space before column 81, and the next line is indented to the item's text. GitHub shows every line break, so a phone then breaks a line only where its screen ends. Times in such text are absolute, as in `2 Dec at 09:20 CET`, never "today" or an age. See BOARD-E2 and BOARD-E7.

**BOARD-R8** `target` A change to the grammar is a change to a contract. The parser, the template and the examples on this page change in one pull request. Before it merges, every open issue is rewritten to the new grammar, and the pull request lists them. Today: the gate was changed alone, and on the newest main branch it selects none of the 50 open issues. See BOARD-E5.

**BOARD-R43** `target` When an issue is opened or edited, a check must run the parser of BOARD-R4 at once and comment each fault, in the form of BOARD-R24. An issue with a fault loses `ready`, since a wrong `## Depends on` puts a wrong edge in the graph. A note of BOARD-R6 never takes `ready` off. The check runs in the project's own CI, so an issue made through the API is checked as well as one made in the browser. Today: the parser runs only when the loop looks. On 11 December 42 of 100 open issues held a fault, 14 of them marked `ready`, and four pointed `## Depends on` at a pull request.

**BOARD-R45** `target` The parser of BOARD-R4 must also read a body that is not yet an issue, given as a file, and every open issue in one run. Such a check writes nothing on GitHub. It exits with a non-zero code when it finds a fault, and a note alone counts as none. Today: `dev-org issue-check` does this for one issue, for a file with `--file`, and for every open issue with `--all`.

### Labels

**BOARD-R9** `target` dev-org must know the labels of this table and no others. The loop as it starts, and `dev-org init` once it is built, create a missing one with the description shown. A label that exists keeps its colour and description, and no `area:` label is ever created. Today: of these, only the three priority labels have a description. See BOARD-E6.

| Label | Description on GitHub | Who sets it | What it does to the loop |
|---|---|---|---|
| `type:delivery` | A change to deliver. The loop may pick it once it is ready. | the writer of the issue | may be picked |
| `type:epic` | An outcome that collects slices. Never delivered itself. | the writer | never picked; no card |
| `prio:1` | Priority 1: before all other work. | the writer; the operator changes it | picked first |
| `prio:2` | Priority 2: the normal queue. | the same | picked after `prio:1` |
| `prio:3` | Priority 3: when nothing above it is ready. | the same | picked last |
| `ready` | The operator's go: the loop may pick this slice. | the operator; dev-org only on the slices of a split the operator approved | needed for a pick |
| `needs:human` | Waits for the operator. dev-org's newest note says what is asked. | dev-org, only for what BOARD-R12 names; the operator, to hold an issue back | never picked while set; card in `Needs you` |
| `stopped` | dev-org gave up. One try with the strongest engine, then set aside. | dev-org, when its work on the issue gave up (DEL-R14) | not picked while set; dev-org takes it off for the one new attempt; card in `Waiting` |
| `needs:split` | Ran out of time. Must be split before more work runs. | dev-org, on its draft pull request; the operator, on an issue, to ask for a split (BOARD-R49) | never picked while set; card in `Needs you` |
| `partial` | Unfinished work kept as a draft. Never merged as it is. | dev-org, on a pull request only | stops the merge (DEL-R21) |
| `area:<name>` | the writer's own words | the writer | nothing; it only informs (OD-BOARD-11) |

No label chooses the engine. The loop chooses it for each task (OD-BOARD-5), and the operator can name another one for a single delivery with `dev-org deliver <issue> --engine <name>`.

**BOARD-R10** `target` An open issue must carry exactly one `type:` label, and a delivery exactly one `prio:` label. A missing or doubled label is never guessed: the issue waits, and `Now` gives the words of the fault. An issue with both `type:` labels is no epic: it has a card, and waits. Today: a missing priority sorts last, as if it were 9. See BOARD-E5.

**BOARD-R11** `target` No label outside the table may change what the loop does: dev-org ignores it and leaves it alone. Today: `area:policy`, `area:mandate`, `policy` and `mandate` keep an issue from ever being picked. Only a one-pass `dev-org work` that finds nothing to pick says so, one line for each open issue, and on the newest main branch `ready-check` too. See BOARD-E5.

**BOARD-R12** `target` dev-org's own labels are `needs:human`, `stopped`, `needs:split` and `partial`. dev-org sets `needs:human` only for a question about the goal, an approval, money, access or deletion (OD-BOARD-14). The operator can also set it, by hand or with `dev-org stop <issue>`, to hold work back. Work that gave up gets `stopped` instead, never `needs:human`. It gets one new attempt with the strongest engine, and is then set aside for a daily report (DEL-R14). `stopped` comes off for that attempt, and goes back on if it fails. An issue that is set aside keeps it until it comes back, as DEL-R14 says. `needs:human` comes off when the operator answers with `dev-org answer`, `approve` or `deliver`, or takes it off by hand. Either way the next attempt gets every comment the operator wrote since the question. Comments by anyone else never reach the engine (DEL-R39, reason `untrusted_text`). `needs:split` comes off with the operator's yes, or by hand. Today: some steps that give up still add `needs:human` (#4496), and `needs:split` goes on the pull request only. See BOARD-E7, BOARD-E9 and BOARD-E14.

### When an issue is ready, and which one is picked

**BOARD-R13** `target` An issue that is not an epic is ready when three things hold. It carries `ready`, the operator's go: added by the operator, or by dev-org for a split the operator approved, and nobody else has edited the body since. That guard is the delivery page's rule on whose text reaches the engine (DEL-R39); a delivery it refuses gets the reason `untrusted_text`. When the guard fails, the issue waits with `… waiting: ready set by someone else` or `… waiting: edited by someone else`, until the operator adds `ready` again. The parser finds no fault (BOARD-R6), so it is a slice; a note does not count. Every issue under `## Depends on` is closed as completed. Otherwise it waits, and `Now` names the first that fails. A dependency closed as not planned is not met: the issue waits with `… waiting: #16 closed, not done` until a person rewrites the line. Today: the product checks the label but not who set it, a file list and open "Blocked by" lines, each in a looser way. See BOARD-E6 and BOARD-E13.

**BOARD-R14** `built` The loop never picks an issue labelled `type:epic`, and never one that lacks the label `ready`. See BOARD-E6, for its selection, not its board. Proven by `src/dev_org/core/board/loop/board_loop/tests/test_board.py::test_an_epic_is_not_eligible` and `src/dev_org/core/board/loop/board_loop/tests/test_board.py::test_a_delivery_without_the_ready_label_is_not_eligible`.

**BOARD-R15** `target` Among the issues it may pick, the loop takes the lowest priority number first, and then the lowest issue number (OD-BOARD-8). See BOARD-E6. Today: the loop does this, with a missing priority read as 9. An older selection with aging and priority inheritance stays in the code, and the loop does not use it (OD-BOARD-13).

**BOARD-R16** `target` A ready issue is held while another issue holds one of its files, or while as many run as the limit allows (DEL-R15). A delivery that is running or quiet holds the files it expects. So does another issue's open pull request or pushed branch from dev-org, until it merges or closes, since work started beside it would conflict. A delivery that is checking holds no place, but its pull request still holds its files. A held issue stays ready, its `Now` names what holds it, and the walk goes on down the order. Two lists overlap when both name one path, or one names a directory that holds a path of the other. A failed issue stands in the order like a ready one, and its next attempt needs only a free place (OD-DEL-6). Today: deliveries run side by side when their files do not overlap, and a directory holds every path under it. Only deliveries in flight hold files at a pick: another issue's open pull request or branch holds none (#574). See BOARD-E6 and BOARD-E12.

**BOARD-R46** `target` The top ready issue may be held only by another issue's open pull request, when that issue may run again. The loop must then start that issue's next attempt first, whatever its priority. So the work that holds the files moves, and the loop never waits on a hold it can resolve. The held issue's `Now` names that pull request. Today: only deliveries in flight hold files, and on 9 December 15 of 16 open pull requests conflicted.

**BOARD-R47** `target` After each push, dev-org must write the files its branch changed into its own block on the issue. The block stands between the lines `<!-- devorg:actual-files -->` and `<!-- /devorg:actual-files -->`, and the parser reads nothing between them. Until the pull request merges or closes, overlap (BOARD-R16) counts those files as well as the expected ones. `## Expected files` stays the writer's, and dev-org never edits it. Today: overlap reads only `## Expected files`.

**BOARD-R48** `built` A ready issue is also held while a live delivery session outside the loop has claimed it. The walk goes on, and the loop's `loop.skipped` event names that session. Proven by `tests/test_board_loop.py::test_the_loop_skips_an_issue_a_live_session_holds` and `tests/test_board_loop.py::test_the_loop_picks_an_issue_no_live_session_holds`.

**Example BOARD-E6.** The columns `Ready` and `Waiting` at the first look of the day, 09:00:05, before it picks, 40 columns. Status: target.
<!-- not run: target example; today the project board is not kept -->
```text
Ready · 3
#11 The cart total includes shipping
  ○ ready, priority 1, next to be picked
#12 An empty cart says so instead of sh…
  ○ ready, priority 1
#13 Prices show two decimals everywhere
  ○ ready, priority 2

Waiting · 2
#14 Checkout keeps the cart when the co…
  … waiting for #12 to merge
#17 The order confirmation e-mail shows…
  … waiting: not marked ready
```

How to read it, issue by issue:

| Issue | What dev-org reads on it | What follows |
|---|---|---|
| #11 | `prio:1`, `ready`, a slice, depends on nothing | First: priority 1, and the lower number of the two. Picked at 09:00:05. |
| #12 | `prio:1`, `ready`, a slice, depends on nothing | Second, but held at once: #11 also expects `shop/templates/cart.html`. Picked at 09:12:05, when #11 is checking. |
| #13 | `prio:2`, `ready`, a slice, depends on nothing | Third. Held for the same file, by #11 and then by #12, so the second place stays free. Picked at 09:21:00. |
| #14 | `prio:2`, `ready`, a slice, depends on #12 | Waits while #12 is open. It is ready at the first look after #12 closes. |
| #15 | `prio:2`, `ready`, `needs:human` | Skipped, whatever its priority: it waits for the operator's answer. Its card stands in `Needs you`. |
| #16 | `prio:3`, `ready`, `needs:split` | Skipped: it must be split first. Its card stands in `Needs you`. |
| #17 | `prio:3`, a slice, no `ready` | Waits for the operator's go. The operator marks it ready at 09:30:20, and at 09:31 it is next. |

### Columns, and what moves a card

**BOARD-R17** `target` The project board must have a field `Status` that holds one of the six columns below, in this order (OD-BOARD-9), and a text field `Now`. The column says whose move it is; `Now` says the state. Today: the columns are `Todo`, `In Progress` and `Done`, and nothing keeps them: the one card in In Progress is a closed issue. See BOARD-E1.

| State | Column | Whose move | `Now`, from the story and its variants |
|---|---|---|---|
| needs you | `Needs you` | the operator | `? needs you: which payment provider?` |
| partial | `Needs you` | the operator | `◐ partial: must be split, PR #19` |
| running | `Running` | the engine | `● running since 09:21, attempt 1` |
| quiet | `Running` | the engine | `‖ quiet since 09:30, attempt 1` |
| checking | `Checking` | the checks | `◷ checking since 09:20, PR #22` |
| ready | `Ready` | the loop | `○ ready, priority 3, next to be picked` |
| failed | `Ready` | the loop | `✗ failed at 09:28: checks on PR #22` |
| waiting | `Waiting` | someone else first | `… waiting for #12 to merge` |
| done | `Done` | nobody | `✓ done: PR #21 merged at 09:20` |

**BOARD-R18** `target` The state of an issue must be the first row of this table that holds. An epic, and an issue closed without a merge, has no state. Today: `state_of` in `src/dev_org/model/board/board_states.py` gives the first row that holds, and the board keeper uses it at every look; `tests/test_board_states.py::test_each_form_lands_in_its_column_with_its_line` proves each state, and `tests/test_board_states.py::test_an_issue_without_a_card_has_no_state` the epic and the issue closed without a merge. Three tests in the same file prove the place of row 6: `test_a_stopped_label_waits_before_ready_and_checking`, `test_needs_you_comes_before_a_stopped_label` and `test_a_running_attempt_comes_before_a_stopped_label`. No test yet proves the order of the other rows. See BOARD-E12.

| Order | The fact | State | Known from |
|---|---|---|---|
| 1 | the issue was closed by the merge of its pull request | done | GitHub |
| 2 | an attempt is under way: from `delivery.started` until its pull request waits for checks or the attempt ends (DEL-R2); its last sign of life is under 10 minutes old | running | the log |
| 3 | the same, and its last sign of life is 10 minutes old or more | quiet | the log |
| 4 | it carries `needs:split` | partial | GitHub |
| 5 | it carries `needs:human` | needs you | GitHub |
| 6 | it carries `stopped` | waiting | GitHub |
| 7 | its pull request is open, is not a draft, and its checks have not failed | checking | GitHub |
| 8 | its newest attempt ended `stopped`, and the loop is paused or stopped | waiting | the log |
| 9 | BOARD-R13 holds, its newest attempt ended `FAILED`, and attempts are left | failed | the log |
| 10 | BOARD-R13 holds | ready | GitHub |
| 11 | anything else | waiting | GitHub |

A sign of life is as the vocabulary defines it (DEL-R18). An issue's pull request is the newest open one whose branch starts with `devorg/<issue>-`; one that a person opened does not count.

**BOARD-R19** `target` `Now` must be a mark, a state word and what matters in that state, in at most 38 characters, in the forms below. It gives times, never ages: `09:21` for a time today, `1 Dec 16:40` for another day, and dev-org rewrites the line when the day changes. Where a line would pass 38 characters, the words after the state word are cut with `…`; the mark and the state word are never cut. See BOARD-E1 and BOARD-E12.

| State | `Now` | The time is that of |
|---|---|---|
| running | `● running since <time>, attempt <a>`; while the loop is stopped, `● running on after the stop, attempt <a>` | `delivery.started` |
| quiet | `‖ quiet since <time>, attempt <a>` | the last sign of life |
| checking | `◷ checking since <time>, PR #<pr>` | `pr.opened`, or the push of a later attempt |
| needs you | `? needs you: <ask>` | |
| partial | `◐ partial: must be split, PR #<pr>` | |
| failed | `✗ failed at <time>: <cause>` | `delivery.finished` |
| ready | `○ ready, priority <p>`, or `○ ready, <hold>` | |
| waiting | `… waiting for <what>`, or `… waiting: <why>` | |
| done | `✓ done: PR #<pr> merged at <time>` | `pr.merged` |

- `<ask>`: the question's short form, at most 25 characters and given by whoever asks, or `a question` when there is none; `approve PR #22`; `stopped by you at <time>` after `dev-org stop <issue>`; `held by hand` when a person set `needs:human`.
- `<cause>`, by the reason of the delivery page: `checks on PR #22`, `local checks`, `no change`, `engine died` or `conflict`.
- `<hold>`: `shares files with #11`, `shares files with PR #22`, `held by session <name>`, `2 of 2 running`, `loop paused` or `loop stopped`. The first card of `Ready` that nothing holds adds `, next to be picked`.
- `<what>`: `#12 to merge`, naming the lowest open number, or `the loop to start again`. `<why>`: `not marked ready`, `ready set by someone else`, `edited by someone else`, the words of the first fault, `#16 closed, not done`, `one more try follows` when dev-org gave up, or `set aside` after that try.

**BOARD-R20** `target` A card must move within 10 seconds of an event dev-org writes itself. After a change someone else makes, it moves at the next look, within 60 seconds. Today: the one write the product tries, a status "In review" when a pull request opens, is dropped before it reaches GitHub. See BOARD-E12.

| What happens | Event | The card | Within |
|---|---|---|---|
| An issue is written, the operator adds `ready`, or the last issue it depends on closes | none; seen at a look | appears, or goes from `Waiting` to `Ready` | 60s |
| An attempt starts | `delivery.started` | to `Running` | 10s |
| No sign of life for 10 minutes, or life returns | `delivery.quiet`; `work.edited`, `work.committed` | stays in `Running`; `Now` changes | 10s |
| The pull request opens | `pr.opened` | to `Checking` | 10s |
| An attempt fails with attempts left; or it is stopped as the loop pauses | `delivery.finished` | to `Ready`, and `Now` says failed; or to `Waiting` | 10s |
| The operator stops one delivery with `dev-org stop <issue>` | `delivery.finished`, `operator.asked` | to `Needs you`; `Now` says `stopped by you at <time>` | 10s |
| A session asks, or a merge needs a yes | `operator.asked` | to `Needs you` | 10s |
| Three attempts have failed, or the one with the strongest engine after them | `delivery.finished` | to `Waiting`; `Now` says `one more try follows`, or `set aside` | 10s |
| The engine time runs out | `delivery.finished`, `operator.asked` | to `Needs you`; `Now` says partial | 10s |
| The operator answers or approves | `operator.answered` | to the column of its new state | 10s |
| The pull request is merged, and the issue closed | `pr.merged`, `issue.closed` | to `Done` | 10s |
| A person closes the issue with no merge, or drags a card | none; seen at a look | off the board; or back | 60s |

**BOARD-R21** `target` dev-org writes `Status` and `Now`, and GitHub's built-in workflow that sets `Done` when an issue closes stays on. At every look dev-org compares each card with BOARD-R18. It repairs what differs: a missing, dragged or old card, or one of an issue closed without a merge. It records each repair in the log. It keeps the board so while the loop is paused or stopped, until its process exits; only picks and merges wait. Today: nothing compares the board with the issues. See BOARD-E12.

**BOARD-R51** `target` At every look dev-org must also find the four things below, which the repair of BOARD-R21 misses, and list each finding in `dev-org status`. dev-org repairs only what this page lets it, and logs each repair; anything else waits for the operator. The command-line page owns `dev-org audit`, which runs the same pass on demand. Today: a check outside the product, run every two hours, finds these, and people repair them by hand.

- an issue marked ready that has a fault (BOARD-R43);
- an open pull request of dev-org's own whose issue is closed (GIT-R33);
- a merged pull request whose issue stays open (GIT-R24);
- an issue whose attempt shows no sign of life.

**BOARD-R22** `target` `Ready` and `Waiting` must be in pick order, so the top card of `Ready` that nothing holds is the next pick. `Needs you` has the oldest ask on top, and `Running` and `Checking` the oldest start. `Done` has the newest on top, and a card leaves it seven days after the issue closed, a first guess. See BOARD-E1 and BOARD-E6.

**BOARD-R50** `target` dev-org must show the open issues as a graph on demand. Each issue is one node, marked with its state (BOARD-R18), and each `## Depends on` item is one edge. Issues in a circle are marked red and named. A waiting issue shows the chain that holds it, down to the first issue that can move. The command-line page owns the command that shows it. Today: nothing draws the graph.

### What dev-org writes on an issue

**BOARD-R23** `target` dev-org must comment on an issue on these occasions and no others, because each comment is a notice on the operator's phone. An approval, and a `stopped` or `set-aside` note while a pull request is open, go on the pull request instead (GIT-R17), so the operator gets one notice. The label still goes on the issue (GIT-R19). No comment comes on a pick, a start, a push, or a failed attempt with attempts left. Work that gave up asks nothing: it gets `stopped` and one new attempt with the strongest engine, and is then set aside for a daily report (DEL-R14). Today: the product writes the `stopped` note after three failed attempts, and some steps that give up ask the operator (#4496). See BOARD-E4, BOARD-E7, BOARD-E8, BOARD-E10, BOARD-E13 and BOARD-E14.

| Kind | Written when | The comment starts with | Label | Counts in "need you" |
|---|---|---|---|---|
| `question` | a session stops to ask | `**Needs you: a question.**` | adds `needs:human` | yes |
| `stopped` | dev-org gave up, as after three failed attempts (DEL-R14), and no pull request is open | `**Stopped.**` | adds `stopped` | no |
| `stopped` | the operator stopped the attempt with `dev-org stop <issue>`, and no pull request is open | `**Needs you: stopped.**` | adds `needs:human` | yes |
| `set-aside` | the one new attempt with the strongest engine failed too, and no pull request is open | `**Set aside.**` | adds `stopped` again | no; it stands in the daily report |
| `split` | an attempt ran out of time (DEL-R12), or the operator asked for a split (BOARD-R49) | `**Needs you: a split.**` | none; the operator's own `needs:split` stays | only when the operator asked |
| `not-a-slice` | the operator marked it ready, and the parser finds a fault | `**Not started.**` | none | no |
| `answered` | the operator answered or approved through dev-org | `**Answered.**` | takes it off | no |
| `done` | its pull request was merged | `**Done.**` | none | no |
| `epic-done` | on an epic: every child is done | `**All 6 slices are done.**` | none | no |

**BOARD-R24** `target` A comment's first paragraph must hold the whole message and make sense read aloud, alone. Words of the engine stand in quotation marks. A comment that needs the operator ends with the exact way to answer, alone in a block indented by four spaces. Its last line is hidden and names its kind, as `<!-- devorg:question -->`, the form the pull-request page uses. dev-org never edits a comment it wrote, and a comment holds no internal identifier. See BOARD-E7.

**Example BOARD-E7.** The question dev-org writes on #15 at 08:50. Status: target.
<!-- not run: target example; today a question from the engine reaches no one -->
```markdown
**Needs you: a question.** The engine working on #15 asks:
"Which payment provider should invoices use:
the card provider's own invoice product, or a separate one?"

It asked in attempt 1 on 2 Dec at 08:50 CET, and stopped.
Nothing is committed yet. Nothing runs on #15 until you answer.

In the GitHub app: reply here, then take off `needs:human`.
Or answer on the hub, or by voice:

    dev-org answer 15 "<your answer>"

<!-- devorg:question -->
```

How to read it: the first paragraph is the whole question. A reply alone is no answer (OD-BOARD-7), but a reply and the label taken off are, and the next attempt reads the reply (BOARD-R12). The command stands alone in a block, so it can be copied in one go. The card of #15 reads `? needs you: which payment provider?`.

**BOARD-R25** `target` For each acceptance criterion a note gives one verdict, on the line under the criterion's own words, in the forms of GIT-R14. `Checked:` means the engine named a test for it, and dev-org saw that test pass in local checks it ran itself, which passed as a whole. `Claimed:` means only the engine says it is met. The others are `Not met:` and `Unknown:`. After the merge dev-org ticks the box of each checked criterion, and no other (GIT-R24). A box a person ticked counts as ticked, never as checked. Before it writes a body, dev-org reads it again, and writes nothing if it changed since; it tries again at the next look. Today: 120 of 121 closed issues that are not epics show every box unticked. See BOARD-E4 and BOARD-E8.

### Slices, and splitting what was too big

**BOARD-R26** `target` The counts of BOARD-R5 must be judged after the work, by one number for each iteration: the share of deliveries that end `partial`. The report gives it for issues with two criteria and for those with three, and the limits change only from that report. Today: dev-org's GitHub App opened 37 pull requests in its own repository, counted by author, and 13 of them ran out of time. The count of criteria told only weakly which. The status page's numbers say how to re-check the 37. See BOARD-E8.

**BOARD-R27** `target` The first slice of a piece of work must be the thinnest whole that works from end to end, and later slices widen it. In the story #16 keeps "an export exists", and #23 adds "one row for each order line". See BOARD-E9.

**BOARD-R28** `target` A delivery that runs out of time must keep its work and free its issue in these steps, without waiting for the operator (OD-BOARD-10). Today: steps 2 and 3 are done, with the tag of GIT-R31, and the next attempt starts from the main branch. Nothing asks the session or writes the note. See BOARD-E8.

1. Three minutes before its engine time ends, dev-org asks the session where each criterion stands, and how it would split the rest.
2. The time runs out. dev-org runs the local checks and opens the draft pull request, labelled `partial` and `needs:split` (DEL-R12).
3. dev-org tags the draft's head, closes the draft and deletes its branch (GIT-R31). The issue stays open and gets no label.
4. dev-org writes the `split` note on the issue, with the proposal, as news.
5. The loop picks the issue again like a failed one, and its next attempt starts from the tag. The operator may first carry out the proposal with `dev-org approve 16` (BOARD-R30).

**BOARD-R29** `target` A proposal must be a split into slices. Every criterion of the issue stands in exactly one part, word for word. Each part keeps the counts of BOARD-R5 and takes the issue's priority, and no parts depend on each other in a circle. A part that builds on the issue depends on it. When the engine gives no such proposal, the note says `No split is proposed.` and asks the operator to split by hand. When every criterion is checked, the note proposes to finish instead. See BOARD-E8.

**Example BOARD-E8.** The note dev-org writes on #16 yesterday at 16:40, with the proposed split. Status: target.
<!-- not run: target example; today the labels go on the pull request and nothing is written on the issue -->
```markdown
**Needs you: a split.** #16 ran out of time, with 2 of 4 criteria met (claimed).
Its local checks fail, so the work is not finished.
Read the proposed split below, then say yes with `dev-org approve 16`.

Attempt 1 used its 30 minutes on 1 Dec, from 16:09 to 16:39 CET.
Its work is kept in draft pull request #19.
Nothing runs on #16 before you answer.

Where the four criteria stand:

1. The orders page has an Export button that downloads a spreadsheet.
   Claimed: `test_export_button_downloads_a_file` passed; the checks did not.
2. The first row of the file names every column.
   Claimed: `test_export_names_every_column` passed; the checks did not.
3. The file has one row for each order line.
   Not met: `test_export_has_one_row_per_order_line` failed.
4. The rows of one order add up to that order's total.
   Not met: `test_order_rows_add_up_to_the_total` failed.

Proposed split, into two slices:

- #16 keeps criteria 1 and 2.
  Its next attempt goes on from the branch of pull request #19.
- A new slice takes criteria 3 and 4, with priority 3, and depends on #16:
  "The order spreadsheet has one row for each order line".
  Expected files: `shop/export.py`, `tests/test_export.py`.

To split another way: edit the issues yourself, then take off `needs:split`.

Say yes on the hub:

    dev-org approve 16

<!-- devorg:split -->
```

How to read it: #16 had four criteria, one more than a slice should have (BOARD-R5), so it was picked with a note; each half has two. "Claimed" is the engine's word: the tests passed in local checks that failed as a whole, so no box is ticked.

**BOARD-R30** `built` `dev-org approve <issue>` must carry out the newest proposal exactly, in this order. For a split it creates each new slice. The issue keeps only its own criteria, and a line such as `Criteria 3 and 4 moved to #23.` follows them. For `finish` it creates nothing, and takes the pull request out of draft (GIT-R20); the checks and DEL-R21 decide the merge. Either way it writes the `answered` comment, and takes `needs:split` off the issue and its pull request. Run again after a failure, it goes on where it stopped and creates nothing twice. With no proposal it changes nothing and says to split by hand. See BOARD-E9 and BOARD-E10.
Proof: `src/dev_org/core/plan/slices/split/tests/test_approve.py::test_approve_carries_out_a_timeout_split_exactly_once`.

**BOARD-R31** `target` A new slice gets the template body, with its criteria word for word. Its `## Why` says from which issue and when it was split, how far that issue came, and which criteria it takes. Its hidden last line is `<!-- devorg:split-slice <issue> part <n> -->`, which a second run of `dev-org approve` looks for before it creates a part. It gets the old issue's epic line, priority, milestone and `area:` labels, and the labels `type:delivery` and `ready`: the yes is the operator's go. See BOARD-E9.

**Example BOARD-E9.** Variant `split-approved`: the body of #23 as `dev-org approve 16` creates it at 09:31. Status: target.
<!-- not run: target example; today no command splits an issue -->
```markdown
## Why

Split from #16 on 2 Dec, with the operator's approval.
#16 ran out of time with 2 of its 4 acceptance criteria met (claimed).
This slice takes the two that were not met; their tests fail in draft PR #19.

## Acceptance criteria

- [ ] The file has one row for each order line.
- [ ] The rows of one order add up to that order's total.

## Expected files

- shop/export.py
- tests/test_export.py

## Depends on

- #16 Orders can be exported as a spreadsheet

<!-- devorg:split-slice 16 part 2 -->
```

How to read it: #23 carries `type:delivery`, `prio:3` and `ready`, and no epic line, because #16 has none. Its card stands in `Waiting` with `… waiting for #16 to merge`. #16 now lists criteria 1 and 2 only; its card moves to `Ready`. The epic still reads "1 of 6", since neither issue belongs to #10.

**Example BOARD-E10.** Variant `split-approved`: the `answered` comment dev-org writes on #16 in the same step. Status: target.
<!-- not run: target example; today no command splits an issue -->
```markdown
**Answered.** The operator approved the split of #16 on 2 Dec at 09:31 CET.
#16 keeps criteria 1 and 2, and the new #23 takes criteria 3 and 4.

The next attempt on #16 goes on from the branch of draft pull request #19.
#23 depends on #16, so it waits until #16 is merged.

<!-- devorg:answered -->
```

**BOARD-R49** `target` The operator may ask for a split before any attempt, by adding `needs:split` to an issue. dev-org then has a session write the proposal of BOARD-R29 as a `split` note, and starts no delivery of that issue. `dev-org approve` carries it out as BOARD-R30 says. When no part keeps the issue, it loses `ready` and gets a `## Split into` list of its parts. Today: `dev-org approve` carries out such a split, but the proposal comes from a person's session, not from dev-org.

**BOARD-R52** `target` dev-org proposes a split by itself when an issue is too large for one delivery, before any attempt. An open delivery that breaks a count of BOARD-R5, or that is marked `ready` with more than three acceptance criteria, gets `needs:split` from dev-org, and BOARD-R49 then runs as if the operator had asked: a session writes the proposal of BOARD-R29 as a `split` note, and no delivery of the issue starts. The split is carried out only by the operator's `dev-org approve` (OD-BOARD-10), so the yes stays the operator's. dev-org proposes once per issue, and an operator who takes `needs:split` off keeps the issue whole. Today: nothing proposes a split; on 13 December the operator asked an outside session to split #646, which had five criteria (#755).

**BOARD-R53** `built` In backlog grooming, dev-org carries out its own split and section proposals, without waiting for the owner (issue #2147). On a later idle pass, a standing split proposal that `dev-org approve` would accept is carried out as BOARD-R30 says, and journaled as `split.carried_out`. One that approve would refuse is replaced by a new proposal. A proposed missing section is written into the issue, with `ready`, once the issue so written passes `dev-org ready-check`; that is journaled as `backlog.groom_applied`. An issue labelled `needs:human` or `needs:decision`, or an epic, is never touched. The owner declines a carried-out split by closing its parts. This replaces the operator's yes of BOARD-R52 for proposals dev-org wrote itself.
Proof: `tests/test_backlog_groom.py::test_an_acceptable_split_is_carried_out_and_journaled`.

### Epics

**BOARD-R32** `target` An epic is an issue labelled `type:epic` and nothing else. Its title names an outcome someone can check. Its body has `## Outcome`, one sentence, and `## Done when`, plain bullets that say how. It has no boxes, no file list, no priority, no `ready` and no card. Today: one open epic is named by 83 issues, 49 of them open, and its outcome cannot be checked. See BOARD-E3.

**BOARD-R33** `target` The children of an epic are the issues whose first line names it, less those closed as not planned. dev-org must keep the epic's progress block true. It opens with the bold `<done> of <total> done`, then `Last change on <date> at <time> <zone>:` and what changed. That is `#11 is done.`, `was added.`, `was reopened.` or `left the epic.` One box follows for each child, with number and title, in number order. It writes within 10 seconds of a child's change, and only between its two markers. A body with no markers gets them, with the block, at its end, once; with one marker only, dev-org writes nothing, and `dev-org show 10` says the markers are broken. Today: children are found by a text search, and no progress is shown. See BOARD-E3.

**BOARD-R34** `target` An epic holds at most eight open children, a first guess, so its list fits one glance on a phone. dev-org holds no child back for it. Above eight, the progress line reads `**1 of 10 done.** 9 open, over the cap of 8.` before `Last change`, and `dev-org show` says the same. See BOARD-E3.

**BOARD-R35** `target` Only the operator closes an epic, and dev-org never closes or reopens one. When the last child is done, dev-org writes the `epic-done` comment once: `**All 6 slices are done.** Closing epic #10 is yours.`, or `**The one slice is done.**` for one, then its hidden line. The progress line then reads `**6 of 6 done.** Closing the epic is yours.` before `Last change`. An epic closed with open children keeps them: their epic line still names it, and `dev-org show` says `epic #10 is closed`. Today: dev-org's own repository refuses a pull request that would close an epic with open children, and a workflow reopens such an epic with a comment. Both belong to that repository, not to the product, and they stay. See BOARD-E3.

### Priority and iterations

**BOARD-R36** `target` There is one priority scale: the labels `prio:1`, `prio:2` and `prio:3`, with 1 the highest. People read `priority 2`, `--json` carries `"priority": 2`, and the project board has no priority field. Today: three scales disagree: the labels, a board field with P0 to P2, and an export that writes a missing label as P2. See BOARD-E1 and BOARD-E15.

**BOARD-R37** `target` An iteration is a GitHub milestone named `Iteration <n>`, which the operator sets. dev-org reads it for the iteration's report and copies it to the slices of a split; it never opens, closes or changes a milestone otherwise. An issue without one is picked like any other. Today: five milestones exist, set on the first 14 issues and on nothing since. See BOARD-E15.

### What dev-org never does on the board

**BOARD-R38** `target` dev-org must never do any of the following. Today: tests prove part of it. One look of the loop picks the ready issue. It leaves the epics alone, changes no `type:`, `prio:` or `area:` label and no milestone, and deletes nothing. A known breach is an epic labelled `stopped`, which the loop still treats like a slice (issue #5636). What a delivery itself writes is covered by `src/dev_org/adapters/gateway/github/tests/test_delivery_board_writes.py`, which runs `dev-org deliver` and judges every call of three endings: a complete pull request, a delivery out of time, and one that gives up. See BOARD-E13.

- Close, reopen or deliver an epic, or change its title, labels or text outside the progress block.
- Set, change or take off a `type:`, `prio:` or `area:` label or a milestone, except to copy them to the slices of an approved split.
- Add `ready` on its own (OD-BOARD-3), or take `ready` off. Two exceptions: an issue with a fault loses it (BOARD-R43), and so does an issue split into parts that do not keep it (BOARD-R49).
- Delete an issue, a comment or a label; rename a label; or take off a label that is not its own (BOARD-R12).
- Close an issue other than by merging its complete pull request (DEL-R4).
- Read the project board to decide, or take a dragged card as an order.
- Change a title, or text it did not write. There are four exceptions to the rule that dev-org changes only text it wrote, and no others. It ticks the box of a checked criterion, and carries out a split the operator approved. It keeps its own block between its markers in an epic (BOARD-R33), and the block of changed files on an issue (BOARD-R47).

## When things go wrong

**Example BOARD-E11.** Variant `empty`, with no issue written yet: the board of a new project, 40 columns; a true nothing is six zeros, never a missing board. Status: target.
<!-- not run: target example; today the product neither makes nor keeps a project board -->
```text
example/shop
0 need you · 09:00 CET

Needs you · 0

Running · 0

Checking · 0

Ready · 0

Waiting · 0

Done · 0
```

**BOARD-R39** `target` When GitHub's open issues cannot be read, the loop may pick from a copy it can trust, as ADR-DEV-046 decided, and tries the copies in this order. First the kept copy of the last good read of the open issues, while it is at most 2 hours old. Then the stored tasks of dev-org's own backlog, while the newest stored change is at most 6 hours old and an open task remains. Each pick from a copy is written to the journal with the copy's age. When neither copy can be trusted, because it is missing, too old, empty or unreadable, the loop picks nothing and waits for GitHub. Commands that need the board follow CLI-R18 and exit with code 3. When only a write fails, deliveries go on, and the write is tried again at every look. An issue is not picked while a label write for it is outstanding. Either way the stamp stops at the last good write, and `--json` shows a card that is behind as `"in_step": false`. Today: the dry run prints "board unreachable here" and exits with code 1. See BOARD-E12.

**Example BOARD-E12.** The stamp, and the cards that differ from BOARD-E1, in seven variants of the story. Status: target.
<!-- not run: target example; today the project board is not kept -->
```text
loop-stopped, seen at 09:31
  stamp  loop stopped: 2 need you · 09:31 CET
  #13    Running   ● running on after the stop, attempt 1
  #17    Ready     ○ ready, loop stopped
no-credit, seen at 09:34
  stamp  LOOP PAUSED: 3 need you · 09:34 CET
  #13    Waiting   … waiting for the loop to start again
  #17    Ready     ○ ready, loop paused
quiet, seen at 09:41
  stamp  2 need you · 09:41 CET
  #13    Running   ‖ quiet since 09:30, attempt 1
  #17    Running   ● running since 09:31, attempt 1
log-down, seen at 09:31
  stamp  LOG DOWN: at least 2 need you · 09:30 CET
checks-red, seen at 09:28:40, then at 09:29:10
  stamp  2 need you · 09:28 CET
  #12    Ready     ✗ failed at 09:28: checks on PR #22
  stamp  2 need you · 09:29 CET
  #12    Running   ● running since 09:29, attempt 2
board-writes-fail, seen at 09:31
  stamp  2 need you · 09:30 CET
github-down, seen at 09:31
  stamp  2 need you · 09:28 CET
```

How to read it: the loop is stopped from 09:26:10, when the operator asked. It starts and merges nothing, but #13 runs on after the stop (DEL-R19). So the loop's process lives, and it keeps the board true (BOARD-R21): the stamp is new, and #17, marked ready at 09:30:20, stands in `Ready`, held by the stop. When #13's attempt ends, the process exits, and from then on the stamp grows old. In `no-credit` the stamp counts 3, and `Needs you` still holds 2 cards: the third is the loop, which has no card. #13 waits, its work kept (DEL-E10).

In `log-down` the stamp copies line 1 of `dev-org status` word for word (BOARD-R3), so it says `at least 2`, as CLI-E18 does. The loop counts from the events it keeps on the hub (DEL-R29), so every card stays true. In `checks-red` the failed card stands in `Ready`, because the loop moves next, and #17 is not yet marked ready. Attempt 2 runs beside #13, though both expect `shop/templates/cart.html`: a later attempt needs only a free place (DEL-R15). When GitHub cannot be written from 09:30:30, the stamp shows the last good write, at the look of 09:30. When GitHub has not answered since 09:29, the last good write is from the look of 09:28. Every card says what it said then, and `dev-org status` names the board as stale or unreachable.

**BOARD-R40** `target` When the operator marks an issue ready and the parser finds a fault, dev-org writes a `not-a-slice` comment. Its first line is `**Not started.** #<n> is marked ready, but it is not a slice:`, and under it stand the words of each fault, as `- <words>`, in the order of BOARD-R6. Then comes the part of the template that the first fault concerns, written as it should be. The hidden last line carries the codes, as `<!-- devorg:not-a-slice no_files -->`. dev-org writes a new one only when the codes differ from the newest such line on the issue. Today: such an issue is passed over without a word. See BOARD-E13.

**Example BOARD-E13.** Variant `no-file-list`: the comment dev-org writes at its first look after the operator marks #17 ready at 09:30:20. Status: target.
<!-- not run: target example; today such an issue is passed over without a word -->
```markdown
**Not started.** #17 is marked ready, but it is not a slice:
- no list of files

Under `## Expected files` it has one line of prose, not one path on each line:
"`shop/mail.py`, the confirmation template and a test."
Written like this, the loop picks #17 at its next look:

    ## Expected files
    - shop/mail.py
    - tests/test_mail.py

Add one line for each further file.

<!-- devorg:not-a-slice no_files -->
```

How to read it: the card stays in `Waiting` with `… waiting: no list of files`, and `dev-org next` says the same (CLI-E17). dev-org does not mend the text, because it did not write it.

**Example BOARD-E14.** Variant `three-fails`: the note dev-org writes on #13 at 09:40:05, when its third attempt fails. Status: target.
<!-- not run: target example; today the note says less, and no strongest engine follows by rule -->
```markdown
**Stopped.** #13 failed 3 of 3 attempts. dev-org now tries once more,
with its strongest engine. Nothing is asked of you.
The last one failed its local checks: `test_price_has_two_decimals` failed.

Attempt 1 changed nothing. In attempt 2 the engine process ended.
Attempt 3 committed its work, and its local checks failed on 2 Dec at 09:40 CET.
Its branch `devorg/13-two-decimal-prices` is pushed, so the work can be read.

If the next attempt fails too, #13 is set aside for the daily report,
and the other work goes on.

<!-- devorg:stopped -->
```

How to read it: no pull request is open, so the note stands on the issue (BOARD-R23). #13 gets the label `stopped`, not `needs:human`, and its card reads `… waiting: one more try follows`. When attempt 4 fails at 09:50:17 (DEL-E12), a note of kind `set-aside` follows. The card then reads `… waiting: set aside`. The operator may fix the cause and run `dev-org deliver 13`, but nothing waits for it.

**BOARD-R42** `target` An edit to an issue while an attempt runs must not change that attempt: it goes on with the text it started with. dev-org notices the edit at its next look and writes one line in the log, under the event `issue.edited`, which the log page owns. When `ready` was taken off, or the issue was closed, the attempt ends at once, as `dev-org stop <issue>` ends one. Its work stays on its branch (DEL-R37), and the log line says which of the two happened. It asks nothing, because the person's change is the answer: the card goes to `Waiting` with `… waiting: not marked ready`, or off the board. An edit by anyone but the operator or dev-org also holds the next attempt (BOARD-R13). The pull request reads the criteria from the issue when it is written, and says so when they changed after the attempt started; the commits page owns those words. Today: a delivery reads the issue as it starts, and no later edit is noticed.

## For programs

**BOARD-R41** `target` `dev-org show <issue> --json` prints one `dev-org.issue.v1` object, whose common fields the command-line page owns. It must carry the fields of this table, which come from the board, with the values the rules of this page give. A fact that cannot be known is `null`, never a guess. On an epic `form` is `null`, because the parser reads no epic. Today: `ready-check --json` gives `external_id`, `ready` and `missing`, and only `ready` and `missing` for an issue that does not exist. See BOARD-E15 and BOARD-E16.

| Field | Value | When it cannot be known |
|---|---|---|
| `type` | `"delivery"` or `"epic"` | `null`, with the fault `no_type` |
| `labels` | the labels, sorted | never: without GitHub the command exits 3 |
| `priority` | 1, 2 or 3 | `null`, with the fault `no_priority` |
| `epic`, `milestone` | the epic's number; the milestone's name | `null`: there is none |
| `closed_as`; `marked_ready` | `"completed"` or `"not_planned"`; `true` or `false` | `null` while it is open; never |
| `form.faults`, `form.notes` | lists of `{"code", "words"}`, codes from BOARD-R6 | `[]`: there is none |
| `form.criteria` | a list of `{"n", "ticked", "text"}` | `[]`, with a fault |
| `form.expected_files`, `form.depends_on` | a list of paths; a list of numbers | `[]`, with a fault unless `- nothing` |
| `board.column`, `board.now` | the card as GitHub holds it | `null`: no card, or the board cannot be read |
| `board.in_step` | whether the card agrees with BOARD-R18 | `null`: no card, or the board cannot be read |
| `proposed` | the newest proposal, as in BOARD-E16 | `null`: nothing is proposed |
| `children` | on an epic: `{"done", "total", "open", "cap", "issues"}`, with `issues` a list of `{"issue", "title", "done"}` in number order | `null` on any other issue |

**Example BOARD-E15.** The fields this page owns in `dev-org show 13 --json` at 09:31; one line, wrapped here. Status: target.
<!-- not run: target example; the product has no show command yet -->
```json
{"schema": "dev-org.issue.v1", "issue": 13,
 "title": "Prices show two decimals everywhere", "state": "running",
 "type": "delivery", "labels": ["prio:2", "ready", "type:delivery"],
 "priority": 2, "epic": 10, "milestone": "Iteration 1", "closed_as": null,
 "marked_ready": true, "proposed": null, "children": null,
 "form": {"faults": [], "notes": [], "depends_on": [],
  "criteria": [
   {"n": 1, "ticked": false, "text":
    "Every price on the product, cart and order pages has two decimals."},
   {"n": 2, "ticked": false, "text":
    "A whole amount shows two zeros: `49.00`, never `49`."},
   {"n": 3, "ticked": false, "text":
    "One function formats every price; a test covers 49, 49.5 and 49.999."}],
  "expected_files": ["shop/money.py", "shop/templates/product.html",
   "shop/templates/order.html", "shop/templates/cart.html",
   "tests/test_prices.py"]},
 "board": {"column": "Running", "now": "● running since 09:21, attempt 1",
  "in_step": true}}
```

**Example BOARD-E16.** The `proposed` object in `dev-org show 16 --json` at 09:31; wrapped here. Status: target.
<!-- not run: target example; the product has no show command yet -->
```json
{"kind": "split", "asked_at": "2026-12-01T15:40:24Z", "attempt": 1, "pr": 19,
 "local_checks": "failed",
 "criteria": [{"n": 1, "verdict": "claimed"}, {"n": 2, "verdict": "claimed"},
  {"n": 3, "verdict": "not_met"}, {"n": 4, "verdict": "not_met"}],
 "parts": [
  {"part": 1, "issue": 16, "criteria": [1, 2], "keeps_pr": 19,
   "depends_on": []},
  {"part": 2, "issue": null, "criteria": [3, 4], "keeps_pr": null,
   "title": "The order spreadsheet has one row for each order line",
   "depends_on": [16],
   "expected_files": ["shop/export.py", "tests/test_export.py"]}],
 "read_first": "dev-org show 16", "answer_with": "dev-org approve 16"}
```

`read_first` and `answer_with` have the shape of `needs` in CLI-E21: a string or `null`, and a string. `kind` is `split` or `finish`; `verdict` is `checked`, `claimed`, `not_met` or `unknown`, the values the pull-request page uses. A part takes the issue's priority, so it names none. After the yes, `proposed` stays with an `"approved_at"` time, and `issue` of part 2 is 23.

Stable within `v1`: the field names and their types, the state words and the six column names. So are the fault codes, the label names, the comment kinds with their hidden last lines, the two progress markers, and the grammar of BOARD-R4. A closed list may get a new value, so a program must accept one it does not know. Free to change, each with its example in the same pull request: the words of a fault and of a label's description. So are the words of `Now` after the state word, and of a comment after its first bold words.

An issue with faults is a true answer, so `dev-org show` and `dev-org next` exit with 0. `dev-org show 21`, a pull request, and `dev-org show 99`, no issue, say so and exit with 1. `dev-org approve` exits with 1 when nothing is proposed, when a question waits instead (it names `dev-org answer`), or when a split stopped half way; run again, it goes on.

## Today

The numbers come from dev-org's own repository as saved on 3 December 2026 at 23:15 CET. The behaviour comes from the code at commit `b87de61`; where the newest main branch differs, the sentence says so. The [status page](../status.md) tells the whole of today's path.

| This page requires | Generation 1 does |
|---|---|
| One template and one strict parser, with files as a list of paths (BOARD-R4) | No template, and 39 sets of headings in 185 issues. All 14 "Expected files" sections are prose, which the parser refuses; it accepts two other issues by mistake. |
| Ready: marked, a slice, dependencies done (BOARD-R13) | On the newest main branch 0 of 50 open issues can be picked: 50 lack `ready`, 48 lack a file list it can read, 10 wait for an open issue. A dependency is written in three ways. |
| Work out of time kept under a tag, and its issue picked again (BOARD-R28) | `partial` and `needs:split` are on 2 pull requests, both closed unmerged. No issue was split. Of the 13 pull requests that ran out of time, 11 were merged anyway. |

## Decisions

> **Settled decision OD-BOARD-1.** Whether labels or board columns are the switch.
> Settled by the owner on 4 December 2026: the default.
> Default: labels. The issue carries all that steers; the board is a display that dev-org keeps, and a dragged card is put back.
> Alternative: the `Ready` column is the switch, as the owner first asked; dev-org then reads the board at every look.
> Depends on it: BOARD-R1, BOARD-R21, BOARD-R38, BOARD-E6.

> **Open decision OD-BOARD-2.** Lines in the body, or GitHub's own sub-issues and dependency links.
> Default: lines in the body (`Part of epic #10`, `## Depends on`), which any client, any saved copy and a board made of files can show. Today's issues say `Blocked by`.
> Alternative: GitHub's links are the source, and the body lines go. The phone then shows a progress bar and a "blocked" mark by itself. Whether dev-org's own identity may set them is not verified.
> Depends on it: BOARD-R4, BOARD-R13, BOARD-R33, BOARD-E2, BOARD-E3.

> **Settled decision OD-BOARD-3.** Who may mark an issue ready. It is one question with OD-BOARD-10: whether routine work waits for the operator.
> Settled by the owner on 4 December 2026: the default.
> Default: the operator only; dev-org adds `ready` only to the slices of a split the operator approved. Its cost: nothing starts that the operator has not marked, so a night with no slice marked ready delivers nothing.
> Alternative: dev-org marks an issue ready itself once it is a slice, so that nothing waits for the operator's go. Its cost: a wrong slice runs once, with its engine time, before the operator sees it; the operator holds one back with `needs:human`. The guard on whose text reaches the engine (BOARD-R13) then needs another way to know a text is the operator's.
> The owner's words on 2 December: "start delivering immediately [...] without asking"; each new issue goes where "the work loop actually picks them up". And in the owner's handover note: "[The owner] reads the board and the issue comments and steps in [...] if [the owner] wants to."
> Depends on it: BOARD-R13, BOARD-R31, BOARD-R38, BOARD-E6, OD-BOARD-10.

> **Open decision OD-BOARD-4.** Whether an iteration is a milestone.
> Default: yes, a milestone `Iteration <n>` that the operator sets. An epic is an outcome, with a cap on its open children.
> Alternative: one epic collects the slices of an iteration, with no cap.
> Depends on it: BOARD-R34, BOARD-R37, GEN-R4, GEN-R6, GEN-E1, GEN-E3.

> **Settled decision OD-BOARD-5.** How an issue chooses its engine.
> Settled by the owner on 12 December 2026: the alternative. The owner's words: "The choice of engine should be made dynamically, by task." With them, the owner split the work: OpenCode with an inexpensive model implements most issues, and dev-org calls Claude Code to diagnose and fix when it is stuck. The aim behind it: engines live side by side, talk to each other, and talk to sessions outside dev-org when they need to, through dev-org's own messages (#334).
> Default: a label `engine:<name>`, set by the writer or the operator, runs the issue on that engine, and `dev-org deliver <issue> --engine <name>` sets it for one delivery. An issue without the label runs on the engine the settings name. The template still has no `Size:`, `Parallel:` or `Executor:` line, and such lines are not read.
> Alternative: the loop chooses by itself, for example Claude Code for planning, review, slices marked hard and finding why dev-org is stuck, and OpenCode with a cheap model for routine slices.
> The owner's words on 2 December: "routing by difficulty and risk (DeepSeek routine slices; Claude Code planning, hard tasks, reviews, self-improvement)", and each issue carries "size, parallelisable yes/no, and an 'executor' tag". Cost of the alternative, now taken: a rule for choosing that must be measured before it is trusted. The operator can still name the engine for one delivery with `--engine`. Today: every attempt runs on the engine the settings name; #284 lets Claude Code deliver, and #729 calls it when dev-org is stuck.
> Depends on it: BOARD-R4, BOARD-R9, BOARD-R11, BOARD-E5, GEN-R45, DEL-R41, and the options of `dev-org deliver` on the command-line page.

> **Open decision OD-BOARD-6.** Whether the counts of a slice are a gate or a note.
> Default: a note. An issue over a count is shown as large, and may still be picked; generation 1's data says the count of criteria foretells running out of time only weakly. A missing priority is still a fault.
> Alternative: a gate, so such an issue cannot be ready. Apart from that, a missing priority could sort last, as today.
> Depends on it: BOARD-R5, BOARD-R6, BOARD-R10, BOARD-R13, BOARD-R26, BOARD-E8, and #16 of the story, which was picked with four criteria.

> **Open decision OD-BOARD-7.** Whether a reply on the issue is an answer.
> Default: no. The operator answers with `dev-org answer` or by voice, or replies and then takes `needs:human` off by hand.
> Alternative: a reply from the operator's own login takes the label off by itself, so the GitHub app alone is enough to answer.
> The question reaches the phone as a GitHub notice, so under the default a reply there needs a second step. The owner reads the board and the issue comments and steps in there, and asked that "only real decisions reach a human" (2 December). Cost of the alternative: a reply meant as a remark, not an answer, starts the next attempt.
> Depends on it: BOARD-R12, BOARD-R24, BOARD-E7.

> **Open decision OD-BOARD-8.** Whether an issue that waits rises in the order.
> Default: no. The order is priority, then issue number, so the top card of `Ready` is the next pick and `Now` can say why in one line.
> Alternative: aging, as ADR-DEV-023 decided, with a step measured in days, not in looks; `Now` then shows the raised priority, as in `○ ready, priority 3 raised to 2`.
> Depends on it: BOARD-R15, BOARD-R19, BOARD-R22, BOARD-E6.

> **Open decision OD-BOARD-9.** Which columns the project board has.
> Default: six, `Needs you`, `Running`, `Checking`, `Ready`, `Waiting` and `Done`.
> Alternative: the five of the old specification (`Ready`, `In progress`, `Blocked`, `In review`, `Done`), or today's three, kept true by dev-org.
> Depends on it: BOARD-R2, BOARD-R17, BOARD-R18, BOARD-R22, BOARD-E1, BOARD-E6, BOARD-E11, BOARD-E12.

> **Settled decision OD-BOARD-10.** Whether a split waits for the operator.
> Settled by the owner on 4 December 2026: the default. Settled again by the owner on 11 December 2026, as the code does. A delivery out of time is tagged, its draft closed, and its issue picked again without waiting (BOARD-R28, GIT-R31). Only a split the operator asked for waits for the yes (BOARD-R49).
> Default: yes. dev-org proposes, and `dev-org approve 16` carries it out.
> Alternative: dev-org carries out a proposal that meets BOARD-R29 at once and writes the note as news; the operator undoes it by editing the issues. The owner has asked that only real decisions wait for a person: "only real decisions reach a human" (2 December).
> Cost of the default: every delivery that runs out of time waits for a yes at a terminal, since a split is not taken by voice. Today that would be 13 of 37 pull requests, about one in three (BOARD-R26). Cost of the alternative: a poor split runs before the operator reads it, and the operator mends it by editing the issues. This is one question with OD-BOARD-3.
> Depends on it: BOARD-R28, BOARD-R30, BOARD-R31, BOARD-E8, BOARD-E9, BOARD-E16, OD-BOARD-3.

> **Open decision OD-BOARD-11.** Whether a policy label still holds an issue back.
> Default: no. The label informs, and a change in a protected class waits for the operator at the merge (DEL-R22).
> Alternative: as today, `area:policy` holds the issue before any engine runs, and `Now` reads `… waiting: policy, needs your go`.
> Depends on it: BOARD-R9, BOARD-R11, BOARD-E5.

> **Settled decision OD-BOARD-12.** Whether an issue gets a written plan before work starts.
> Settled by the owner on 4 December 2026: the default.
> Default: no planning step in this generation. The writer of a slice plans, in `## Why` and the criteria.
> Alternative: before the first attempt, a planning session posts a `plan` comment on the issue: the alternatives, the choice with reasons, and the proposed slices. The delivery goes on without waiting.
> The owner asked for the alternative on 2 December: "Planning phase before an issue starts: explore alternatives, choose with reasons, break into slices with acceptance criteria; design up front instead of fixing after implementation." Cost of the default: no engine time before the attempt, and a poor design shows only in the attempt or its review. Cost of the alternative: one more engine session for each slice, at most one attempt's 30 minutes; how long a plan takes is not measured yet.
> In a generation's build, the slices are written before the build starts (GEN-R47). Under the default the generations page names who writes them; a planning session would make that writer an engine, on the record.
> Depends on it: BOARD-R4, BOARD-R23, BOARD-R29, GEN-R47.

> **Open decision OD-BOARD-13.** Whether an issue takes the priority of the work that waits for it.
> Default: no. The order is the issue's own priority, then its number (BOARD-R15).
> Alternative: inheritance, as an earlier delivery built. An issue that higher-priority work depends on takes that priority, so a `prio:1` issue never waits behind every `prio:2` issue for its own `prio:3` dependency. `Now` then shows the raised priority.
> Depends on it: BOARD-R15, BOARD-R19, BOARD-R22, BOARD-E6, OD-BOARD-8.

> **Settled decision OD-BOARD-14.** When dev-org may ask the owner.
> Settled by the owner on 25 December 2026: the default.
> Default: only for a decision that is the owner's: a question about the goal, an approval, money, access or deletion. When the machinery gives up on an issue, dev-org labels it `stopped` and tries once more with the strongest engine. If that fails too, dev-org sets the issue aside for a daily report, and the other work goes on.
> Alternative: as before, the operator is asked after three failed attempts, and whenever another step gives up.
> Why: from 11 to 25 December 2026, `needs:human` was set 179 times, and 127 of 179 were machinery that gave up. None of those was a question of judgement. The count comes from `docs/research/autonomous-development-organizations.md` on the branch `claude/autonomy-research`.
> Cost of the default: work that was set aside can pile up unseen, so the daily report must give its number.
> The sign that it is wrong: the count of work set aside grows three days in a row. The owner then takes the decision up again.
> It leaves OD-BOARD-3 and OD-BOARD-10 as they are. Where another page still says that used-up attempts need the operator, this decision wins until that page follows.
> Depends on it: DEL-R14, DEL-E12, BOARD-R9, BOARD-R12, BOARD-R18, BOARD-R23, BOARD-E14, OD-DEL-5.

## How this page is checked

- **The fixture.** A stand-in for GitHub holds the story's issues, labels, milestones and comments, and a project board with the fields `Status` and `Now`. It is the board folder and the pull-request folder of GEN-R44, and it records every write and who made it. The clock that stands still (GEN-R44) gives the times. At each time an example shows, the test sets the clock and makes the loop look once, with `dev-org start --once`. No test touches a real board (DEL-R38). The bodies follow the template, with the criteria of BOARD-E2, BOARD-E4 and BOARD-E8, and these files:

| Issue | Expected files |
|---|---|
| #11 | `shop/cart.py`, `shop/templates/cart.html`, `tests/test_cart.py` |
| #12 | `shop/templates/cart.html`, `tests/test_cart.py` |
| #13 | the five of BOARD-E2 |
| #14 | `shop/static/checkout.js`, `tests/test_checkout.py` |
| #15 | `shop/payment/`, `tests/test_payment.py` |
| #16 | `shop/export.py`, `shop/templates/orders.html`, `tests/test_export.py` |
| #17 | `shop/mail.py`, `shop/templates/mail/confirmation.txt`, `tests/test_mail.py` |

- **Board examples** (BOARD-E1, BOARD-E6, BOARD-E11). The fixture plays the story or the variant to the time in the caption. A small renderer in the test prints the stand-in's board: the project and the stamp. Then it prints each column the example shows, with its count and its cards in the stand-in's order. One blank line stands between columns. A title line longer than 40 characters is cut to 39, loses a trailing space and gets `…`. The result must match character for character.
- **Variants** (BOARD-E12). Each block opens with `<variant>, seen at <time>`. Then come the stamp and each card that differs from BOARD-E1: two spaces, `stamp` or the number padded to 7 characters, the column padded to 10, then the stamp or `Now`.
- **Bodies** (BOARD-E2, BOARD-E3, BOARD-E5). The fixture holds BOARD-E2 and BOARD-E3 byte for byte. The parser must find BOARD-E2 a slice and give the `form` object of BOARD-E15, and BOARD-E5 must give its five codes in order. The JSON examples (BOARD-E15, BOARD-E16) are parsed, and every field shown must be there with that value. For each code of BOARD-R6 one more body is made from BOARD-E2 by breaking one thing, and it must give that code alone.
- **Comments** (BOARD-E4, BOARD-E7, BOARD-E8, BOARD-E10, BOARD-E13, BOARD-E14). After the event in the caption, the newest comment by dev-org on that issue must equal the example, and the label change of BOARD-R23 must come in the same step.
- **The split** (BOARD-E8, BOARD-E9, BOARD-E10, BOARD-E16). The scripted engine of GEN-R44 answers the question of BOARD-R28 with the proposal of BOARD-E16. `dev-org approve 16` must then make #23 with the body of BOARD-E9. A second test stops the stand-in after #23 is made and runs the command again: nothing is made twice.
- **Movement** (BOARD-R18, BOARD-R20). After every event of the story and its variants, the test moves the clock 10 seconds, and after each change by hand 60 seconds. Each card must then stand where BOARD-R18 puts it, and BOARD-E12 must list the stamp and the cards as the stand-in holds them. A test also drags a card and expects it back.
- **Never** (BOARD-R1, BOARD-R38). After the story and every variant, the stand-in's list of writes holds none of the forbidden kinds, and no answer about the project board changed a pick.
- **On a real phone.** No test can show how the GitHub app draws a card. Once for each generation a person opens the reference board in the app. They note whether it shows the stamp, one column at a time and `Now`, and keep a screen capture with the iteration report.
