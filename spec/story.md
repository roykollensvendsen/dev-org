# The reference story

All examples in this specification use one invented project on one morning,
so examples on different surfaces can be compared line by line. The story is
also a fixture the product runs against, so an example becomes a test. The
same project is the task set that compares one generation of dev-org with the
next.

This page gives the project, its issues, the timeline of the day, what
happened earlier, the named variants and the limits in force. A fact about
the story belongs here. A surface page shows how that fact looks there. The
words used here are defined in [Words, states and marks](vocabulary.md).

## The project

- A small web shop: the repository `example/shop` on GitHub. Its main branch
  is `main`, at commit `2f6a1c9` when the day starts.
- One operator, who is also the owner.
- dev-org runs on the operator's own machine, the hub. The installed program
  is version `1.0.0`: generation 1, numbered as
  OD-GEN-9 proposes. Before an example is compared, the version it prints is
  replaced by the version under test, as a commit hash is (see "How the story
  is used as a fixture").
- The engine is OpenCode `2.4.3`, with the model `deepseek-v4-flash`, on the
  node `local`.
- The project's own checks are `make check`. The settings file of the story
  is shown on the delivery page (DEL-E16).
- On GitHub dev-org acts under its own identity, shown as `dev-org-app[bot]`.
- The local time zone is CET, one hour ahead of UTC. The day is Wednesday
  2 December 2026. In `--json`, 09:31:00 CET is `2026-12-02T08:31:00Z`.
- The loop did not run overnight. The operator starts it at 09:00.

## The issues

One epic and seven issues. Each title is an outcome someone could check. The
short name is what voice says and what the branch is made from (GIT-R1).

| Issue | Title | Short name | Priority | State at 09:31 |
|---|---|---|---|---|
| #10 | Checkout a customer can trust (epic) | | | open, 1 of 6 done |
| #11 | The cart total includes shipping | cart total shipping | 1 | done: pull request #21 merged 09:20 |
| #12 | An empty cart says so instead of showing a blank page | empty cart message | 1 | checking: pull request #22 waits for checks |
| #13 | Prices show two decimals everywhere | two-decimal prices | 2 | running since 09:21, attempt 1 |
| #14 | Checkout keeps the cart when the connection drops | cart kept when offline | 2 | waiting: depends on #12 |
| #15 | Choose between card and invoice at checkout | card or invoice | 2 | needs you: which payment provider? |
| #16 | Orders can be exported as a spreadsheet | orders export | 3 | partial: out of time yesterday, draft pull request #19, must be split |
| #17 | The order confirmation e-mail shows the delivery date | delivery date email | 3 | ready, not started; next to be picked |

The epic #10 carries only the label `type:epic`. Its children are the issues
whose body starts with `Part of epic #10`: #11 to #15 and #17. #16 names no
epic, so the epic counts six children and reads "1 of 6 done" at 09:31. The
children carry the milestone `Iteration 1`.

Every other issue carries `type:delivery` and one priority label, `prio:1`,
`prio:2` or `prio:3`. #11 to #16 also carry `ready`. #15 carries
`needs:human`, and #16 carries `needs:split`. #17 has no `ready` until the
operator adds it at 09:30:20.

The operator added every `ready` label of the story. Nobody but the operator
and dev-org has edited a body, and nobody else has commented. So the text of
each issue may reach the engine, as the delivery page requires.

What each body lists, as the parser reads it:

| Issue | Criteria | Expected files | Depends on |
|---|---|---|---|
| #11 | 3, in the words of GIT-E5; tests `test_cart_total_includes_shipping`, `test_cart_page_shows_a_shipping_line`, `test_free_shipping_at_the_limit` | `shop/cart.py`, `shop/templates/cart.html`, `tests/test_cart.py` | nothing |
| #12 | 2; tests `test_empty_cart_message`, `test_empty_cart_links_to_the_shop` | `shop/templates/cart.html`, `tests/test_cart.py` | nothing |
| #13 | 3, in the words of BOARD-E2 | `shop/money.py`, `shop/templates/product.html`, `shop/templates/order.html`, `shop/templates/cart.html`, `tests/test_prices.py` | nothing |
| #14 | 2 or 3; their words are not fixed yet | `shop/static/checkout.js`, `tests/test_checkout.py` | #12 |
| #15 | 2 or 3; their words are not fixed yet | `shop/payment/`, `tests/test_payment.py` | nothing |
| #16 | 4, in the words of BOARD-E8 | `shop/export.py`, `shop/templates/orders.html`, `tests/test_export.py` | nothing |
| #17 | 2 or 3; their words are not fixed yet | `shop/mail.py`, `shop/templates/mail/confirmation.txt`, `tests/test_mail.py` | nothing |

#11, #12 and #13 all expect `shop/templates/cart.html`. That is why they run
one after another this morning: a ready issue is held while a running
delivery expects one of its files (DEL-R15). #13 and #17 share no file. #16
has four criteria, one more than a slice should have, so it was picked
yesterday as a large slice with a note (OD-BOARD-6).

Branches and pull requests:

| Issue | Branch | Pull request at 09:31 |
|---|---|---|
| #11 | `devorg/11-cart-total-shipping` | #21, opened 09:11:48, merged 09:20:02 by rebase; the branch is gone |
| #12 | `devorg/12-empty-cart-message` | #22, opened 09:20:40, waits for checks |
| #13 | `devorg/13-two-decimal-prices` | none yet |
| #15 | `devorg/15-card-or-invoice` | none; nothing is committed |
| #16 | `devorg/16-orders-export` | #19, a draft, labelled `partial` and `needs:split`, opened yesterday at 16:40:24 |
| #17 | `devorg/17-delivery-date-email` | not made until an attempt starts |

Commits of the story:

| Commit | Issue | Time | Subject | Files |
|---|---|---|---|---|
| `5b0e9a4` | #11 | 09:06:40 | `feat: Add shipping to the cart total` | 3 |
| `8c1d2e7` | #11 | 09:10:15 | `test: Cover a cart that qualifies for free shipping` | 1 |
| `9a4c7d2` | #12 | 09:19:40 | `fix: Show a message when the cart is empty` | 2 |
| | #13 | 09:27:55 | `fix: Format every price with two decimals` | 4 |
| `7be2c05` | #16 | yesterday 16:39:35 | `chore: Keep unfinished work on orders export`, dev-org's own commit of the work the engine left | 2 |

The hashes of #11 are those on `main` after the merge by rebase. On the
branch, its newest commit was `d94b6f0`. The branch of #16 holds three
commits, the newest made by dev-org.

## The timeline of the day

Local time. The last column is the word the log writes for each event; the
log page owns the lines.

| Time | What happens | The log's word |
|---|---|---|
| 08:31:10 | The operator starts #15 by hand with `dev-org deliver 15`. The loop is not running. Attempt 1 starts: opencode, deepseek-v4-flash, local. | `picked`, `started` |
| 08:50:00 | The session on #15 stops to ask the operator a question. Attempt 1 ends as `stopped` after 18m 50s, with nothing committed. dev-org labels #15 `needs:human` and writes the question on the issue (BOARD-E7). | `engine done`, `stopped`, `NEEDS YOU` |
| 09:00:00 | The operator starts the loop. | `loop started` |
| 09:00:05 | The loop picks #11: priority 1 and the lower number of the two, ready, nothing it depends on is open. | `picked` |
| 09:00:07 | Attempt 1 on #11 starts: engine opencode, model deepseek-v4-flash, node local. The branch is made from `main` at `2f6a1c9`. | `started` |
| 09:01:05 | The loop says why nothing more starts: #12 and #13 share files with #11. | `idle` |
| 09:01:30 | The engine edits files for #11: 4 edits in 3 files, the last at 09:06:20. | `edited` |
| 09:06:40 | Commit on #11: `feat: Add shipping to the cart total` (3 files). | `committed` |
| 09:08:30 | The engine edits `tests/test_cart.py`. | `edited` |
| 09:10:15 | Commit on #11: `test: Cover a cart that qualifies for free shipping` (1 file). | `committed` |
| 09:10:50 | The engine's turn ends after 10m 43s, with 2 commits. It reports that it used 41k tokens and USD 0.12; dev-org shows them as claimed. From here no model runs for #11. | `engine done` |
| 09:11:30 | The project's own checks pass on the hub, in 38s. | `checks passed` |
| 09:11:45 | The branch is pushed. Its newest commit is `d94b6f0`. | `pushed` |
| 09:11:48 | Pull request #21 is opened for #11. No model runs while it waits. | `PR opened` |
| 09:12:05 | The loop picks #12. Attempt 1 starts at 09:12:07. | `picked`, `started` |
| 09:13:05 | #13 waits: it shares files with #12. | `idle` |
| 09:13:20 | The engine edits files for #12: 4 edits in 2 files, the last at 09:18:00. | `edited` |
| 09:19:30 | Checks on pull request #21 pass: 6 of 6, in 7m 42s. | `checks passed` |
| 09:19:40 | Commit on #12: `fix: Show a message when the cart is empty` (2 files). | `committed` |
| 09:20:02 | dev-org merges pull request #21 by rebase. The rule: checks green, complete, not protected. Issue #11 is closed, and the board shows done. | `merged`, `closed` |
| 09:20:03 | dev-org removes what it made for #11: the working copy, the local branch, the branch on GitHub and tmux window 11. The engine's turn on #12 ends after 7m 56s, with 1 commit. | `cleaned up`, `engine done` |
| 09:20:35 | The main branch has moved, so dev-org rebases #12 first. Its local checks pass, in 30s. | `checks passed` |
| 09:20:37 | The branch of #12 is pushed. | `pushed` |
| 09:20:40 | Pull request #22 is opened for #12 and waits for checks. | `PR opened` |
| 09:21:00 | The loop picks #13. Attempt 1 starts at 09:21:02. Its engine time runs out at 09:51:02. | `picked`, `started` |
| 09:22:00 | No other issue is ready. | `idle` |
| 09:22:10 | The engine edits files for #13: 6 edits in 4 files, the last at 09:27:31. | `edited` |
| 09:27:55 | Commit on #13: `fix: Format every price with two decimals` (4 files). | `committed` |
| 09:30:20 | The operator marks #17 ready on the board. dev-org sees it at its next look. | none |
| 09:30:40 | Last sign of life from #13: it edited `shop/templates/cart.html`. | `edited` |
| 09:31:00 | "Now" in the examples. | |

At 09:31 two things need the operator: the question on #15, and the split of
#16. One delivery runs, and two may run at once. #12 waits for its checks,
which hold no place. #17 is next to be picked, and #14 waits for #12 to
merge. One issue is done today.

## Earlier

**Yesterday, Tuesday 1 December.** The delivery of #16 ran out of its time
budget with work half done.

| Time | What happens |
|---|---|
| 16:09:30 | Attempt 1 on #16 starts: opencode, deepseek-v4-flash, local. |
| 16:39:30 | dev-org ends the engine's turn after 30m 00s: out of time. The engine reports what it used, as "What each attempt used" gives it. |
| 16:39:35 | dev-org commits the work the engine left, 2 files. The branch now holds 3 commits. |
| 16:40:13 | The local checks fail, in 38s: 2 tests failed, `test_export_has_one_row_per_order_line` and `test_order_rows_add_up_to_the_total`. |
| 16:40:20 | The branch `devorg/16-orders-export` is pushed. |
| 16:40:24 | Draft pull request #19 is opened, labelled `partial` and `needs:split`. The attempt ends as `PARTIAL`, with 2 of 4 criteria met (claimed). dev-org asks the operator to approve a split, and writes the proposal on #16 (BOARD-E8). |

#16 stays open. The proposal: #16 keeps criteria 1 and 2 and goes on from
the branch of #19. A new slice takes criteria 3 and 4, titled "The order
spreadsheet has one row for each order line", with priority 3, depending on
#16.

**This morning.** At 08:50 the session on #15 stopped with a question for
the operator. It asked: "Which payment provider should invoices use: the
card provider's own invoice product, or a separate one?" The issue is
labelled `needs:human`.

## What each attempt used

What the engine reported it used, for each attempt the examples show. The
log, `dev-org show` (row `used`) and a pull request print it as the log page
says, marked `(claimed)`, and never estimate it (LOG-R23). The scripted
engine reports these numbers as they stand. Where only a rounded form is
given, it reports that number exactly: 21k tokens is 21,000.

| Issue and attempt | Where | Engine time | Tokens | Money |
|---|---|---|---|---|
| #16, attempt 1 | yesterday | 30m 00s | 96k | USD 0.27 |
| #15, attempt 1 | this morning | 18m 44s | 58k | USD 0.17 |
| #11, attempt 1 | the base story | 10m 43s | 41,000 | USD 0.12 |
| #12, attempt 1 | the base story | 7m 56s | 30,410 | USD 0.0912 |
| #12, attempt 2 | `checks-red` | 4m 50s | 18,820 | USD 0.0571 |
| #12, attempt 2 | `review-changes` | 3m 33s | 14,300 | USD 0.0429 |
| #13, attempt 1 | `no-credit` | 12m 08s | 47,210 | USD 0.1412 |
| #13, attempt 1 | `three-fails` | 5m 28s | 21k | USD 0.06 |
| #13, attempt 2 | `three-fails` | nothing: the engine process died | | |
| #13, attempt 3 | `three-fails` | 7m 15s | 33k | USD 0.10 |
| #13, attempt 4 | `three-fails` | nothing: this engine reports no use | | |
| #13, attempt 1 | `loop-killed`, `delivery-stopped` | nothing: its turn was ended before it reported | | |

The engine time each engine reports equals its turn as dev-org measured it,
with one exception. For #15 the engine reported 18m 44s, for a turn that
dev-org measured as 18m 50s, from 08:31:10 to 08:50:00. Views show the
engine's own figure, marked `(claimed)`.

## Named variants

A variant is the base story with one change, for a failure or an empty case.
A caption names the variant it shows. Where a variant runs past 09:31, the
caption gives the time it is read.

| Variant | What is different |
|---|---|
| `empty` | A new project. The loop starts at 09:00:00 and runs, no issue is written or ready, and nothing has happened yet. The main branch holds only its first commit, from 1 December. |
| `log-down` | From 09:28:00 the log store cannot be read: "connection refused". Deliveries go on, and dev-org keeps the events on the hub. The loop is not paused. Examples read later than 09:31 see the store back at 09:36:20, with 2 kept events written in order. |
| `no-credit` | At 09:33:10 the model provider refuses #13's next request: no credit left. The engine's turn ends after 12m 08s, and the engine reports what it used, as "What each attempt used" gives it. Attempt 1 ends as `stopped`, keeping 1 commit and 1 file not committed. The loop pauses, and the pause needs the operator, as the item `loop`. #13 waits for the loop to start again. At 09:34, 3 need the operator. At 09:40:00 the operator runs `dev-org start`. The loop resumes, and attempt 2 on #13 starts at 09:40:05 from the kept work. The same look picks #17, which starts at 09:40:07. |
| `checks-red` | At 09:28:30 the checks on pull request #22 fail: 1 test failed, `test_empty_cart_message`, in 7m 50s. Attempt 1 on #12 ends as `FAILED` after 16m 23s. Attempt 2 starts at 09:29:05 on the same branch, beside #13. It commits `test: Give the empty-cart test a cart of its own` (`c3d9e12`) at 09:33:40. The engine's turn ends after 4m 50s; it reports 18,820 tokens and USD 0.0571. Its local checks pass in 36s at 09:34, and it pushes at 09:35:00. The checks on pull request #22 pass at 09:42:50: 6 of 6, in 7m 50s. dev-org merges and closes #12 at 09:43:05, and cleans up at 09:43:06. What each attempt used is in "What each attempt used". |
| `quiet` | The clock is 09:41. #13 has shown no sign of life since 09:30:40. dev-org writes `QUIET` at 09:40:40. The engine process still runs, and the attempt ends by 09:51:02 at the latest. The fixture asks for looks at 09:31:00 and 09:41:00. The look at 09:31:00 picks #17, which shares no file with #13, and it starts at 09:31:02. The look at 09:41:00 writes only the board. |
| `loop-stopped` | At 09:26:10 the operator ran `dev-org stop`. The loop is `stopped` from that moment: it starts nothing and merges nothing. The stop never cuts an attempt, so #13's attempt 1 runs on to its own end, and its line says it runs on after the stop. At 09:31 it still runs. The loop's process exits when that attempt ends. The fixture asks for a look at 09:31:00. The stopped loop picks nothing, writes the stamp and moves #17 to Ready. |
| `protected` | Pull request #22 also changes `.github/workflows/checks.yml`, in the protected class `ci`. Its checks pass at 09:28:30: 6 of 6, in 7m 50s. dev-org asks the operator for an approval. The operator approves at 09:34:50 with `dev-org approve 12`. dev-org merges and closes #12 at 09:34:52, and cleans up at 09:34:53. |
| `three-fails` | Three attempts on #13 end without a pull request. Attempt 1 changes nothing: it ends at 09:26:30. Attempt 2 starts at 09:27:05, and its engine process dies at 09:31:49. Attempt 3 starts at 09:32:05 and commits at 09:38:55. The same look picks #17, which starts at 09:32:07. Its local checks fail at 09:40:02 on `test_price_has_two_decimals`. dev-org pushes the branch at 09:40:05 and labels #13 `stopped`. Attempt 4, with the strongest engine, starts at 09:41:05 and commits at 09:49:10. Its local checks fail on the same test at 09:50:17. dev-org pushes the branch and sets #13 aside at 09:50:20, and asks the operator nothing. What each attempt used is in "What each attempt used". |
| `loop-killed` | The loop process is killed at 09:24:30. Nobody asked it to stop, so until the restart the loop is `lost`: examples read at 09:25:00 show it so. dev-org starts it again at 09:25:05. #13's attempt 1 ends as `stopped`, because the loop went down, keeping 2 files not committed. At 09:25:06 dev-org stops the one engine process it started, and leaves alone two that are not its own. Attempt 2 starts at 09:25:07. The same course stands in for a restart of the hub. The old loop's last event is #13's edit at 09:24:30, logged just before the kill. |
| `split-approved` | At 09:31 the operator runs `dev-org approve 16`. dev-org creates #23, "The order spreadsheet has one row for each order line": priority 3, `ready`, criteria 3 and 4 of #16, files `shop/export.py` and `tests/test_export.py`, depending on #16. #16 keeps criteria 1 and 2 and is ready again. #23 waits for #16 to merge. |
| `no-file-list` | Under `## Expected files`, #17 has one line of prose instead of one path on each line: "`shop/mail.py`, the confirmation template and a test." When the operator marks it ready at 09:30:20, it is not a slice. dev-org says so on #17 at its next look. #17 waits, and nothing is ready at 09:31. |
| `deliver-waiting` | At 09:31:00 the operator runs `dev-org deliver 14`. It is refused, because #14 depends on #12, which is still open. No attempt starts. |
| `board-writes-fail` | From 09:30:30 every write to GitHub fails, while reads work. Deliveries go on, and dev-org tries each write again at every look. The board stays as it was at the last good write. |
| `github-down` | Since 09:29 GitHub has not answered: "connection timed out". dev-org's own records still answer. The loop pauses, starts, pushes and merges nothing, and resumes by itself when GitHub answers. The fixture asks for a look at 09:28:00 (09:28:05 under the alternative of OD-DEL-13). It finds nothing new and writes only the board, so it is the last whose writes reach GitHub. |
| `review-changes` | At 09:31:30 the operator submits a review on pull request #22 that requests changes: "Link to the shop's products, not only to the front page", with the line comment "Use the products page here" on `shop/templates/cart.html`. At its next look, 09:32:05, dev-org starts attempt 2 on #12, on the same branch, with those words. Attempt 2 commits `fix: Link an empty cart to the shop's products`. The engine's turn ends after 3m 33s. Its local checks pass in 36s, and it pushes at 09:36:30. Attempt 1 is not counted as failed. |
| `delivery-stopped` | At 09:31:00 the operator runs `dev-org stop 13`. #13's attempt 1 ends at once as `stopped`, after 9m 58s, for the reason `stopped_by_operator`. Its work stays on its branch: 1 commit and 1 file not committed. #13 needs the operator, kind `stopped`: "stopped by you at 09:31". It is picked again only after `dev-org deliver 13`. The loop runs on, and 3 need the operator. |

## Limits in force

The limits of the delivery page, each one line in the `[limits]` table of the
settings file.

| Limit | Value | Line in `[limits]` |
|---|---|---|
| The loop looks at the board | every 60 seconds | `look_every = "60s"` |
| Engine time for one attempt | 30 minutes | `attempt_time = "30m"` |
| Failed attempts on one issue before it needs the operator | 3; a `stopped` attempt is not counted | `attempts_per_issue = 3` |
| Deliveries running at once | 2, and only when their expected files do not overlap; a delivery that is checking does not count | `running_at_once = 2` |
| No sign of life before a delivery is shown as quiet | 10 minutes | `quiet_after = "10m"` |
| Time for the local checks of one attempt | 10 minutes | `local_checks_time = "10m"` |
| Wait for the checks on a pull request | 60 minutes | `checks_time = "60m"` |

Other numbers the pages use, each a first guess that its page owns:

| Number | Value | Page |
|---|---|---|
| A slice's title | at most 60 characters | board |
| A slice's acceptance criteria | 2 or 3 | board |
| A slice's expected files | 1 to 8 | board |
| Open children of one epic | at most 8 | board |
| A card stays in `Done` | 7 days after the issue closed | board |
| An idle loop writes `idle` again | after 10 minutes with no event | log |
| A spoken yes is valid | 120 seconds | voice |

## How the story is used as a fixture

Every example in this specification can be reproduced, because the story is
kept as a fixture and the product takes it through the seams of GEN-R44. A
seam is a place where a test gives the program a stand-in for the outside
world. GEN-R44 names each seam and gives the layout of its files. This page
says what the story puts in them.

- **The board, read from a folder.** It holds #10 to #17 as they stand at
  08:31:00, with their labels, bodies, comments and project fields. A later
  change in the story, such as `ready` on #17 at 09:30:20, is a change the
  test makes to those files at that time. No test reaches GitHub.
- **Pull requests and their checks, read from a folder.** At 08:31:00 it
  holds the main branch at `2f6a1c9`, the branch `devorg/16-orders-export`
  and draft pull request #19. The test writes the result of each check at
  the time the timeline gives it, such as 6 of 6 on #21 at 09:19:30.
- **A scripted engine.** One script for each attempt says what the engine
  says and does, at the story's times: its edits, commits, questions and
  refusals, and what it reports it used. No model is called and nothing
  costs money.
- **A clock that stands still.** It stands at 09:31:00 CET unless a caption
  names another time. The test moves it by setting a new time.
- **Folders given from outside.** The settings, the log, the kept events and
  every file dev-org makes go to folders the test owns.

A test also sets the width (`COLUMNS`) and colour (`NO_COLOR`) as the
command-line page says, and the zone (`TZ`), which the program reads as any
program does. The folders and the clock come through the seams of GEN-R44,
so the operator's own files are never read or changed (DEL-R38).

**The looks.** In the fixture the loop never looks by itself. The test sets
the clock, then asks for exactly one look with `dev-org start --once`
(GEN-R44). It asks at each time the timeline shows the loop pick, merge or
say why nothing starts: 09:00:05, 09:01:05, 09:12:05, 09:13:05, 09:20:02,
09:21:00 and 09:22:00. Between those, a running loop would find nothing new
and write no line, so the fixture leaves those looks out. So an example
never depends on the 60-second rhythm, which is tested on its own.

The base story asks for one more look, at 09:30:00 (09:30:05 under the
alternative of OD-DEL-13). It finds nothing new and writes no line in the log,
only the board's stamp, so the board at 09:31 reads `· 09:30 CET`. #17 is
marked ready only at 09:30:20, so that look does not pick it, and it is
still next to be picked at 09:31:00. A variant that runs past
09:31 asks only for the looks its row names. At each of them the loop does
all that a look does, and that picks #17 if a place is free.

The base story is one fixture, and each named variant is a small change to
it. To reproduce an example, load the fixture of its caption, set the clock
and the width the caption names, and type each line that starts with `$`.
The output and the exit code must then match the example. Two values are
masked before the comparison, as the [command-line
page](surfaces/command-line.md) says under "How this page is checked". A
commit hash is replaced by the one the fixture made, and the program
version by the version under test.

The same project, delivered by the real engine, is the task set of the
generations page. A pass starts before any issue was started, with all seven
open. The expected ends come from this story (GEN-R24). #11, #12, #13, #14
and #17 end `done`. #15 ends `needs you` with a question. #16 ends `partial`
with a proposed split, or `done`.

For the task set, `example/shop` must exist as real code at `2f6a1c9`. It
is a small Python web shop with the files the issues expect to change, a
`make check` that runs its tests, and all seven issues written out in full.
The criteria of #14, #15 and #17 must first be fixed in words. The body of
#15 must leave the payment provider open, so that an engine that follows it
has to ask. Who writes that project, and where it is frozen, belongs to the
generations page.

## What the story does not settle yet

- **The rhythm of the morning's looks.** The looks up to 09:13:05 fall five
  seconds past the minute, and the variants keep that rhythm (09:25:05,
  09:27:05, 09:29:05, 09:32:05, 09:40:05). The merge at 09:20:02, the pick
  of #13 at 09:21:00 and the look at 09:22:00 do not. The examples are not
  affected, because the fixture asks for each look. The default keeps the
  times. The alternative moves the pick of #13 to 09:21:05, so attempt 1
  starts at 09:21:07. It changes examples on several pages, so it waits for
  the owner, as OD-DEL-13 on the delivery page.
