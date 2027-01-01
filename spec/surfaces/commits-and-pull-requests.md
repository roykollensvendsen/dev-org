# Commits and pull requests

Commits and pull requests are what is left of a delivery when the log has
scrolled away. The operator meets them in `git log`, in GitHub's list of pull
requests, and as a notification on a phone. This page fixes every string
dev-org writes there, and how it merges. It is for the operator, who reads
them, and for the agent that builds and tests the code that writes them.

## In short

- One issue gives one branch, named `devorg/`, the issue number and a short name, and one pull request.
- A commit says first what the change is for, in plain words. Four trailers, `Key: value` lines at the very bottom, carry the facts programs need.
- A title reads like a commit subject. It never says who made the change or how it ended: the author says who.
- A pull request opens with three lines you can read aloud: its state, what it needs from you, and when that was written.
- A ticked box is proof of what dev-org saw itself. What only the engine said is written "Claimed" and stays unticked.
- Unfinished work is a draft labelled `partial`. It never closes its issue, and nobody merges it as finished.
- dev-org merges its own pull requests when they are complete and green. Each commit lands on the main branch as written: a "rebase" merge. A change to CI, secrets, permissions, the merge rules, supervision or the specification waits for you. The one exception is a change that only marks rules and examples `built`, with the tests that prove them.
- A review in which you ask for changes starts a new attempt on the same branch. Nobody else's review or comment reaches the engine. The label `needs:human` holds a green pull request back.

## What the operator sees

All examples come from the reference story: the shop `example/shop` on
Wednesday 2 December 2026, at 09:31 CET unless the caption says otherwise.
Where a line says `main`, dev-org writes the name of the repository's default
branch.

### The main branch in the morning

**Example GIT-E1.** What reached the main branch on 2 December, and who made and merged it, read at 09:31. Status: target.
<!-- not run: target example; today the subjects and the committer differ -->
```text
$ git log --oneline --no-decorate --since='2026-12-02 00:00 +0100' origin/main
8c1d2e7 test: Cover a cart that qualifies for free shipping
5b0e9a4 feat: Add shipping to the cart total
$ git log -2 --format='%h  %an, merged by %cn' origin/main
8c1d2e7  dev-org-app[bot], merged by dev-org-app[bot]
5b0e9a4  dev-org-app[bot], merged by dev-org-app[bot]
```

How to read it:

- Newest first. Both commits are pull request #21, merged by rebase at 09:20, with no merge commit between them.
- Each subject is a type and a whole instruction. It names no issue, maker or tool: the trailers carry those (GIT-E13).
- The author is the maker and the committer is the merger. Nothing of #16 is here: unfinished work does not reach the main branch.

### The commits of the morning

**Example GIT-E2.** The first commit of #11, written at 09:06:40 (3 files), as `git log -1 --format=%B 5b0e9a4` prints it. Status: target.
<!-- not run: target example; a commit message, not a command -->
```text
feat: Add shipping to the cart total

The cart page tells a customer what they will pay. Until now its
total left out shipping, so the amount rose on the last step of
checkout.

The total is now the items plus shipping. Shipping has a line of its
own above the total, and a cart of 500.00 or more ships free.

The shipping cost is worked out in one place, and the cart and the
checkout both ask there. That costs one more lookup each time a cart
is shown.

The details, for whoever maintains this:
- shipping_for() in shop/cart.py holds the rule and the 500.00 limit.
- shop/templates/cart.html shows the new line.
- tests/test_cart.py tries a cart below the limit.

Issue: #11
Attempt: 1
Engine: opencode
Model: deepseek-v4-flash
Session: ses-51c9e0a7d3f2
```

How to read it:

- The first paragraph needs no knowledge of the code: what this part is for, and where it stood. Then what is different now, then what it costs.
- File names stand only under the details line. The engine wrote the message; dev-org wrote the five trailers.

**Example GIT-E3.** The second commit of #11, written at 09:10:15 (1 file). Status: target.
<!-- not run: target example; a commit message, not a command -->
```text
test: Cover a cart that qualifies for free shipping

A cart of 500.00 or more ships free. The tests so far only tried a
cart below that limit, so the free case could break without a sign.

A new test tries a cart of exactly 500.00. It must show shipping as
0.00 and a total equal to the items.

The details, for whoever maintains this:
- test_free_shipping_at_the_limit in tests/test_cart.py.

Issue: #11
Attempt: 1
Engine: opencode
Model: deepseek-v4-flash
Session: ses-51c9e0a7d3f2
```

How to read it: a `test` commit still says why. It never says that the test
passed; the pull request shows that, from checks dev-org ran itself.

**Example GIT-E4.** The commit of #13, written at 09:27:55 on its branch (4 files). Status: target.
<!-- not run: target example; a commit message, not a command -->
```text
fix: Format every price with two decimals

The shop shows prices on the product page, in the cart and on the
order page. Each page formatted the number itself, so a customer
could see 49.5 on one page and 49.50 on the next.

One formatter now gives every price two decimals, and a whole amount
shows as 49.00. The product page and the order page use it. The cart
page is not changed here.

Amounts are rounded half up, and only for display. No stored amount
changes.

The details, for whoever maintains this:
- format_price() in shop/money.py is the one formatter.
- shop/templates/product.html and shop/templates/order.html call it.
- tests/test_prices.py tries 49, 49.5 and 49.999.

Issue: #13
Attempt: 1
Engine: opencode
Model: deepseek-v4-flash
Session: ses-d81f3b6a0c47
```

How to read it: "49.5 on one page and 49.50 on the next" is the fault in
words the ear can follow. `Issue: #13` names the issue and closes nothing.

### Pull request #21

**Example GIT-E5.** The body of pull request #21, "feat: Add shipping to the cart total" by dev-org-app[bot], as opened at 09:11:48. Status: target.
<!-- not run: target example; today the body has other headings and no evidence -->
```markdown
Status: complete. 3 of 3 criteria met, all checked. Local checks passed.
Needs you: nothing. dev-org merges this when the checks here are green.
Written by dev-org on 2 Dec at 09:11 CET, before the checks here ran.

## Intent

The cart page tells a customer what they will pay.
Until now its total left out shipping, so the amount rose on the last step.

## What changed

The cart total is now the items plus shipping.
Shipping has a line of its own above the total.
A cart of 500.00 or more ships free.
The cost is worked out in one place, which the cart and the checkout both ask.

## Acceptance criteria

- [x] 1. The cart total is the sum of the items and shipping.
      Checked: `test_cart_total_includes_shipping` passed.
- [x] 2. The cart page shows shipping on a line of its own above the total.
      Checked: `test_cart_page_shows_a_shipping_line` passed.
- [x] 3. A cart of 500.00 or more shows shipping as 0.00.
      Checked: `test_free_shipping_at_the_limit` passed.

## What a reviewer should push on

- The 500.00 limit is a number in the code, so new terms need a code change.
- No test compares the total at checkout with the total in the cart.

## How it was checked

- Local checks on the hub at 09:11, on commit d94b6f0: passed, in 38s.
- Each test named above ran in those checks, and dev-org read the results.

## The details, for whoever maintains this

- Issue #11, attempt 1, 0 of 3 failed: opencode, deepseek-v4-flash, local.
- Made by: opencode, deepseek-v4-flash, session ses-51c9e0a7d3f2.
- Used: 10m 43s, 41k tokens, USD 0.12 (claimed).
- Commits: 2, in shop/cart.py, shop/templates/cart.html and tests/test_cart.py.
- Branch: devorg/11-cart-total-shipping, from main at 2f6a1c9.
- Intent, What changed and the reviewer's points are the engine's words.
- The criteria are the issue's words. The rest is dev-org's own record.

Closes #11
```

How to read it:

- Lines 1 to 3 are the state, what it needs from you, and when that was true. They come first because a phone shows the top, and each reads aloud as it stands.
- A ticked box is proof: dev-org saw the named test pass in local checks it ran itself. Line 1 counts the criteria dev-org checked; here every box is ticked.
- Each line ends where a sentence ends, because GitHub breaks a line wherever the text does. Only a complete pull request ends with a closing line.
- `0 of 3 failed` counts failed attempts against the limit, apart from the attempt's number, because a stopped attempt keeps its number and is not counted (DEL-R14). Tokens and money are what the engine reported, so they say `(claimed)`; with no report they read `unknown`.

**Example GIT-E6.** The comment dev-org leaves on pull request #21 when it merges it at 09:20:02. Status: target.
<!-- not run: target example; today a script merges under the operator's login and leaves no comment -->
```markdown
Merged by dev-org at 09:20 CET, by rebase: 2 commits are now on main.
Needs you: nothing.

- Rule: checks green, complete, not protected.
- Checks: 6 of 6 passed, in 7m 42s, on commit d94b6f0.
- Approved by: nobody; this rule needs no approval.
- Afterwards: #11 is closed, with 3 of 3 criteria ticked.
- The board shows done.

<!-- devorg:merged -->
```

How to read it:

- The log holds the same fact as `pr.merged`, with the rule words of DEL-E1. After an approval, "Approved by" reads `the operator, at 09:34 CET`. After a merge by hand, the first line reads like `Merged by the operator at 09:40 CET, by squash: 1 commit is now on main.`
- "Afterwards" lists only what dev-org saw succeed; a step it could not confirm reads `unknown`. The branch goes a second later, with the clean-up.
- The last line is a mark GitHub does not show. It lets dev-org find its own comment again.

### The list of open pull requests

**Example GIT-E7.** GitHub's list of open pull requests at 09:31, drawn as text, 40 columns. GitHub wraps a long title; dev-org's own views cut it (P2). Status: target.
<!-- not run: a drawing of a GitHub page; its facts are compared, not its layout -->
```text
example/shop        2 open pull requests

fix: Show a message when the cart is
empty
  #22 by dev-org-app[bot]
  opened 10 minutes ago
  checks running, 2 of 2 ticked

feat: Export orders as a spreadsheet
  #19 by dev-org-app[bot]
  opened yesterday
  Draft, 0 of 4 ticked
  partial, needs:split
```

How to read it:

- dev-org owns five facts of each entry: title, author, draft or not, ticked boxes and labels. GitHub draws the rest.
- `Draft`, `partial` and `0 of 4 ticked` say that #19 is unfinished, and `needs:split` says it waits on you.
- GitHub cannot put what needs you first. `dev-org status` counts it first and lists it last.

## Rules

### The branch

**GIT-R1** `target` A delivery branch must be named by the pattern of
GIT-E8. The slug comes from the issue's short name, its line
`Short name: <words>` (board page), or from its title when it has none.
Lower-case the text, turn every run of characters outside `a-z` and `0-9`
into one hyphen, and drop hyphens at both ends. Keep the longest run of whole
words that fits in 30 characters; a first word that is longer is cut at 30.
An empty result is `issue`. Today: new delivery branches follow this
pattern, and branches of the earlier form `devorg-t-GH-<n>-fix` are still
read. See GIT-E8.

**GIT-R2** `target` The name must be fixed when the branch is made, and every
attempt uses it. One issue has one branch, and at most one open pull
request at a time. dev-org
pushes to, and deletes, only a branch that matches the pattern and that its
own record says it made, never any other. Programs read only the number.
Today: one exact name is looked for, and 12 pull requests from sessions
reused it. See GIT-E8.

**Example GIT-E8.** The pattern, branch names of the story, and names that are not delivery branches. Status: target.
<!-- not run: target example; today every delivery branch is devorg-t-GH-<n>-fix -->
```text
pattern  ^devorg/([1-9][0-9]*)-([a-z0-9]+(-[a-z0-9]+)*)$
         group 1 is the issue; group 2 is 1 to 30 characters

issue  short name               branch
#11    cart total shipping      devorg/11-cart-total-shipping
#12    empty cart message       devorg/12-empty-cart-message
#13    two-decimal prices       devorg/13-two-decimal-prices
#15    card or invoice          devorg/15-card-or-invoice
#16    orders export            devorg/16-orders-export
#17    delivery date email      devorg/17-delivery-date-email

without its short name, #17 would take its title:
       devorg/17-the-order-confirmation-e-mail

not delivery branches; dev-org never pushes to them or deletes them:
       fix/13-decimals                  a person's branch
       devorg-t-GH-13-fix               the form of generation 1
       devorg/013-two-decimal-prices    a zero before the number
       devorg/13-Two_Decimal_Prices     capitals and an underscore
```

### The commit message: what a machine checks

Each row has a code that programs read. A refusal names the code and the
row's first sentence. "Today" is measured on dev-org's own repository, where
a linter and two scripts run in CI.

| Code | The commit must | Today |
|---|---|---|
| `type` | Start with a type, a colon and one space. The types are `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style` and `test`. A scope in parentheses, `feat(cart):`, passes, and so does `!` before the colon; the engine is told to write neither | checked |
| `subject_capital` | Start the subject with a capital letter, after the type | checked |
| `subject_full_stop` | Not end the first line with a full stop | checked |
| `subject_too_long` | Keep the first line at 72 characters or fewer. Every character counts | the last word is not counted: 21 of 199 subjects are 73 to 82 long |
| `not_imperative` | Open the subject with an instruction. The first word, in lower case, is none of 17 words that open a phrase, such as "the", "it" or "what", and none of 39 irregular past tenses, such as "wrote". It does not end in "ed", "ing", or an "s" that is not "ss", unless it is one of 29 allowed verbs, such as "focus" or "need". The three lists are those of `scripts/imperative.py` in dev-org's own repository | checked; at least 14 noun phrases pass |
| `not_english` | Hold none of the three letters English never needs. They are the joined a-e, the slashed o and the ringed a, in upper or lower case | checked |
| `line_too_long` | Keep every line at 100 characters or fewer | checked |
| `fixup_or_wip` | Be no fixup, squash, wip or merge commit. The subject starts with none of `fixup!`, `squash!` and `amend!`, does not begin or end with the word "wip", and the commit has one parent | checked |
| `no_blank_line` | Leave its second line empty | not checked |
| `identifier_in_subject` | Keep identifiers out of the first line. The pattern is below | not checked: 20 subjects hold one |
| `closing_keyword` | Hold no closing word before an issue number. The pattern is below | not checked |
| `body_missing` | Have a body when it changes more than 30 lines. Lines are added plus deleted, as `git diff --numstat` counts them, and a binary file counts 0. The body is what stands between the blank line after the subject and the trailers | not checked: a commit that added 280 lines has none |
| `sentence_too_long` | Keep every sentence of the body at 30 words or fewer. A sentence ends at `.`, `!` or `?` before a space or a line end, and at the end of a list item. The details list is not counted | a script warns and never refuses: 121 of 199 commits are warned |
| `trailers` | End with the trailers Issue, Attempt, Engine and Model, in order. No other trailer stands among them; `Signed-off-by:` lines may follow where a project asks for them | not checked: no commit has one |
| `changelog_edited` | Change no changelog file. That is a file named `changelog`, `changes`, `history` or `news`, in any case and with any extension | not checked |

<!-- not run: the two patterns of the message table, not a command -->
```text
identifier_in_subject, on the subject after the type:
  #[0-9]+|\b(t-)?GH-[0-9]+\b
closing_keyword, on every line but the last line of a complete body:
  (?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\b:?\s+([\w.-]+/[\w.-]+)?#[0-9]+
```

**GIT-R3** `target` Every commit made in a delivery must pass every row that
applies to its project (OD-GIT-7). When the engine commits, dev-org adds the
trailers and then checks. A refusal prints one line for each fault to
stderr, and the commit fails with exit code 1. The engine reads the faults
and writes the message again. The local checks run the same check, so a
fault left then fails them, and nothing is pushed. Today: the delivery code
checks an engine subject's capital and length only, and rewrites one that
fails (GIT-R4). `dev-org check` turns on a git hook with the CI checks in
dev-org's own repository only. See GIT-E9.

**GIT-R4** `target` dev-org must never write, cut or repair a subject for the
engine. The one message it writes itself is that of GIT-R8. Today: the
delivery code builds subjects from an internal identifier and the issue
title, cut to fit, and it cuts the engine's own subjects too. See GIT-E9.

**Example GIT-E9.** A message of the kind generation 1 writes, here for #16 yesterday at 16:39:35 (2 files, 140 lines), and what the message check prints for it as CI reads the history. Status: target.
<!-- not run: a bad example; the target is that dev-org never writes it and the check refuses it -->
```text
feat: Deliver t-GH-16 (budget reached): Orders can be exported as a

refused: 3 faults
identifier_in_subject: Keep identifiers out of the first line.
body_missing: Have a body when it changes more than 30 lines.
trailers: End with the trailers Issue, Attempt, Engine and Model, in order.
```

How to read it:

- No check sees the rest. The phrase stops at "as a", because the title was cut to fit, so GIT-R4 removes the code that writes it. "Deliver" is there only to pass `not_imperative`.
- In a delivery dev-org adds the trailers before it checks, so only the first two faults appear. There `trailers` catches a trailer the engine added, such as `Co-Authored-By:`.

### The commit message: what a reader checks

**GIT-R5** `target` A body must say first what the changed part is for and
where it stood, in everyday words, then what is different now. File names,
settings and flags stand last, under "The details, for whoever maintains
this:". No body says that checks passed. A `feat` or `fix` commit always has
a body. A word a newcomer would not know is explained at its first use: a
few words in parentheses, or a link to its entry in
[the vocabulary](../vocabulary.md). Today: the commit skill,
`AGENTS.md` and the pull request template say so, and nothing checks it.
About 72 of 171 bodies open on jargon, by a rough count. See GIT-E2.

**GIT-R6** `target` A message must also meet three rules no machine checks
yet, and should follow one piece of advice. Today: the commit skill asks for
one change per commit and about eighty words, and the contributing guide for
commits that pass alone. No document states the type rule. See GIT-E2 to
GIT-E4.

- The type follows what changed, never who made it: a change to tests only is `test`, to documents only `docs`.
- One commit is one change, and it passes the project's checks alone, because a rebase puts each commit on the main branch.
- About eighty words in the body, the details list left out. More is fine when the change earns it.
- Advice, not a rule: fit the type, the verb and the object in the first 32 characters, which a 40-column phone shows beside the hash.

### Trailers, and the one message dev-org writes

**GIT-R7** `target` Every commit must end with these trailers, in this
order: who made it, for which issue and in which session. They are the one
record of which engine and model did which work, so their choice can be
tuned later. In a delivery dev-org writes them from its own record before
the message check, and replaces any line with these keys in the engine's
text. A commit from a person's session carries the same block, written by
the session. It has `Issue:` when the change serves one and no `Attempt:`.
It has one `Session:` line for each session that worked on it. A commit a person writes
with no engine says `Engine: none` and has no `Model:` or `Session:` line.
Today: delivery commits carry the first four, no commit names its session,
and commits from sessions carry a tool's own footer instead. See GIT-E13.

| Trailer | Value | Source | When the source is unknown |
|---|---|---|---|
| `Issue:` | `#` and the issue number | the delivery | never |
| `Attempt:` | the attempt that made the commit | dev-org's count for the issue | never |
| `Engine:` | the engine's name, as in the log's `started` line | dev-org's settings | never |
| `Model:` | the model the engine says it used | the engine's own word, not the setting | the word `unknown` |
| `Session:` | the session's identity: dev-org's own `ses-` form in a delivery, the engine's own identity otherwise | dev-org's record, or the engine | the word `unknown` |

**GIT-R8** `target` When an attempt ends with changes the engine did not
commit, dev-org must commit them with the fixed message of GIT-E10. Only the
reason, numbers, slug and paths change: the reason is `ran out of its 30
minutes` or `ended in time`. The commit holds only files the engine was seen
to touch (DEL-R13). An attempt that ended in time is then judged like any
other. Today: dev-org writes this message, and an attempt that ended in
time is judged like any other. See GIT-E10.

**Example GIT-E10.** What dev-org writes instead, for #16 yesterday at 16:39:35. Status: target.
<!-- not run: target example; a commit message, not a command -->
```text
chore: Keep unfinished work on orders export

Attempt 1 on issue #16 ran out of its 30 minutes, and the engine had
not committed 2 files it changed. dev-org kept them here as they
were, so that the work is not lost.

dev-org wrote this message; no model did. The local checks run after
this commit, and the pull request says how they went.

The details, for whoever maintains this:
- shop/export.py
- tests/test_export.py

Issue: #16
Attempt: 1
Engine: opencode
Model: deepseek-v4-flash
Session: ses-0f6a3d8e5b21
```

How to read it: the subject ends with the branch's slug, spaced, so no two
such pull requests share a title. Counts read `1 file` or `2 files`. dev-org
judges no type. With a rebase merge this commit stays in the history, a cost
OD-GIT-1 names.

### Who made it, and who merged it

**GIT-R9** `target` The author and the committer of every commit made in a
delivery must be dev-org's own GitHub identity. That is the bot account of
the GitHub App it runs as: `<app-slug>[bot]`, with the e-mail form
`<app-user-id>+<app-slug>[bot]@users.noreply.github.com`. Today and in the
story the App is `dev-org-app`. On the main branch the committer is whoever
merged. Engine and model are trailers, never authors. No commit, pull
request or issue carries a tool's own signature: no `Co-Authored-By` line,
no "Generated with" line or mark, and no link to a tool's session page. Who
made a change is said once, in the trailers of GIT-R7 and the `Made by:`
lines of GIT-R13. Today: no product code sets the author; 48 commits
carry `dev-org` and one `dev-org delivery`, from their clones' settings. The
operator committed all 199 commits on the main branch. See GIT-E1.

**GIT-R10** `target` Who made a pull request must be read from its author and
from dev-org's own record. Every pull request dev-org opens has dev-org's own
identity as its author. No label or title carries a maker's mark; the body
says it once, in the `Made by:` lines of its details (GIT-R13).
Today: five pull requests titled "(delivered by dev-org)" were opened with
the operator's account. See GIT-E7.

### The title

**GIT-R11** `target` The title must be the subject of the oldest `feat` or
`fix` commit on the branch, or else of the oldest commit. dev-org works it
out again at every push. It never says who made the change, how it ended or
which issue it serves. Today: the issue title plus " (delivered by dev-org)";
35 of 37 titles have no type, and 33 are over 72 characters. See GIT-E7.

| Commits on the branch, oldest first | Title |
|---|---|
| `feat: Add shipping to the cart total`, then `test: Cover a cart that qualifies for free shipping` | `feat: Add shipping to the cart total` |
| `fix: Show a message when the cart is empty`, then in attempt 2 `test: Give the empty-cart test a cart of its own` | `fix: Show a message when the cart is empty`, unchanged |
| `refactor: Move the price helper into its own module`, then `fix: Format every price with two decimals` | `fix: Format every price with two decimals` |
| only dev-org's commit of GIT-R8 | `chore: Keep unfinished work on orders export` |

### The body

**GIT-R12** `target` The body must open with three lines, in the forms below:
the state, what it needs from the operator, and when it was written. Each is
at most 80 characters and reads aloud: no commit identifier, no path, no
markdown. When line 2 asks for something, it ends with the exact command
that answers it. Today: the first line is a status, and nothing else of
this. See GIT-E5 and GIT-E12.

<!-- not run: the forms of the three lines, not a command -->
```text
Status: complete. <m> of <n> criteria met, all checked. Local checks passed.
Status: complete. The checks here failed at <time>; attempt <a> is running.
Status: complete. The checks here failed at <time>; 3 of 3 attempts failed.
Status: complete. Changes asked for at <time>; attempt <a> is running.
Status: partial. Out of time; <m> of <n> criteria met, all checked.
Status: partial. Out of time; <m> of <n> criteria met (claimed).
Status: partial. Out of time; criteria met: unknown.
Needs you: nothing. dev-org merges this when the checks here are green.
Needs you: nothing. You hold this back with needs:human.
Needs you: not yet. It changes ci, so it will need your approval.
Needs you: an approval (ci). Read it, then: dev-org approve 12.
Needs you: a split. Read the proposal on #16, then: dev-org approve 16.
Needs you: stopped, 3 of 3 attempts failed. Fix it, then: dev-org deliver 12.
Needs you: stopped by you at <time>. To go on: dev-org deliver 12.
Written by dev-org on 2 Dec at 09:11 CET, <when>.

<when>  before the checks here ran, after the checks here passed or failed,
        after the local checks failed, after the operator approved,
        after a review asked for changes, or after the operator stopped it
first line = ^Status: (complete|partial)\. .+\.$
```

A complete status has `<m>` equal to `<n>`. A partial one counts `Checked`
and `Claimed` together, with `(claimed)` when one is `Claimed`. `ci` is the
key of the first protected class touched, in the order of DEL-E16, followed
by ` +<k>` when there are more. A push writes `before the checks here ran`,
and their result writes the line again. A time reads `HH:MM` and the zone,
`CET` or `CEST`, with the seconds dropped. Line 3 gives the day too, as the
vocabulary writes a time on GitHub: `2 Dec at 09:11 CET`.

**GIT-R13** `target` The parts must follow in the order of this table, under
exactly those headings. This holds for every pull request, from dev-org and
from a person's session alike (OD-GIT-3). A session's pull request has no
lines of GIT-R12, writes its own parts, and leaves out `## Acceptance
criteria` when no issue lists any. `## Intent` comes first: two to five
sentences on what the change is for and how things stood before. It names
no path, code, rule or issue number. A word a newcomer would not know is
explained at its first use, in a few words in parentheses, or linked to its
entry in [the vocabulary](../vocabulary.md). The link is the full address
of that entry on GitHub, since a pull request opens no short link. The
details hold one `Made by:`
line for each session that made a commit, from the trailers of GIT-R7.
A line ends where a sentence or a list item ends, never inside one: GitHub
shows every line break, so a text wrapped at a fixed width reads as ragged
lines, worst on a phone. A long sentence stays on one line, and the screen
wraps it. A commit message is the exception, since git shows it as written.
Today: "Why" is copied from the issue in 21 of 35 generated bodies, none
has a part for the reviewer, and 12 listed commits of other issues. On 11
December three of four bodies written by hand broke lines inside sentences. A
"Risk" part is dropped here for the protected classes (GIT-E15). See GIT-E5
and GIT-E12.

| Part | Who writes it, from what | When the source is missing |
|---|---|---|
| the three lines of GIT-R12 | dev-org: the outcome, the criteria, the local checks | never missing |
| `## Intent` | the engine's report: what this part is for, and where it stood | `The engine left no report. The issue says: "<title>".`, the title cut with `…` to fit |
| `## What changed` | the engine's report, as sentences | `The engine left no report. The commits are listed under the details.` |
| `## Acceptance criteria` | dev-org: each criterion of the issue, word for word, numbered as BOARD-R4 numbers them | `The issue names no acceptance criteria.` Nothing can be checked, so it is never complete |
| `## What a reviewer should push on`, when complete | the engine's report: the weakest parts of its change | `The engine named no weak point.` |
| `## What happens next`, in its place when partial | dev-org: the split, and what is asked of the operator | never missing |
| `## How it was checked` | dev-org's own record of the local checks, never the engine's word | `Local checks: not run.` and the reason |
| `## The details, for whoever maintains this` | dev-org: git, and its record of the attempt | `unknown` for a value it cannot read |
| the last line | dev-org: the outcome (GIT-R16) | never missing |

dev-org writes the parts that are its own in these fixed lines:

<!-- not run: the fixed lines of the parts dev-org writes, not a command -->
```text
## How it was checked
- Local checks on the hub at <HH:MM>, on commit <sha>: <passed|failed>, in <d>.
- Each test named above ran in those checks, and dev-org read the results.
- <k> tests failed; <j> of them are named above.

## The details, for whoever maintains this
- Issue #<n>, attempt <a>, <f> of <max> failed: <engine>, <model>, <node>.
- Made by: <engine>, <model>, session <session>.   (one line per session)
- Used: <engine time>, <tokens>, <money> (claimed).
- Commits: <k>[, the newest by dev-org], in <files>.
- Branch: <branch>, from main at <sha>.
- <parts> are the engine's words.
- The criteria are the issue's words. The rest is dev-org's own record.
```

The second line of "How it was checked" follows passed checks, the third
failed ones. `<f>` counts the issue's failed attempts, as DEL-R14 counts
them. `<engine time>` reads like `10m 43s`, `<tokens>` like `41k tokens` and
`<money>` like `USD 0.12`, in the currency the engine names; all three are
the engine's report, never an estimate. A part the engine did not report
reads as the log page says (`tokens unknown`, `money unknown`); with no
report at all the line is `- Used: unknown.`, with no `(claimed)`. The log
page owns these forms (LOG-R23). The part in
brackets stands when GIT-R8 made the newest commit.

dev-org reads the criteria from the issue each time it writes the body. When
they changed after the attempt started, `## Acceptance criteria` opens with
the line `The issue's criteria changed at <HH:MM>, after attempt <a>
started.` The attempt itself worked from the words it started with (board
page).
`<parts>` is `Intent, What changed and the reviewer's points`, or `Intent and
What changed` when partial. "What happens next" is the five lines of GIT-E12,
with the numbers of the split (BOARD-R29). With no split, lines 2 to 4
become `- No split is proposed; split #16 by hand.`

**GIT-R34** `target` The details must say where the text and the change
disagree. They list each changed file the issue does not expect, under
`Outside the expected files:`, and each expected file left unchanged, under
`Expected, not changed:`. When `## What changed` names a path the branch
did not change, dev-org adds the line `The text names <path>, which this
change does not touch.` Today: nothing compares them.

**GIT-R14** `target` Under each criterion stands one evidence line of this
table, and a box is ticked only when the line starts `Checked`. The engine's
report names a test for each criterion (GIT-R27); dev-org writes the tick and
the line. The line shows the test's name, the part after `::`. dev-org also
runs each named test on the pull request's base. A test that passes there
does not show the change, so its criterion is not ticked. A test that
cannot run on the base, because it uses something the change adds, counts
as failing there. Today: the
"not done" list is read from boxes in the issue that nobody ticks, and no
test is run on the base (#656). See GIT-E5
and GIT-E12.

| Evidence line | Ticked | What dev-org checked itself |
|---|---|---|
| ``Checked: `<test>` passed.`` | yes | the test is new or changed on the branch, failed or could not run on the base, and passed in local checks that passed as a whole |
| ``Not met: `<test>` passes without the change.`` | no | the test passed on the pull request's base as well, so it does not show the change |
| ``Claimed: `<test>` passed; the checks did not.`` | no | the test passed, but the local checks failed as a whole |
| ``Not met: `<test>` failed.`` | no | the test failed in the local checks |
| ``Not met: `<test>` was not found.`` | no | the branch has no such test, or did not change it |
| `Not met: no evidence was named.` | no | the engine's report names no test for it |
| `Unknown: the engine left no report.` | no | there was nothing to read |
| `Unknown: the checks name no tests.` | no | the local checks left no test results dev-org could read |

**GIT-R15** `target` The status line, the ticks and the last line must come
from one record, so they cannot disagree. Complete means every criterion is
`Checked` and the local checks passed, and a pull request that is not a draft
is complete. Today: one merged pull request said "complete", listed every
criterion as not done, and closed its issue. See GIT-E5.

**GIT-R16** `target` The last line must be `Closes #<issue>` when the pull
request is complete, and `Part of #<issue>, which stays open.` when not. No
other line of a body or a commit matches the closing pattern of the message
table, and no body says "delivered". Engine words that would match lose
their `#` (`fixes 12`), the one change dev-org makes to them. Today: a draft
ends "This PR is a draft; it does not close GH-16." GitHub ignores the
"not", so merging the draft would close the issue. See GIT-E12.
A session's pull request that serves no issue ends `No issue: ` and the
reason instead.

**GIT-R30** `target` The project's own checks must read every pull request
body and every commit message, from dev-org and from people alike. They
refuse what can be measured. That is a body whose first part is not
`## Intent`, or whose Intent is empty or names a path, code, rule or issue
number. Also refused: missing or misplaced parts, no last line of GIT-R16,
no `Made by:` line, a line broken inside a sentence (GIT-R13), a commit
without the trailers of GIT-R7, and a tool's signature (GIT-R9). They only warn on the prose. That is a sentence over 30
words, an Intent over 120 words, or a vocabulary word in the Intent with no
link or explanation. A gate on prose checks how a text looks,
not whether it is true, so the prose is left to the reader. The checks
are the `pr-body` and `commits` jobs of the project's CI. Today: CI reads a
body only for a closing line, and the sentence rule only warns, locally.

### Comments

**GIT-R17** `target` dev-org must write the body again at every push and
whenever line 2 changes. It does so too when the checks here fail, and when
it reads a review that asks for changes (GIT-R28). A person's edit lasts until then. Between those, it writes one comment for each event of
this table, and no other. A comment opens with what happened and when, then
a `Needs you:` line of GIT-R12, and ends with its mark. Today: dev-org
writes no comment. See GIT-E6, GIT-E14 and GIT-E15.

| Kind | When | First line |
|---|---|---|
| attempt | a later attempt pushes to the branch | `Attempt <a> pushed <k> commits at <time>. The checks here run again.` |
| approval | checks are green, and a protected class is changed | `Checks are green, <p> of <t>, at <time>. This waits for your approval.` |
| stopped | the last allowed attempt fails, or the operator stops the attempt with `dev-org stop <issue>` | `Attempt <a> failed at <time>; <max> of <max> have failed. No more attempts start.`, or `Attempt <a> stopped by you at <time>. No more attempts start.` |
| out-of-draft | dev-org took this out of draft, after the split the operator approved | `Out of draft at <time>: every criterion is now checked.` |
| merged | dev-org merged it, or read that the operator did | `Merged by <who> at <time>, <method>: <k> commits are now on main.` |
| released | dev-org closed its own draft and kept the work under a tag (GIT-R31) | `Closed at <time>. The work is kept as tag <tag>, and #<n> stays open.` |
| closed | the issue was closed without this pull request (GIT-R33) | `Closed at <time>: #<n> was closed without this.` |

The mark is the last line, `<!-- devorg:<kind> -->`. A count reads
`1 commit` or `2 commits`. `<who>` is `dev-org` or `the operator`.
`<method>` is `by rebase`, `by squash` or `with a merge commit`, as GitHub
reports it. The mark `devorg:split` belongs to the issue (BOARD-R23, BOARD-E8), so the
pull request's kind has its own name. The kinds with no example take these
bullets:

<!-- not run: the bullets of the comments of kinds stopped and out-of-draft -->
```text
stopped:
- Why: <the reason of the last attempt, in the log's words>.
- Attempt <a>, <f> of <max> failed: <engine>, <model>, <node>, <d> of <limit>.
out-of-draft:
- Split: you approved it at <HH:MM>; #<new> took criteria <list>.
- Local checks at <HH:MM>: passed. Criteria: <n> of <n>, all checked.
```

### Outcomes

**GIT-R18** `built` An attempt that runs out of time must open its pull
request as a draft labelled `partial` and `needs:split`. Proof:
`src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py::test_a_budget_reached_delivery_opens_a_draft_pr_that_does_not_close`.

**GIT-R19** `target` Every end of an attempt must leave GitHub in exactly one
of the states below. A pull request that waits on the operator carries the
same `needs:` label as its issue. Today: a draft out of time is tagged and
closed as soon as it opens, and nothing comments. A failed local check
still pushes the branch and opens a draft labelled `partial`. See GIT-E7.

- **Complete.** Not a draft. Labelled `needs:human` while a protected change waits, and otherwise not at all. Last line `Closes #11`. dev-org merges it (GIT-R22). The issue closes at the merge; the board shows checking, then done.
- **Partial: out of time.** A draft, labelled `partial` and `needs:split`. Last line `Part of #16, which stays open.` Then dev-org keeps its work under a tag and closes it (GIT-R31). The issue stays open with no new label, and is picked again like a failed one. Running out of time always ends here, even with every criterion `Checked`. An open pull request then turns back into a draft, gets both labels, has its body written again, and is released the same way.
- **Failed, pull request open: its checks failed, or it conflicts.** It stays as it was, and the last attempt adds `needs:human`. The last line stays `Closes #12`. Nobody merges it while a check is red. The board shows failed, then running, and needs you after 3.
- **Failed, work kept on the hub: local checks failed, a criterion is not `Checked`, or the engine died.** No pull request. The branch is pushed only when the last attempt has failed (OD-DEL-9). The board shows failed, then running, and needs you after 3.
- **Failed with nothing: the engine changed nothing (DEL-R7).** No pull request and no push. The board shows the same.
- **Stopped by the operator: `dev-org stop <issue>`.** Nothing new is pushed; the work so far stays on its branch on the hub (DEL-R37). An open pull request stays open, gets `needs:human` and a comment of kind stopped, and line 2 reads `Needs you: stopped by you at <time>. To go on: dev-org deliver <issue>`. dev-org does not merge it until that command. With no pull request, the note goes on the issue (BOARD-R23).

**GIT-R20** `target` Only dev-org may take its own pull request out of draft,
and only when its own record calls it complete. In the same step it removes
`partial` and `needs:split`, writes the body again, and comments with kind
out-of-draft instead of attempt. A person who clears the draft changes nothing
(GIT-R15). Today: nothing records that a draft was cleared. See GIT-E12.

**GIT-R31** `target` A draft that dev-org opened must not hold its issue.
dev-org releases it at once when its attempt ran out of time (GIT-R19).
It releases any other draft of its own that nothing has advanced for 24
hours, a first guess. Advanced means a new attempt, a push or the
operator's answer. To release, dev-org tags the head
`partial/<issue>/<UTC time>`, closes the draft, deletes its branch, and
comments once with kind released, naming the tag. The issue stays open,
and its next attempt starts from the tag, up to three partial attempts in
a row (DEL-R12). Today: a draft out of time is
released as soon as it opens, and any other draft of dev-org's at the next
merge pass, whatever its age. Nothing comments, and the next attempt starts
from the main branch. The tag names the issue as `GH-16` or as `16`,
depending on which part of the code released it.

**GIT-R32** `target` dev-org must never close its own pull request, or
delete its branch, until it has read back from GitHub a tag that holds the
head commit. A tag write that fails is tried again at the next look, and
the pull request stays open meanwhile. Today: the tag is written before
the close, with three quick tries, but never read back. A release that
fails is logged as `delivery.partial_release_failed`.

**GIT-R33** `target` When an issue closes without a merge, dev-org must
close its own open pull request for that issue at the next look, once the
head is tagged (GIT-R32). It comments once with kind closed, and never
reopens either. Today: such a pull request stays open until a person
closes it.

### Merging

**GIT-R21** `target` A merge must be a rebase: every commit of the branch
lands on the main branch as written, in order, with no merge commit. The
trailers link the new identifiers back. Only the owner changes the
repository's settings; `dev-org doctor` says when they allow another merge
method. Today: the history shows rebase merges only; GitHub's settings are
not confirmed. See GIT-E1. Proof that the merge pass asks GitHub for a
rebase and nothing else:
`src/dev_org/core/merge/steps/merge/tests/test_merge_is_rebase.py::test_merge_pass_on_a_green_pr_asks_github_for_a_rebase`
and
`src/dev_org/core/merge/steps/merge/tests/test_merge_is_rebase.py::test_no_merge_code_path_asks_for_another_method`.

**GIT-R22** `target` dev-org must merge under its own identity, one pull
request at a time, and only one its own record says it opened, when all of
DEL-R21 holds. A protected change waits for `dev-org approve <issue>`
(DEL-R22). dev-org decides "complete" from its own record, never from a
missing label. When its branch has fallen behind, it first rebases it
(DEL-R24); that rebase is no attempt, leaves no comment and keeps every
message. dev-org never rebases, merges or deletes what it did not open.
Nothing merges while the loop is stopped (DEL-R21, CLI-R26), or while a pull request
is held (GIT-R28, GIT-R29). Today: a script outside the product merges,
under the operator's login, any open pull request that is not a draft or
`partial` once GitHub reports it green and clean. It takes a person's too,
and first force-pushes a rebase of a branch that has fallen behind, whoever
opened it. See GIT-E6 and GIT-E15.

When several pull requests may merge at one look, they wait in a queue:
the one whose checks turned green first merges first. Each merge moves the
main branch, so the next one is rebased and waits for its checks again.

Note for the owner: the script merges your own sessions' green pull requests
today. Under this rule they wait for your merge by hand (OD-GIT-2).

**GIT-R23** `target` Every merge must leave one comment of kind merged and one
`pr.merged` event, naming who merged, the rule and who approved. A merge the
operator makes by hand gets both when dev-org reads it. Today: no comment,
and all 159 merges carry the operator's login. See GIT-E6.

| Who merged | `rule` in `pr.merged` | The comment's rule line |
|---|---|---|
| dev-org, by its own rule | `green_complete_unprotected` | `Rule: checks green, complete, not protected.` |
| dev-org, after `dev-org approve` | `operator_approved` | `Rule: approved by the operator (protected: ci).` |
| the operator, by hand on GitHub | `by_hand` | `Rule: none. The operator merged by hand.` |
| dev-org, for a change that only marks rules and examples built, each with the test that proves it (GEN-R18, DEL-R22) | `status_only` | `Rule: checks green, complete; only statuses in the specification changed.` |

The last row is the one exception to the protected class of the
specification. It holds when each change under the specification's paths
turns one rule or example from `target` to `built`. Only the lines that
status needs may change with it: the named test, the "Today:" sentence
it ends, and the reason of the not-run marker. Each named test must exist on the branch and pass in its checks. Any
other change there waits for `dev-org approve`.

**GIT-R24** `target` After a merge dev-org must take these steps in order,
writing `issue.closed` after step 3 (DEL-R4). A step that fails is tried
again at the next look. Today: nothing ticks the criteria or moves the board,
and nothing is said. See GIT-E6.

1. See that the issue is closed, and close it as completed if it is still open.
2. Tick, in the issue, each criterion the pull request showed as checked, matched by its number. No word changes. If the issue's criteria changed after the body was written, tick nothing, and say `Afterwards: criteria not ticked; the issue's criteria changed.`
3. Move the issue to done on the board.
4. Post the comment of GIT-R23. It lists every step dev-org saw succeed, at this look or an earlier one.
5. Clean up, as the delivery page says, the branch on GitHub included.

**GIT-R25** `target` No delivery may edit a changelog file: the row
`changelog_edited` of the message table, where the project's rules agree
(OD-GIT-7). The list of changes for a version is made from the `feat` and
`fix` subjects on the main branch when the version is tagged. Today: a
hand-kept file holds 18 entries for 159 merged pull requests, and parallel
branches conflict on it.

### Reviews, and holding a pull request back

**GIT-R28** `target` A review by the operator's login that requests changes
on a pull request dev-org opened must reach the delivery as words, as
`dev-org say` would (OD-GIT-9). dev-org reads it at its next look and
starts a new attempt on the same branch. The engine gets the review's text
and each line comment, with its file and line. From that look until the new
attempt has pushed and the checks here are green again, dev-org does not
merge. The new attempt counts as failed only if it fails (DEL-R14). Other
words never reach the engine, and dev-org acts on none of them: a review
that approves or only comments, a plain comment, and anything by another
login. The delivery page says the same for an issue's text (DEL-R39). Today: nothing
reads a review. See GIT-E19 and GIT-E20.

**GIT-R29** `target` dev-org must never merge a pull request labelled
`needs:human`. The operator holds a green pull request back by adding that
label on GitHub, and lets it go by taking it off. dev-org then merges at
its next look, if DEL-R21 still holds. dev-org never takes off a
`needs:human` the operator added. While it stands, line 2 of the body reads
`Needs you: nothing. You hold this back with needs:human.` Today: the merge
script holds back only a draft or a pull request labelled `partial`.

**Example GIT-E19.** Variant `review-changes`: at 09:31:30 the operator asks for changes on pull request #22 in a review, with one line comment; the first three lines of its body, written again at 09:32:05. Status: target.
<!-- not run: target example; today nothing reads a review -->
```markdown
Status: complete. Changes asked for at 09:31 CET; attempt 2 is running.
Needs you: nothing. dev-org merges this when the checks here are green.
Written by dev-org on 2 Dec at 09:32 CET, after a review asked for changes.
```

**Example GIT-E20.** Variant `review-changes`: the comment attempt 2 adds to pull request #22 when it pushes at 09:36:30. Status: target.
<!-- not run: target example; today nothing comments on a pull request -->
```markdown
Attempt 2 pushed 1 commit at 09:36 CET. The checks here run again.
Needs you: nothing.

- Why: at 09:31 your review asked for changes, with 1 comment on a line.
- New: `fix: Link an empty cart to the shop's products`.
- Local checks at 09:36: passed, in 36s. Criteria: 2 of 2, all checked.
- Attempt 2, 0 of 3 failed: opencode, deepseek-v4-flash, local, 3m 33s of 30m.

<!-- devorg:attempt -->
```

How to read it:

- The review asked "Link to the shop's products, not only to the front page", with the comment "Use the products page here" on `shop/templates/cart.html`. The engine got both, as words; GitHub already shows them, so dev-org does not repeat them.
- The checks here, which were running at 09:31, no longer decide a merge: only the checks on the new commit do. Attempt 1 did not fail, so `0 of 3 failed` stays.
- A review by any other login changes nothing here. To hold the pull request back without asking for a change, the operator adds `needs:human` instead (GIT-R29).

## When things go wrong

**Example GIT-E11.** Variant `empty`: a new project at 09:31, whose main branch holds only its first commit, from 1 December. Status: target.
<!-- not run: target example; two commands that print nothing -->
```text
$ git log --oneline --no-decorate --since='2026-12-02 00:00 +0100' origin/main
$ git branch --remotes --list 'origin/devorg/*'
```

How to read it: git prints nothing and exits 0, a true "there is nothing".
GitHub's list of pull requests by dev-org-app[bot] is empty too. Neither says
why; `dev-org status` does: no issue is ready.

**Example GIT-E12.** The body of draft pull request #19, "feat: Export orders as a spreadsheet", for #16, opened yesterday at 16:40:24. Status: target.
<!-- not run: target example; today a draft's body opens with "delivered end to end by dev-org" -->
```markdown
Status: partial. Out of time; 2 of 4 criteria met (claimed).
Needs you: a split. Read the proposal on #16, then: dev-org approve 16.
Written by dev-org on 1 Dec at 16:40 CET, after the local checks failed.

## Intent

The shop's owner wants to count and sort orders in a spreadsheet program.
Until now an order could only be read on its own page.

## What changed

The orders page has an Export button that downloads the orders as a file.
The first row of the file names every column.
Rows for each order line were begun, and their tests do not pass yet.

## Acceptance criteria

- [ ] 1. The orders page has an Export button that downloads a spreadsheet.
      Claimed: `test_export_button_downloads_a_file` passed; the checks did not.
- [ ] 2. The first row of the file names every column.
      Claimed: `test_export_names_every_column` passed; the checks did not.
- [ ] 3. The file has one row for each order line.
      Not met: `test_export_has_one_row_per_order_line` failed.
- [ ] 4. The rows of one order add up to that order's total.
      Not met: `test_order_rows_add_up_to_the_total` failed.

## What happens next

- This is a draft. Nobody merges it as it is, and #16 stays open.
- A split is proposed on #16. It keeps criteria 1 and 2.
- A new issue takes criteria 3 and 4, and their 2 failing tests.
- When you approve, the new issue is made, and #16 goes on from this branch.
- This leaves draft only when criteria 1 and 2 are checked in passing checks.

## How it was checked

- Local checks on the hub at 16:40, on commit 7be2c05: failed, in 38s.
- 2 tests failed; 2 of them are named above.

## The details, for whoever maintains this

- Issue #16, attempt 1, 0 of 3 failed: opencode, deepseek-v4-flash, local.
- Made by: opencode, deepseek-v4-flash, session ses-0f6a3d8e5b21.
- Used: 30m 00s, 96k tokens, USD 0.27 (claimed).
- Commits: 3, the newest by dev-org, in shop/export.py,
  shop/templates/orders.html and tests/test_export.py.
- Branch: devorg/16-orders-export, from main at 2f6a1c9.
- Intent and What changed are the engine's words.
- The criteria are the issue's words. The rest is dev-org's own record.

Part of #16, which stays open.
```

How to read it:

- It is a draft, labelled `partial` and `needs:split`. Line 1 counts the two `Claimed` criteria, as the log does (DEL-E4); line 2 is the exact way to answer.
- The headings are those of GIT-E5, with what happens next in place of what a reviewer should push on. The commits line is too long, so it goes on indented.
- No box is ticked: no criterion passed in checks that passed. No closing line, so nothing here can close #16.
- Tokens and money are the engine's report for its 30 minutes, the same as the `PARTIAL` line of the log (LOG-E7), so they say `(claimed)`.

**Example GIT-E13.** Variant `checks-red`: the branch of #12 after attempt 2 committed at 09:33:40, on top of attempt 1, and pushed at 09:35:00. Status: target.
<!-- not run: target example; today a retry has no attempt number and no trailer -->
```text
$ git log --oneline origin/main..origin/devorg/12-empty-cart-message
c3d9e12 test: Give the empty-cart test a cart of its own
9a4c7d2 fix: Show a message when the cart is empty
$ git log -1 --format='%(trailers:only,unfold)' c3d9e12
Issue: #12
Attempt: 2
Engine: opencode
Model: deepseek-v4-flash
Session: ses-7e4b2c9d1a63
```

**Example GIT-E14.** Variant `checks-red`: the comment attempt 2 adds to pull request #22 with that push. Status: target.
<!-- not run: target example; today nothing comments on a pull request -->
```markdown
Attempt 2 pushed 1 commit at 09:35 CET. The checks here run again.
Needs you: nothing.

- Why: at 09:28 the checks here failed: 1 test, `test_empty_cart_message`.
- New: `test: Give the empty-cart test a cart of its own`.
- Local checks at 09:34: passed, in 36s. Criteria: 2 of 2, all checked.
- Attempt 2, 1 of 3 failed: opencode, deepseek-v4-flash, local, 4m 50s of 30m.

<!-- devorg:attempt -->
```

How to read it: the same branch and pull request, and the title stays
(GIT-R11). The body is written again for the new commit; the comment is the
history. An attempt that pushes nothing leaves no comment.

**Example GIT-E15.** Variant `protected`: pull request #22 also changes `.github/workflows/checks.yml`; its checks pass at 09:28:30, and dev-org comments. Status: target.
<!-- not run: target example; today nothing asks for an approval -->
```markdown
Checks are green, 6 of 6, at 09:28 CET. This waits for your approval.
Needs you: an approval (ci). Read it, then: dev-org approve 12.

- Protected: ci, the class for CI and branch protection.
- File: .github/workflows/checks.yml
- Checks: 6 of 6 passed, in 7m 50s, on commit 9a4c7d2.
- Your approval holds for these changes. A push that changes them needs another.

<!-- devorg:approval -->
```

How to read it: dev-org asks once for each set of protected changes, when
the checks are green. Line 2 of the body changes from "not yet" at the same
moment, and the pull request gets `needs:human`. DEL-E6 shows the approval
at 09:34:50 and the merge after it.

Three more failures show nothing new on GitHub, and that is the rule:

- **Local checks fail, or a message is refused, with time left.** No pull request; the work stays on the hub. The branch is pushed only when the last attempt has failed (OD-DEL-9). An attempt out of time is pushed as a draft even when its checks failed (GIT-E12).
- **The branch conflicts with the main branch.** dev-org does not resolve it, and the next attempt gets the conflict (DEL-R25).
- **GitHub cannot be reached.** Nothing is pushed, opened or merged, and nothing is written by halves. A program reads `unknown`, as GIT-E17 shows.

## For programs

**GIT-R26** `target` `dev-org show <issue> --json` must carry the pull
request as a `pull_request` object of the shape `dev-org.pull-request.v1`. A
value dev-org could not read is `null` or `unknown`, never 0, `false` or an
empty list. `author`, `draft`, `labels`, `checks` and `merge` are read from
GitHub, because a person may change them there; the rest is dev-org's own
record. Today: no command prints it. See GIT-E16 and GIT-E17.

A program never reads meaning from a sentence. It reads only these:

- the branch pattern (GIT-E8);
- the trailers, with `git interpret-trailers --parse`;
- the first line of a body (GIT-R12);
- the last line, `^Closes #([0-9]+)$` or `^Part of #([0-9]+), which stays open\.$`;
- the criteria, `^- \[([xX ])\] ([0-9]+)\. (.+)$`, where dev-org writes `x` and a person may write `X`;
- the comment marks, and the object below.

**Example GIT-E16.** The `pull_request` object of #11, read at 09:31, after the merge. Status: target.
<!-- not run: target example; the product has no show command yet -->
```json
{
  "schema": "dev-org.pull-request.v1",
  "read_at": "2026-12-02T08:31:00Z", "github": "ok",
  "number": 21, "issue": 11, "opened_at": "2026-12-02T08:11:48Z",
  "title": "feat: Add shipping to the cart total",
  "branch": "devorg/11-cart-total-shipping",
  "maker": "dev-org", "author": "dev-org-app[bot]", "protected": [],
  "outcome": "complete", "draft": false, "labels": [],
  "last_line": "closes", "needs_you": null,
  "criteria": [
    {"number": 1, "state": "checked",
     "evidence": "tests/test_cart.py::test_cart_total_includes_shipping"},
    {"number": 2, "state": "checked",
     "evidence": "tests/test_cart.py::test_cart_page_shows_a_shipping_line"},
    {"number": 3, "state": "checked",
     "evidence": "tests/test_cart.py::test_free_shipping_at_the_limit"}
  ],
  "local_checks": {"state": "passed", "duration_s": 38},
  "checks": {"state": "passed", "passed": 6, "total": 6,
             "duration_s": 462, "failed": []},
  "merge": {"state": "merged", "at": "2026-12-02T08:20:02Z",
            "by": "dev-org", "method": "rebase",
            "rule": "green_complete_unprotected", "approved_by": null},
  "commits": [
    {"attempt": 1, "subject": "feat: Add shipping to the cart total",
     "main_sha": "5b0e9a4c7f1d2e8b3a6c9f0d4e7b1a5c8f2d6e93"},
    {"attempt": 1,
     "subject": "test: Cover a cart that qualifies for free shipping",
     "main_sha": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0"}
  ]
}
```

**Example GIT-E17.** Variant `github-down`: the `pull_request` object of #12 at 09:31, when GitHub has not answered since 09:29. Status: target.
<!-- not run: target example; the product has no show command yet -->
```json
{
  "schema": "dev-org.pull-request.v1",
  "read_at": "2026-12-02T08:31:00Z", "github": "unreachable",
  "number": 22, "issue": 12, "opened_at": "2026-12-02T08:20:40Z",
  "title": "fix: Show a message when the cart is empty",
  "branch": "devorg/12-empty-cart-message",
  "maker": "dev-org", "author": null, "protected": [],
  "outcome": "complete", "draft": null, "labels": null,
  "last_line": "closes", "needs_you": null,
  "criteria": [
    {"number": 1, "state": "checked",
     "evidence": "tests/test_cart.py::test_empty_cart_message"},
    {"number": 2, "state": "checked",
     "evidence": "tests/test_cart.py::test_empty_cart_links_to_the_shop"}
  ],
  "local_checks": {"state": "passed", "duration_s": 30},
  "checks": {"state": "unknown", "passed": null, "total": null,
             "duration_s": null, "failed": null},
  "merge": {"state": "unknown", "at": null, "by": null, "method": null,
            "rule": null, "approved_by": null},
  "commits": [{"attempt": 1, "main_sha": null,
               "subject": "fix: Show a message when the cart is empty"}]
}
```

What dev-org wrote itself stays known; what only GitHub knows reads `null`
or `unknown`. `dev-org show 12 --json` prints a `dev-org.issue.v1` object
whose `pull_request` member is this object, and exits with code 3.

| Field | Values | When it is not known |
|---|---|---|
| `github` | `ok`; `stale` when the last good read is older than two looks of the loop; `unreachable` | never |
| `maker` | `dev-org`, or `other` for a pull request dev-org did not open | never |
| `author` | the login, such as `dev-org-app[bot]` | `null` |
| `outcome` | `complete`, `partial`: the pull request's outcome, not the attempt's `outcome` of the delivery page | `null` when dev-org did not open it |
| `last_line` | `closes`, `stays_open` | `null` when the body has neither |
| `needs_you` | `null`, or `{"kind": "split", "asks": "a split is proposed", "read_first": "dev-org show 16", "answer_with": "dev-org approve 16"}` with the kind `approval`, `split` or `stopped`, the shape of CLI-E21. `asks` holds what is asked, in full, as in CLI-E21. `read_first` is `null` when nothing must be read first. "Not yet" and a hold by `needs:human` are `null`. A question waits on the issue, never here | never |
| `criteria[].state` | `checked`, `claimed`, `not_met`, `unknown` | `unknown` |
| `criteria[].evidence` | the test's full name; the body shows the part after `::` | `null` |
| `local_checks.state` | `passed`, `failed`, `not_run` | `unknown` |
| `checks.state` | `none`, `running`, `passed`, `failed` | `unknown`, with every count `null` |
| `protected` | the keys of the classes it changes: `specification`, `merging`, `permissions`, `secrets`, `ci`, `supervision` | `null` until dev-org has read the changed files |
| `merge.state` | `waits_for_checks` (also while an attempt answers a review), `waits_for_operator` (an approval, a stop, or a hold by `needs:human`), `blocked` (a check is red, or it conflicts), `merged`, or `draft` | `unknown` |
| `merge.by`, `merge.method` | `dev-org` or `operator`; `rebase`, `squash` or `merge` | `null` until merged |
| `merge.rule` | the values of GIT-R23 | `null` until merged |
| `commits[].main_sha` | the commit's identifier on the main branch | `null` until merged |

Stable are every pattern, key, code, list, outcome word, label, mark and
heading on this page, the order of each, and the fields above. A code or a
value may be added, so a program must accept one it does not know. Every
other sentence dev-org writes on GitHub may change.

**GIT-R27** `target` At the end of its turn the engine must leave a report,
the file `.devorg/report.json` in its working copy, of the shape
`dev-org.engine-report.v1`. dev-org reads it, removes it, and never commits
it. A report that is missing or does not parse is "no report" (GIT-R13).
The local checks must write each test's result as JUnit XML to
`.devorg/junit.xml`. A test is new or changed when the branch's diff adds or
changes a line inside it. Today: there is no report, and the local checks
give one result for each command. See GIT-E18.

**Example GIT-E18.** The report the engine leaves for #11 at 09:10:50, from which dev-org writes the engine's parts of GIT-E5. Status: target.
<!-- not run: target example; the engine leaves no report today -->
```json
{
  "schema": "dev-org.engine-report.v1",
  "issue": 11, "attempt": 1,
  "intent": [
    "The cart page tells a customer what they will pay.",
    "Until now its total left out shipping, so the amount rose on the last step."
  ],
  "changed": [
    "The cart total is now the items plus shipping.",
    "Shipping has a line of its own above the total.",
    "A cart of 500.00 or more ships free.",
    "The cost is worked out in one place, which the cart and the checkout both ask."
  ],
  "weak_points": [
    "The 500.00 limit is a number in the code, so new terms need a code change.",
    "No test compares the total at checkout with the total in the cart."
  ],
  "criteria": {
    "1": "tests/test_cart.py::test_cart_total_includes_shipping",
    "2": "tests/test_cart.py::test_cart_page_shows_a_shipping_line",
    "3": "tests/test_cart.py::test_free_shipping_at_the_limit"
  }
}
```

Each string becomes one line of its part. A criterion the report leaves out
reads `Not met: no evidence was named.`

## Today

Counted on 3 December 2026 in dev-org's own repository: the 199 commits of
the main branch at commit `e9a1e1c`, and its 170 pull requests. The status
page counts at `b87de61`, one commit by the operator later, so it says 200.
On this page "dev-org opened" means opened by the GitHub App's bot account:
37 pull requests. The board page counts 49 on the loop's branch form, which
adds the 12 that sessions reused. The 13 that ran out of time are among the
37. Each total can be read again; the last two grow with every pull request
opened since:

<!-- not run: the commands that count again, with the totals of 3 December -->
```text
git rev-list --count e9a1e1c                               199
gh pr list --state all --limit 500 --json number \
  --jq length                                              170
gh pr list --state all --limit 500 --author 'app/dev-org-app' \
  --json number --jq length                                37
```

| This page requires | The product today |
|---|---|
| The branch `devorg/<issue>-<slug>`, found by its number | `devorg-t-GH-<n>-fix` on all 37, found by that exact name. 12 pull requests from sessions reused it. |
| A subject the engine wrote, whole | 19 subjects built by code, and one more of the same shape: an internal identifier, then the issue title cut to fit. 16 are a cut-off title, all are `feat`, none has a body. The code also cuts an engine's own subject when it is too long. |
| A first line of at most 72 characters, counted in full | The linter does not count the last word: 21 subjects are 73 to 82 characters. |
| Message checks on the hub, before the push | In dev-org's own repository only: in CI, and in a git hook that `dev-org check` turns on. The delivery code only fixes an engine subject's capital and length. |
| Four trailers on every delivery commit | None. 63 commits carry a "Serves" line no document defines; 44 name no issue. |
| Short sentences, intent first | 121 of 199 commits are warned about a sentence over 30 words, and nothing stops them. |
| A title that is a commit subject | The issue title plus " (delivered by dev-org)": 35 of 37 have no type, 33 are over 72 characters. |
| Intent in plain words, and a part for the reviewer | "Why" is a heading copied from the issue in 21 of 35 bodies. None has a part for the reviewer. |
| Evidence from the engine's report and from each test's result | The engine leaves no report. The local checks give one result for each command. |
| Status line, ticks and last line from one record | One merged body said complete, listed all five criteria as not done, and closed its issue. |
| Unfinished work stays a draft | 13 of 37 ran out of time, and 11 of those were merged as finished. Four of six bodies that said the local check failed were merged. |
| dev-org merges its own, under its own name, with a comment | A shell script merges any open pull request that is not a draft or `partial` once its checks are green, a person's too. It rebases and force-pushes a branch that is behind first. All 159 merges carry the operator's login; none has a comment. |
| The maker shown by the author | Five pull requests titled "(delivered by dev-org)" were opened with the operator's account. |
| Criteria ticked after the merge | Nobody ticks them. |
| No delivery edits a changelog | A hand-kept file: 18 entries for 159 merged pull requests. |

## Decisions

> **Open decision OD-GIT-1.** Rebase or squash when a pull request is merged.
> Default: rebase, as today. Every commit lands as written, so each must be
> good alone, and dev-org's own commit of GIT-R8 stays in the history.
> Alternative: squash. The title and body become one commit, and the
> trailers of each attempt are lost.
> Depends on it: GIT-R9, GIT-R21, GIT-E1, GIT-E13.

> **Settled decision OD-GIT-2.** When dev-org may merge by itself, and which classes are protected.
> Settled by the owner on 4 December 2026: the default.
> Default: its own pull request, complete, green, up to date and outside the
> six protected classes of the delivery page. In dev-org's own repository
> the specification and its examples are protected: a change that only
> moves a rule or example from `target` to `built` with its test merges by
> itself (GEN-R18, GIT-R23), and every other change to an example waits for
> the owner. Whether a migration is a seventh class is OD-DEL-11. Under the
> default your own
> sessions' pull requests are no longer merged for you: today the script
> merges them, and sessions made most commits of dev-org's own repository.
> Alternative: the operator merges everything, as the old specification
> says; or dev-org merges everything green, as the script does today; or
> dev-org also merges a person's pull request labelled `merge-when-green`,
> under the same rule and protected classes. That label would join the
> board page's list.
> Depends on it: GIT-R22, GIT-R23, GIT-R29, GIT-E6, GIT-E15, DEL-R22,
> GEN-R3, GEN-R9, GEN-R18, GEN-R43.

> **Settled decision OD-GIT-3.** One pull-request layout for a person's session and for dev-org.
> Settled by the owner on 4 December 2026: the default. Settled again by the
> owner on 11 December 2026: the alternative, one layout for both, with the
> provenance trailers of GIT-R7 on every commit.
> Default: two. A person's session keeps the project's own template and
> commit rules. In dev-org's own repository that is the owner's template,
> with its check boxes and its "Testing done": each new test seen red before
> green, and what was skipped, and why. Only dev-org's deliveries follow
> this page. Alternative: one layout for both, this page's: the same title
> rule, headings, last line and `Issue:` trailer. The template's nine check
> boxes leave, so boxes count criteria only.
> Depends on it: GIT-R7, GIT-R10, GIT-R11, GIT-R13, GIT-R14.

> **Open decision OD-GIT-4.** Who ticks acceptance criteria, and where.
> Default: dev-org alone, in the pull request when it saw the named test
> pass, and in the issue after the merge. Ticking the issue's boxes is one
> of the three exceptions to P9 that BOARD-R38 lists, and the owner must
> accept it. Alternative: dev-org ticks only its own pull request, and the
> merged pull request is the record; or a person ticks at review.
> Depends on it: GIT-R14, GIT-R15, GIT-R24, GIT-E5, GIT-E6, GIT-E12.

> **Open decision OD-GIT-5.** Machine facts in commit trailers.
> Default: five trailers written by dev-org, the last naming the session, and
> no number in a subject. The owner chose it for every commit on 11 December.
> Alternative: `Issue` only, with the rest in the log; then git alone cannot
> say which model wrote a line.
> Depends on it: GIT-R7, GIT-E2, GIT-E13.

> **Open decision OD-GIT-6.** The changelog.
> Default: no hand-kept file; the list is made from `feat` and `fix`
> subjects when a version is tagged. Alternative: one line for each merged
> pull request, checked by CI; or the hand-kept file of today.
> Depends on it: GIT-R25.

> **Open decision OD-GIT-7.** Whose commit rules a delivery follows in a project other than dev-org.
> Default: the project's own rules where it has them, and always the rows
> `identifier_in_subject`, `closing_keyword` and `trailers`; the whole table
> where it has none. Alternative: the whole table for every project.
> Depends on it: GIT-R3, GIT-R25, the message table.

> **Settled decision OD-GIT-8.** Review per commit, or per pull request.
> Settled by the owner on 4 December 2026: the default.
> The owner's wish of 2 December was "review per commit instead of one long
> self-review at the end"; the default goes against it.
> Default: per pull request, in "What a reviewer should push on". It costs
> no engine time beyond the attempt's own turn.
> Alternative: each commit is reviewed when it is made, as the owner asked,
> and the findings stand in the pull request as a comment. It costs one more
> engine turn for each commit, inside the attempt's 30 minutes: two for #11
> of the story, whose own turn took 10m 43s.
> Depends on it: GIT-R13, GIT-R17.

> **Open decision OD-GIT-9.** What dev-org does with a review on its pull request.
> Default: a review by the operator's login that requests changes starts a
> new attempt on the same branch, with the review's text and its line
> comments. Nobody else's review or comment reaches the engine.
> Alternative: dev-org ignores reviews, and the operator uses `dev-org say`.
> Depends on it: GIT-R17, GIT-R28, GIT-E19, GIT-E20.

## How this page is checked

- **The fixture.** The story's project `example/shop` as a real git repository, with the seams of GEN-R44: a scripted engine, pull requests and their checks read from a folder, and a clock that stands still. The engine stand-in writes the story's commit messages and the report of GIT-E18, word for word, at the story's times. The GitHub stand-in keeps every title, body, label, comment and merge call it receives.
- **Reviews and holds** (GIT-R28, GIT-R29, GIT-E19, GIT-E20). A review is a file in the pull requests folder. After one look, `dev-org start --once`, the scripted engine's prompt holds the operator's review and its line comment, and no word of a review or comment by another login. A pull request labelled `needs:human` is never merged, whatever its checks say.
- **The status-only exception** (GIT-R23). A branch that turns one example from `target` to `built` with its test is merged with rule `status_only`. The same branch with one more changed word in the specification waits for `dev-org approve`.
- **Commit messages** (GIT-E2, GIT-E3, GIT-E4, GIT-E10). Read back with `git log --format=%B` and compared character for character. Each must pass every row of the message table.
- **The refused message** (GIT-E9). The message check must print exactly its four lines. Over every variant, no subject on a branch differs from the one the engine wrote (GIT-R4).
- **git commands** (GIT-E1, GIT-E11, GIT-E13). Run in the fixture's clone after the story is played. Hashes are masked; every other character must match.
- **Bodies and comments** (GIT-E5, GIT-E6, GIT-E12, GIT-E14, GIT-E15, GIT-E19, GIT-E20). The text the stand-in received is compared character for character. The three opening lines are measured too: 80 characters, no commit identifier, no path.
- **The list and the names** (GIT-E7, GIT-E8). For each open pull request, title, author, draft flag, ticked count and labels are compared, not the layout. Every branch name gets the verdict shown.
- **The objects** (GIT-E16, GIT-E17, GIT-E18). Parsed and compared field by field; every value must be in the field table. GIT-E5 must follow from GIT-E18 and the stand-in's test results.
- **The written form, for everyone** (GIT-R30). The `pr-body` and `commits` jobs run on every pull request. A test gives the checker GIT-E5, which passes, and one body or message for each refused case and each warning.
- **Tables and properties, over every variant.** One test for each row of the evidence, title, comment and rule tables, and for each state of GIT-R19. No pull request that is not a draft has an unticked criterion. No closing word stands before an issue number except in a complete body's last line. Every merge has one comment and one `pr.merged` with the same rule. The stand-in sees no merge, label or push on anything dev-org did not open.
