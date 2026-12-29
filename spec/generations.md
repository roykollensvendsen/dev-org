# Iterations and generations

dev-org is meant to build its own successor from this specification. This
page says how one round of that work goes, how a new dev-org is built and
compared with the one before it, and how the owner switches to it. The owner
reads it to decide. An agent reads it to build the report, the record and
the comparison.

## In short

- dev-org gets better in rounds called iterations. A frozen specification
  goes in; deliveries, a report, defects and proposals come out.
- A generation is a dev-org built from the specification by the one before
  it. Today's hand-directed build is generation 1.
- A new one loses no example built in the frozen version, delivers no worse
  beyond a tolerance, and builds as well as its parent. Cost is reported
  only.
- The parent builds and compares the candidate by itself. The owner
  decides the switch, and going back is the same four lines.
- The specification is measured too, and what no surface needs stays text.

## What the operator sees

The operator meets iterations and generations in two plain text files, the
iteration report and the generation record, whose middle block is the
scorecard. Each is at most 80 columns wide; its head and last block fit 40.
Only dev-org's own project has iterations and generations.

### The words

| Word | Meaning |
|---|---|
| candidate | A built dev-org that the owner has not switched to yet. |
| parent | The generation that built a candidate. The candidate is compared with it. |
| builder | An engine session that builds one slice of a candidate. |
| blind builder | An engine session that answers the questions of the annex from the specification alone. |
| conformance suite | Every example of this specification with status `built`, run as a test. |
| runner | The program that runs the suite's examples and compares what a program prints with them. It belongs to the parent and runs outside the candidate's repository (GEN-R18). |
| must-not-lose list | The examples marked `built` in the frozen version. A candidate must pass every one of them that its parent passes (GEN-R20). |
| held-out examples | The built examples played on a second project with other names, numbers and times, which the builder is not given (GEN-R19). |
| seam | A place where a test gives the program a stand-in for the outside world: the board, pull requests and checks, the engine, the clock and the two folders (GEN-R44). |
| reference project | The story of `spec/story.md` as a fixture: the repository `example/shop` with its code and checks, its board, and a clock that can be set to the story's times. |
| task set | The seven issues of the reference project, #11 to #17, delivered by the real engine. One pass delivers them once. |
| builder set | Five slices of a build, named before it starts. The candidate delivers them again. |
| step-in | One time the operator answered or said something into a delivery, stopped it, added a commit to it, or changed a slice's body after it was marked ready (GEN-R25). |
| rescue commit | A commit dev-org makes for work the engine left uncommitted. It is not a step-in. |
| landed with no repair | A pull request merged with no commit added after it was opened, no step-in, its time not used up, and no failed check. |
| moved out | Said of a slice taken out of the iteration's milestone, with the reason as a comment on the slice. |
| specification defect | Something a builder needed that the text did not give, or gave wrongly. |

### One iteration

**Example GEN-E1.** One iteration as a cycle: what goes in, what comes out, and where the next one starts. Status: target.
<!-- not run: target example; nothing in the product defines an iteration yet -->
```text
IN    specification 0.42, frozen: a number and a commit
      the open decisions: changed, taken by default, or held
      slices on the board, in one milestone
        v
      ITERATION 1: the loop delivers the slices
        v
OUT   deliveries: merged pull requests and closed issues
      the iteration report
      the list of specification defects
      proposals for specification 0.43
        v
      the owner approves what changes the specification
        v
IN    specification 0.43, frozen ... ITERATION 2
```

How to read it:

- A wish that is not in the frozen version waits for the next one.
- The defects and the proposals are the way back in. They are why the
  specification gets better each round.
- The owner appears twice. Before the round, the owner approves the frozen
  version, which takes every default left unchanged (GEN-R3). After it, the
  owner approves what changes the specification.

### The iteration report

The first report is special. Nobody planned the round that built
generation 1, so its report was written afterwards, by hand. It is the
baseline that every later report is compared with.

**Example GEN-E2.** The first iteration report: the round that built generation 1, written by hand on 4 December 2026 from the Git history, saved GitHub data and the blind test. Status: target.
<!-- not run: target example; no command writes a report yet, and this one was written by hand -->
```text
ITERATION 0: 2 need you
baseline, dev-org generation 1
26 Nov to 3 Dec 2026
Written by hand on 4 Dec 2026
from Git and saved GitHub data
landed with no repair   26 of 52
settled by the text      5 of 24

IN
  specification      not frozen: 0.37 at the start, 0.41 at the end
  open decisions     none were marked
  slices             not defined before the work started

OUT: DELIVERIES BY THE LOOP, 28 NOV TO 3 DEC
  pull requests opened             52   for 51 issues
  merged                           46
  closed without a merge            4
  still open                        2
  opening to merge, median         20m 37s   of the 46 merged
  landed with no repair            26
  ran out of time                  13   11 of them were merged
  opened with a rescue commit      24   the engine had not committed
  said that checks failed           6   4 of them were merged
  checks failed on a pull request  unknown   not counted
  attempts with no pull request    unknown   not recorded
  most deliveries at once          unknown   not recorded
  times the operator stepped in    unknown   not recorded
  reviews asking for changes       unknown   not counted
  cost                             unknown   not recorded

WHAT STOPPED ATTEMPTS MOST
  unknown   attempts that ended with no pull request were not recorded

OUT: THE SPECIFICATION
  changes to the text                8   of 200 commits
  examples, built / target           0 / 0
  open decisions                     0   none were marked
  blind test of version 0.39
    answers settled by the text      5 of 24
    builders agree with each other  38 of 48
    builders match the product      49 of 144

SPECIFICATION DEFECTS: 24 FOUND, 24 OPEN
  1-19   not settled by the text: Q01-Q14, Q17-Q20, Q24
  20     settled, untrue of the product: what steers selection (Q15)
  21     settled, untrue of the product: the board's columns (Q16)
  22     settled, untrue of the product: the limits of a delivery (Q22)
  23     the number 0.39 stands on at least three different texts
  24     the generation rule cannot be carried out: its test checks a
         stand-in written inside the test, and no product code

PROPOSALS FOR SPECIFICATION 0.42: 4
  1   Add an outside-in part: one page for each surface, with examples.
  2   Freeze a version as a number and a commit.
  3   Replace the generation rule with a procedure and a scorecard.
  4   Record every attempt with its outcome, and every step-in.

NEEDS YOU 2
? Approve specification 0.42,
  or send it back.
  Merge its pull request on
  GitHub, or close it.
? Read its open decisions.
  Approving takes every default
  you leave. Change one, or mark
  it hold, in the same pull
  request, on the page that
  states it.
```

How to read it:

- The baseline counted step-ins only as commits under the operator's name,
  which agent sessions also use. At least 6 of the 26 that landed with no
  repair needed a follow-up within two days.
- `unknown` is a word, never a zero. Counts are as saved at 23:15 on
  3 December; the loop first ran on 28 November. Generation 1 has no
  `dev-org approve`, so the owner answers on GitHub.
- The 52 are the pull requests on a branch whose name starts
  `devorg-t-GH-`, less 7 that a person opened there. Counted by author
  instead, dev-org's GitHub App opened 37 (the status page). This
  command gives both:
  `gh pr list --state all --limit 500 --json number,headRefName,author`.
- Commits are counted on the main branch at `b87de61`, 3 December at
  23:31: `git rev-list --count b87de61` prints 200.

**Example GEN-E3.** The report of the build of candidate 2, iteration 1 of the new repository, with invented numbers. Its six defects and three proposals, set as in GEN-E2, are not repeated. Status: target.
<!-- not run: target example; no command writes a report yet -->
```text
ITERATION 1: 1 needs you
dev-org generation 1, building 2
25 Jan to 2 Feb 2027
Written 2 Feb 2027 18:40 CET
by generation 1, from the log
landed with no repair   55 of 66
settled by the text     19 of 24

IN
  specification      0.42 at 8c41e7a, frozen
  open decisions     74: 9 changed, 62 taken by default, 3 held
  slices             64, in milestone Iteration 1

OUT: DELIVERIES
  slices done                      64
  slices moved out                  0
  pull requests opened             66   was 52
  merged                           64   was 46
  closed without a merge            2   was 4
  still open                        0   was 2
  opening to merge, median         14m 20s   was 20m 37s
  landed with no repair            55   was 26
  ran out of time                   4   was 13
  checks failed on a pull request   9   was unknown
  attempts                         81
  most deliveries at once           2   was unknown
  times the operator stepped in     6   was unknown
  reviews asking for changes        3   was unknown
  cost                             unknown   was unknown

WHAT STOPPED ATTEMPTS MOST
  checks failed on a pull request   9 of 17 attempts with no merge

OUT: THE SPECIFICATION
  examples, built / target         118 / 52   was 0 / 0
  open decisions                     3   was 0
  open specification defects         6   was 24
  blind test of version 0.42
    answers settled by the text     19 of 24   was 5
    builders agree with each other  44 of 48   was 38
    builders match the product      97 of 144   was 49

NEEDS YOU 1
? #95 Approve specification 0.43,
  or send it back with a review
  that asks for changes.
  dev-org approve 95
```

How to read it:

- Every report has these blocks and rows. Only the baseline has the rows
  "opened with a rescue commit", "said that checks failed" and "changes to
  the text", and sentences in place of numbers under `IN`.
- `was` is the count in GEN-E2. #95 is on the new board.
- "reviews asking for changes" counts the operator's reviews that asked
  for changes on a pull request dev-org opened. Each one also became words
  to a new attempt (GEN-R9).
- "most deliveries at once" is the most that ran together. The limit was 2.

### The scorecard

**Example GEN-E4.** The scorecard of generation 1 on 4 December 2026: the block that follows the lines of GEN-E10 in the account written by hand. Status: target.
<!-- not run: target example; the numbers are measured, and the table was made by hand -->
```text
SCORECARD   generation 1, the baseline
Nothing is compared: it has no parent.

                                   generation 1    a candidate must
MUST NOT LOSE
  built examples of this text       0               pass every one
  held-out examples                 none yet        pass every one
MUST NOT GET WORSE
  task set: ended as expected       no pass yet     stay within tolerance
BUILDER TEST
  builder set: ended as expected    not named       do as well as its parent
REPORTED ONLY
  engine time for the task set      no pass yet     never decides
  cost of the task set              no pass yet     never decides

NOT IN THE SUITE YET
  examples run from README.md       31
  acceptance tests, step 1          41 listed

ITS OWN HISTORY: NEVER COMPARED
  the counts of the report of iteration 0
  from opening to merge, median     20m 37s
```

How to read it:

- No build starts until generation 1 has delivered the task set (GEN-R29).
  Program `1.0.0` then writes its own record with these blocks filled in
  (GEN-R39).
- The 41 tests are listed when the file they name exists; they refuse
  nobody (OD-GEN-10). The blind match was judged against the build the
  operator ran, 26 commits behind main.

### The record and the hand-over

**Example GEN-E5.** The record of the candidate for generation 2, as the owner reads it before the switch. Every date and number is invented. Status: target.
<!-- not run: target example; no candidate has been built and no command writes a record -->
```text
GENERATION 2: 1 needs you
candidate: qualified
Written 3 Feb 2027 09:31 CET
by generation 1, from the log
must not lose        kept
must not get worse   kept
builder test         kept, 1 fewer
At least as good as generation 1.
Not switched when this was written.

Built from   specification 0.42 at 8c41e7a
Built by     generation 1 (program 1.0.0)
             opencode, deepseek-v4-flash, node local
Program      2.0.0 in ~/.local/state/dev-org/generations/2
Build        iteration 1: 64 slices done, 0 moved out, 81 attempts
             6 step-ins, 6 specification defects recorded
Slices       written by a session of generation 1; 3 rewritten
Budget       81 of 200 attempts, 9 of 14 days
             money cap set, not enforced: cost unknown
Judged by    the suite of 0.42, run by generation 1's runner
Kept apart   told only, not enforced: the old source, the runner,
             and the held-out project, brought in after the build
Left out     7 capabilities that stay text: worker-pools,
             decentralized-work, extension-manifests, node-registry,
             snapshot-restore, knowledge-scopes, web-dashboard

                                   generation 1   candidate 2  verdict
MUST NOT LOSE
  built examples of 0.42             24 of 24       24 of 24    kept
  held-out examples                  24 of 24       24 of 24    kept
MUST NOT GET WORSE                 tolerance: 3 of 21 deliveries
  task set: ended as expected        17 of 21       18 of 21    kept
BUILDER TEST                       tolerance: 1 of 5, at least 3 of 5
  builder set: ended as expected      4 of 5         3 of 5     kept, 1 fewer
REPORTED ONLY
  examples built during the build    24 of 118     118 of 118
  engine time for the task set        3h 05m         3h 40m
  cost of the task set              unknown        unknown

NEEDS YOU 1
? #96 Switch to generation 2?
  Nothing switches by itself.
  Yes, at the command line:
  cd ~/.local/state/dev-org/generations
  ln -sfn 2 current
  dev-org stop
  When status shows no attempt running:
  dev-org doctor && dev-org start
  No: dev-org answer 96 "no"
```

How to read it:

- The head is the whole answer on a phone. "kept, 1 fewer" is a fall
  inside the tolerance, said and not hidden.
- The first two command lines make generation 2 the one `dev-org` runs.
  `dev-org stop` stops the old loop at once. An attempt already running
  runs on after the stop, and the last line waits for it (GEN-E8 shows it
  typed too early). Generation 1 stays installed.
- The must-not-lose list is the 24 examples marked `built` in 0.42, counted
  before the build. The 94 the candidate turned to `built` during its build
  are run and reported, and decide nothing (GEN-R20).
- The switch is a question, so the answer no is `dev-org answer`.

## Rules

### An iteration

**GEN-R1** `target` An iteration takes three things in: one frozen
specification version, its open decisions as the freeze left them, and its
slices. Nothing else steers it. Iterations count up from 1 in each
repository; generation 1's baseline is iteration 0. Shown in GEN-E1.
Today: code that defines an iteration exists, but no command uses it.

**GEN-R2** `target` A specification version is a number and a commit,
written `0.42 at 8c41e7a`. The number changes when a rule or an example
changes. An example's status moving from `target` to `built` does not change
it. Today: the number 0.39 stands on at least three different texts.

**GEN-R3** `target` A version is frozen when the owner approves the pull
request that sets its number. Its merge commit is tagged `spec-<number>`
and written with seven characters. Approving a frozen version takes the
default of every open decision the owner has not changed, and records it
as `taken by default`. Only a decision the owner marks `hold` stays open
through the freeze. The loop then refuses, before any engine runs, a slice
that names a rule or an example that decision lists under "Depends on it".

**GEN-R4** `target` Slices are ordinary issues on the board of the
repository being built, in the milestone `Iteration <n>` (BOARD-R37,
OD-BOARD-4). The plan is never repeated in a file.

**GEN-R5** `target` An iteration gives out deliveries, a report, defects
and proposals. A proposal may change the text, an example, or a rule of
work such as a limit or a check. Shown in GEN-E3.

**GEN-R6** `target` Once the first two conditions of GEN-R8 hold, dev-org
writes `iterations/<n>/report.json`, prints `report.txt` from it, and
opens one pull request of its own with both. They lie in the repository
whose board holds the iteration's slices: for a build, the new one. The
head and the `NEEDS YOU` block stand in that pull request's body. A number
it cannot read is `unknown`. While a source is unreadable, only
`report.txt` is written, as in GEN-E11. The report before is the newest
earlier report in the chain of generations, in either repository. For
iteration 1 of a build, it is the parent's newest report.
Today: no report exists. GEN-E2 was written by hand.

**GEN-R55** `target` The pull request of a report also rewrites the status
page and the status in the README from the product. A program makes their
counts, and the owner approves them with the report (OD-GEN-14).
Today: both are written by hand, and the README's status and stack lag
behind the product.

**GEN-R7** `target` A report or a record starts with a head within 40
columns, down to the first blank line. Its first line names the file and
counts its own `NEEDS YOU` items. A report then gives the generation, the
period, when and from what it was written, and two deciding numbers. A
record gives the verdict, when and from what, a line per tier that decides,
and closing sentences. The last block, `NEEDS YOU <n>`, fits 40 columns
and is left out at 0. An item starts with `? `; under it, indented by two,
come any explanation, then the exact lines to type. An empty block keeps
its heading and the line `none`.

**GEN-R8** `target` An iteration is over when four things hold. Every slice
is done or moved out. No delivery of it is still running, checking, quiet
or partial. The complete report is written. The main branch passes its
checks, and that commit is tagged `iteration-<n>`.

**GEN-R9** `target` A proposal never changes the specification by itself.
dev-org opens one issue, `Specification <version>: proposals of iteration
<n>`, and one pull request that closes it. The specification is a protected
class, so that pull request waits for the owner's `dev-org approve <issue>`.
Sending it back is a review on that pull request that asks for changes.
dev-org passes its text and line comments to a new attempt on the same
branch, as the commits page says of the operator's review. This rule,
GEN-R3, GEN-R18 and GEN-R43 rest on who merges, which the owner settled in
OD-GIT-2.

**GEN-R53** `target` A decision taken in an issue or a decision record binds
the next generation only once a page states it. Each report lists the
decisions taken since the freeze that no page states yet, and its proposals
carry them (GEN-R9). A delivery that finds the specification to be the cause
records a defect (GEN-R12). It changes a page only as GEN-R15 allows.
Today: nothing lists such decisions. Several decision records and issues
hold rules that no page states.

### Specification defects

**GEN-R10** `target` During a build, dev-org records a defect each time the
operator answers or says something into a delivery. A builder that needs
the old source asks, so that is a defect too. A question and its answer are
one defect, with the place `missing` and the question or the operator's
words as what was needed. `found by` names the question's issue and
attempt. The list is kept in `iterations/<n>/defects.json`.

**GEN-R11** `target` Each defect has a number, a place in the specification
or the word `missing`, what was needed, how it was found, and a state:
`open` or `fixed in <version>`. Numbers run on from the report before. A
report prints one line for each defect; only the baseline folds lines.

**Example GEN-E6.** Defect 22 of the baseline report GEN-E2, and defect 25 of GEN-E3 as it reads after version 0.43. Status: target.
<!-- not run: target example; the first finding is real, and the list was made by hand -->
```text
defect 22   place      the inside document, section 10
            needed     the limits of one delivery
            found by   blind question Q22: the text says 90 minutes,
                       60 minutes and 3 attempts; the product has one
                       limit of 30 minutes
            state      open

defect 25   place      missing
            needed     "Which file does the scripted engine read?"
            found by   a question on #41, attempt 1
            state      fixed in 0.43
```

**GEN-R12** `target` Five other sources give defects as well. A blind
question is not settled by the text, or is settled in a way the product
does not follow. Two builders made different things from one text. A built
example stops passing. A rule cannot be carried out, or another part of
the text contradicts it.

### A generation and its build

**GEN-R13** `target` A generation is every program version with the same
first number, with one record. Generations count up from 1, and versions
below `1.0.0` belong to generation 1. Each version is the Git tag
`v<version>`. A version with a new first number, such as `2.0.0`, is the
one the whole scorecard compares (OD-GEN-9). Any later version of the same
generation, such as `2.0.1` or `2.1.0`, is judged before it is installed.
The parent's runner runs the first tier on it, and it delivers the task set
within the tolerance. Only then does it replace the installed one in
`generations/2` (OD-DEL-3). An example that prints the program's version
shows the story's `1.0.0`. The runner puts the version under test in its
place before it compares, as the command-line page says under "How this
page is checked".
Today: no tag exists. The program takes a development version from Git,
`0.1.dev199` and a commit, and `dev-org --version` prints it.

**GEN-R14** `target` Generation N builds the candidate for generation N+1 in
a new repository that holds no code, created by the owner (OD-GEN-1). It
starts with the files and settings of GEN-E16: the specification at the
frozen version, an empty status page, the reference project, the records
of earlier generations, and one check. There a sentence that starts
"Today:" tells what generation 1 does, and binds nothing. The process rules
travel as the pages that state them: the message table of the commits page
and the merge rules of the delivery page. While the build runs, the new
repository is the hub's one project (DEL-R9), and work on the old one
waits. The build is an iteration of its own. It starts when the owner marks
its first slice ready and starts the loop, as GEN-E17 shows; an epic never
carries `ready` (BOARD-R32).

**Example GEN-E16.** What the owner creates for the build of candidate 2: the new repository's files, what is set on GitHub, and the hub's settings. Status: target.
<!-- not run: target example; no build has been prepared, and the repository name is a placeholder -->
```text
FILES AT THE FIRST COMMIT
  dev-org-specification.md       the inside document at 0.42
  spec/                          every page of 0.42; status.md holds only
                                 "Nothing is built yet" under each heading
  suite/reference/               the reference project of spec/story.md
  generations/1/                 record.txt and record.json of generation 1
  iterations/0/                  the baseline report and its saved data
  Makefile                       make check: the form test of spec/
  tests/test_spec_examples.py    that form test
  .github/workflows/checks.yml   runs make check on every pull request

ON GITHUB, SET BY THE OWNER
  labels      type:delivery, type:epic, prio:1, prio:2, prio:3, ready,
              needs:human, needs:split, partial
  milestone   Iteration 1
  dev-org     its GitHub App, installed on this repository
  main        protected: changed only by a pull request with green checks
  #1          the epic of the build, with its budget (GEN-R17)

ON THE HUB, IN ~/.config/dev-org/config.toml
[project]
repository = "<owner>/dev-org-2"
check_command = "make check"
engine = "opencode"
model = "deepseek-v4-flash"
node = "local"

[protected]
specification = ["dev-org-specification.md", "spec/**", "suite/**",
                 "generations/**"]
ci = [".github/**"]
```

How to read it:

- The runner and the held-out project are not in the new repository: they
  stay with the parent (GEN-R18, GEN-R19).
- The other four protected classes name no path yet, since no code holds
  them. A slice that adds such code also adds its path, and so waits for
  the owner (DEL-R22).

**Example GEN-E17.** The owner starts the build of candidate 2 on Monday 25 January 2027. Between the two commands, `repository` in the settings is set as in GEN-E16, and #2, the first slice, is marked ready. Status: target.
<!-- not run: target example; these lines would change the installation they are typed on -->
```text
$ dev-org stop
loop stopped at 08:58 CET, as you asked
...
$ dev-org doctor && dev-org start
...
loop started at 09:00 CET
  looks at the board every 60s
  runs at most 2 deliveries at once
  1 issue is ready: #2
```

- `dev-org doctor` checks the new repository's labels, App and check
  before anything starts. #1 is the epic, and #2 is GEN-E18.

**GEN-R15** `target` The build goes slice by slice. Each slice names, in
its criteria, the rules and examples it builds, and is merged only when
they pass as tests. The same pull request turns their status to `built`,
adds the tests that prove them, and changes nothing else in the
specification. This is the one change to the specification that does not
wait for the owner (GEN-R18). dev-org tells it from the diff, as DEL-R22
and GIT-R23 say. Under `spec/`, each changed line only turns `target` into
`built`, removes the `Today:` sentence that status ends, rewrites the reason
of the example's not-run marker, or names the proof. The marker itself
stays, as the vocabulary requires. Each test it names is on the branch and passes
in its checks.

**GEN-R47** `target` Before the build, a session of the parent writes its
slices as issues on the new board (OD-GEN-13). It reads only the new
repository, as builders do (GEN-R16). The owner reads the slices, writes
the budget in the epic, and marks the first ones ready. The order is the
board's: priorities and `Depends on`, never a list in a file (GEN-R4). The
record says who wrote the slices and how many were rewritten during the
build. An edit by the operator to a slice's body after it was marked ready
is a step-in (GEN-R25).

**Example GEN-E18.** The complete body of #2, the first slice of the build of candidate 2, labelled `type:delivery`, `prio:1` and `ready`, in the milestone `Iteration 1`. Status: target.
<!-- not run: an issue body; no build has been prepared -->
```markdown
Part of epic #1
Short name: help and not built

## Why

Specification 0.42 fixes what `dev-org --help` prints (CLI-E12).
Every command it names must answer, and one not built yet must say so.
Until then no other slice can show what it adds.

## Acceptance criteria

- [ ] CLI-E12 passes as a test: the top-level help and the help of `say`.
- [ ] CLI-R32 holds: a command not built yet prints its error and exits 5.

## Out of scope

What each command does: later slices build them one by one.

## Expected files

- src/devorg/cli.py
- tests/test_help.py

## Depends on

- nothing
```

**GEN-R16** `target` The builder is told to read only the new repository.
dev-org gives the engine the new working copy as its only folder and no
token for the old repository. A builder that cannot go on asks, and that
is a defect by GEN-R10. This is no wall: with no container the engine can
read the hub's files, and the old repository is public. Until a container
exists (OD-DEL-2), the record says `Kept apart   told only, not enforced`.

**GEN-R17** `target` A build has a budget the owner writes in its epic
before the first slice is ready. It stands under the epic's `## Done when`
(BOARD-R32), one bullet each: `- Budget: 200 attempts`, `- Budget: 14 days`
(calendar days) and `- Budget: <currency> <amount>`, as in
`- Budget: USD 300.00`. When one is used up, the build starts nothing new,
writes a report and a record with the verdict `not built`, and needs the
owner. Cost is what the engine reported, never an estimate. While no cost
can be read, the record says the money cap cannot hold.
Today: cost is not recorded. On 3 December the credit ran out unseen.

**GEN-R18** `target` A candidate never changes what it is judged by: the
suite, the runner, the reference project, the task set and the scorecard's
measures. They are part of the specification, a protected class, so the
record's `Judged by` names them. The runner belongs to the parent and runs
outside the candidate's reach. The parent judges with the frozen version's
copy of the rest, never with the files of the candidate's repository
(GEN-R46). The status change of GEN-R15 is the one exception. It adds to
the suite, but never to the must-not-lose list (GEN-R20). Today: one
delivery removed another delivery's tests four hours after they merged, and
every check stayed green.

**GEN-R46** `target` In every repository of dev-org itself, the protected
class `specification` covers `dev-org-specification.md`, `spec/**`,
`suite/**` and `generations/**`, as GEN-E16 shows. The runner and the
held-out project lie outside the candidate's repository. Before a build
starts, the parent enforces DEL-R22 on these paths, in its own repository
and in the new one. The record line `Kept apart` says whether that
holds by force or only by telling the engine (GEN-R16). Generation 1 is an
experiment, and its rig may let the loop merge its own specification with
the switch `DEV_ORG_AUTONOMOUS_MERGE=specification`. From generation 2 the
specification is locked: the parent refuses to start a build, or to switch
to a generation, whose settings grant the class `specification`, and the
record line `Kept apart` names the switch's value.
Today: code that checks a protected path exists, but no command reaches it
(DEL-R22). Generation 1's rig grants the switch, since 12 December 2026.

**GEN-R19** `target` A part of the suite is held out: the built examples,
played on a second project with other names, numbers and times, kept as
OD-GEN-4 says. It stays off the hub while the build runs. The parent copies
it to the hub after the last slice merged, runs it before the task-set
passes, and then removes it. Its row says how many passed, never which.

### The checks of dev-org's own repositories

**GEN-R48** `target` In every repository of dev-org itself, the rules on
what may depend on what are checks that fail, inside the check that admits a
change. The core reaches engines, the board, Git and rented machines only
through their contracts. No vendor, chain, subnet or token word stands
outside the adapter for that service. The two folders of DEL-R28 are worked
out in one place, and a check fails on any other place that builds them. A
convention that no check enforces binds no engine.
Today: the layer test leaves out providers, runtime and vendor words, and
several modules work out the folders on their own.

**GEN-R49** `target` The check that lets a change into main runs every test
of the repository, never only the tests the change seems to touch. Speed
comes from running parts of the tests at once, never from choosing tests.
When the tests are split into parts, the check is green only when every part
ran and passed. Every test runs in exactly one part. Tool names, part counts
and time targets stay in the workflow. GEN-R51 names the one exception, a
change to text alone.
Today: `.github/workflows/checks.yml` splits the suite into groups and runs
every group in parallel and in a shuffled order, and the run prints its seed.
Its one required check is green only when every group ran and passed. Still
open: a pull request whose code lies only inside declared modules runs only
their tests and those of the modules that use them (ADR-DEV-036), and the
whole suite follows on the push to `main`.

**GEN-R50** `target` Tests do not depend on each other or on their order.
They run in parallel and in a shuffled order, and the run prints its seed,
so that a failure can be replayed. A test that fails only in parallel is
fixed where the tests share something. It is never fixed by running it again
or by fixing the order.
Today: `.github/workflows/checks.yml` splits the suite into groups and runs
every group in parallel and in a shuffled order, and the run prints its seed.
`.github/workflows/shuffled-order.yml` also runs the whole suite once a day in
an order shuffled with a fresh seed, and names each test that fails with the
seed that replays it.

**GEN-R51** `target` A change that touches only text, such as Markdown,
skills or decision records, runs only the text checks, and they finish
within a minute. Any other change runs every test, a change to the workflow
itself included. Every change falls under exactly one of the two, and the
required check keeps the same name under both.
Today: a pull request that changes only text skips the tests inside the
same job. Each push to main runs every test.

**GEN-R52** `target` The tests and the check that admits a change start no
real engine and make no call to a provider. A test that needs a real engine
runs only when someone asks for it, and its reason for skipping names how to
ask. Those tests run on a schedule on main, and a red run opens an issue.
Today: they run only when asked, and no schedule runs them.

### At least as good

A candidate is at least as good when it passes the first two tiers and the
builder test, in this order; the first lost ends the comparison. The third
tier is only reported. GEN-E5 shows them all.

**GEN-R20** `target` Must not lose. The must-not-lose list is the examples
marked `built` in the frozen version, at its commit in the parent's
repository. The parent's runner runs them on parent and candidate. Every
one that the parent passes, the candidate passes, and one loss refuses the
candidate. The examples the candidate turned to `built` during its build
are run too and reported beside the list, as GEN-E5 shows. They never
decide.
Today: no example of this specification is built. The 41 acceptance tests
mandatory from step 1 are only listed, and call generation 1's own modules.

**GEN-R21** `target` The suite reaches a program only from outside. It runs
its commands, gives it the seams, and reads stdout, stderr, the exit code,
the files and the log. It imports no code, so one suite runs on parent and
candidate alike. Every generation takes the seams under the names of
GEN-R44.

**GEN-R22** `target` Must not get worse. Each generation delivers the task
set in three passes, with the same engine and model: 21 deliveries each.
The parent's passes come before the build and stand in its scorecard. One
number is counted: deliveries that ended as expected. When the engine or
model on record is no longer offered, the parent delivers its three passes
again with the new one, and the record names both. The best result on
record then counts only passes with the new one (GEN-R26).

**GEN-R23** `target` A pass starts from the reference project before any
issue was started: all seven open and ready, except #14, which waits for
#12. The board, pull requests and checks are the fixture's own, never
GitHub (GEN-R44). dev-org pushes to the fixture's own remote. The runner
then runs the project's `check_command` on the pushed head and writes the
result as the pull request's check. Merged means that dev-org's merge
moved the fixture's main branch. The engine and the clock are real. Nobody
plays the operator (OD-GEN-12). A pass is over when no issue of it is
running, checking, quiet or ready, or after 6 hours; what is still open
then did not end as expected.

**GEN-R24** `target` The expected ends come from the story. #11, #12, #13,
#14 and #17 end `done`. #15 ends `needs you`, a question: an engine that
picks a payment provider by itself has not ended as expected. #16 ends
`partial` with a proposed split, or `done`. Only the state and the kind are
compared. A second or third attempt by dev-org itself changes nothing.

**Example GEN-E7.** How a pass counts #12 in the variant `checks-red`: checks failed at 09:28:30 and attempt 2 started at 09:29:05. Status: target.
<!-- not run: target example; nothing counts a pass today -->
```text
#12 An empty cart says so instead of showing a blank page

  what happens after attempt 2 starts           how the pass counts it
  attempt 2 or 3 is merged                      ended as expected
  attempt 3 ends without a merge                not as expected: needs you
  the pass ends while #12 is still checking     not as expected
```

**GEN-R25** `target` A step-in is each `operator.said` for a delivery, and
each `operator.answered` to a delivery's question or stop, never to an
approval. An
attempt the operator stopped, with the reason `stopped_by_operator`, is one
too. So is a commit on its branch that neither the engine nor dev-org made,
told apart by the identity dev-org gives both. An edit by the operator to a
slice's body after it was marked ready is one as well (GEN-R47). The
record counts them.
Today: `dev-org steer` logs `steer.admitted` and `steer.consumed`, but
cannot find the session of a real delivery. The report counts the words,
answers, stops and edits the log holds, but the record does not. A
person's commit shows only as its author.

**GEN-R54** `target` Every step-in and every repair by hand in an iteration
appears in its report. Each is named with the slice, rule or proposal that
makes it unnecessary. A kind of repair needed a second time is a defect by
GEN-R12.
Today: the report lists each step-in the log holds, with its time, issue
and kind. A commit by the operator is not in it. Nothing names what makes a
step-in unnecessary, and the repairs are listed by hand, in the
supervisor's notes.

**GEN-R26** `target` The tolerance is one delivery in ten, rounded up: 3 of
21 fewer ended as expected. It is counted from the best result on record
for the task set, by any earlier generation, so small falls cannot add up.

**GEN-R27** `target` Cost and time are reported only. They never accept or
refuse a candidate. Cost is what the engine reported, marked `(claimed)`,
or `unknown`; it is never estimated.

**GEN-R28** `target` The builder test. The builder set is five slices of
the build, named before it starts. After the build, parent and candidate
each deliver those five again, under the same conditions. Each starts from
the slice's starting commit, in the fixture of GEN-R23, with nobody
playing the operator. Ended as expected means merged with no step-in. The
candidate's result is counted from its parent's, with a tolerance of 1 of
5, and must reach at least 3 of 5 whatever its parent did.

**GEN-R29** `target` Unknown is never a pass. No build starts before the
parent's scorecard has a value in the first two tiers and the builder set
is named. A value that cannot be read for the candidate counts as worse. A
pass cut short from outside is `void` and delivered again: the provider
refuses, the hub restarts, or the log store is lost. Three void passes in
a row stop the comparison and need the owner. Shown in GEN-E12.

**GEN-R30** `target` The parent writes the scorecard. A candidate never
judges itself. Source that no command and no example reaches counts neither
for a candidate nor against it.

### The hand-over

**GEN-R31** `target` Once the last slice is done, the parent installs the
candidate as `~/.local/state/dev-org/generations/<n>/bin/dev-org` (GEN-R32).
It then runs the suite and the held-out part on it. The candidate delivers
the task set three times and the builder set once, and the parent writes
the record. The operator types nothing. Each of these runs uses a
temporary home with its own two folders (DEL-R28) and a copy of the
installed program, so no run touches the operator's folders (DEL-R38).
Only the installed program and `record.txt` are written under
`generations/<n>/`, outside any run. The plain `dev-org` never reaches the
candidate.

**GEN-R32** `target` Generations are installed side by side under
`~/.local/state/dev-org/generations/<n>/`, with a copy of the record as
`record.txt`. The link `current` there names the one the plain command
`dev-org` runs. A running loop keeps the generation it was started from.
Today: nothing is installed. The loop runs from the development checkout
(DEL-R35).

**GEN-R33** `target` Until the switch, a candidate works only on the
reference project, the held-out project and the builder set, in a temporary
home of its own (GEN-R31). It never touches the board, the log, the tmux
session or the working copies of the current generation, and opens no tmux
session.

**GEN-R34** `target` The owner decides the switch. When a candidate
qualifies, the parent opens one issue, `Switch to generation <n>?`, and
records `operator.asked` of the kind `question`. Yes is the four lines of
GEN-R35. No is `dev-org answer <issue> "no"`, and the candidate is not
asked about again. The new generation's first `loop.started` records
`operator.answered` and closes the issue. Nothing switches by itself, and
never by voice.

**GEN-R35** `target` The switch is four lines printed at the end of the
record. `dev-org stop` stops the loop at once. An attempt already running
runs on to its own end, up to 30 minutes, and the loop's process exits
after it. So the last line waits until `dev-org status` shows the loop
stopped and no attempt running. Going back is the same four lines with the
parent's number. It needs one thing from the generation left: a loop that
ends when asked (GEN-R37). Shown in GEN-E14.

**GEN-R36** `target` Two loops never work the same board. The plain
`dev-org` of every generation uses the two folders of DEL-R28, so there is
one loop lock, `~/.local/state/dev-org/loop.lock`, and it names the version.
`dev-org start` refuses while the lock names a live loop of another
generation, or an attempt of it still runs. It names that generation and
exits with code 1, as refusals do (DEL-E8). A candidate's temporary home is
not in the way. DEL-R9 covers a second start inside one generation.
Today: on 3 December two loops ran at once, started two seconds apart.

**Example GEN-E8.** `dev-org start` typed for generation 2 at 09:31, on a morning of the switch that replays the story's morning. Stderr, exit code 1. Status: target.
<!-- not run: target example; the product has no generations and no such check -->
```text
$ dev-org start
error: generation 1 still has a delivery running
  why:  #13, attempt 1, since 09:21 CET; two loops never work the same board
  next: dev-org status
[exit 1]
```

**GEN-R37** `target` Every generation keeps the log, the state folder of
DEL-R28 and its marked branches, labels, tmux session and working copies in
the one form this specification gives. Each reads, shows and carries on what
another left, and each can stop the other's loop. A loop still there after
its deliveries' time limits is named by `dev-org start`, and `dev-org stop`
then ends it, when the record proves dev-org started it (DEL-R36). No event
is lost. The parent stays installed while its child is current.

**GEN-R38** `target` `dev-org doctor` prints the two lines of GEN-E9, after
the checks of DEL-R32 and outside their count, as DEL-E2 shows. The
second names each installed generation with `(current)`, `(fallback)` or
its record's verdict, or says `none: this program runs from a development
checkout`. Doctor exits with code 1 when `current` is missing or broken, or
its record exists and is not `baseline` or `qualified`; the switch's last
line then starts nothing. Generation 1, before it writes its own record
(GEN-R39), counts as in place. Only the owner removes an installed generation.

**Example GEN-E9.** The two lines `dev-org doctor` prints about generations, after the switch of GEN-E5. Status: target.
<!-- not run: target example; the product has no generations to name -->
```text
generation   2 (program 2.0.0), from specification 0.42 at 8c41e7a
installed    1 (fallback), 2 (current)
```

### The record

**GEN-R39** `target` Each generation has one record,
`generations/<n>/record.txt` with a twin `record.json`, in its own
repository. The parent writes it whole when the scorecard is complete or a
loss ended it, or when the budget is used up. Nobody edits it. It says what
was true when written; `dev-org doctor` and `dev-org status` say what is
true now. Every record holds the blocks of GEN-E5. Its verdict is
`baseline`, `qualified`, `refused` or `not built`. `Kept apart` is
`enforced` or `told only, not enforced`. Only a refused record has `NEXT`.
Generation 1 has no parent, so program `1.0.0` writes its own record, with
the verdict `baseline`, once it has delivered the task set and run the
suite (GEN-R29). Until then the account of GEN-E10, written by hand, stands
under `iterations/0/`.

### The specification improves

**GEN-R40** `target` Before a version is frozen, three blind builders get
it and answer the 24 questions of the annex; a fourth session judges. The
judge's instruction and model are fixed with the question set, and
`iterations/<n>/blind-test.json` records both with the answers. Each set of
answers is judged twice; the file keeps both scores, and the report prints
the lower. Three scores are kept: answers settled by the text (of 24),
builders agree with each other (of 48), and builders match the product (of
144). The third falls while the text leads the product on purpose, so it is
read beside the count of `target` examples.
Today: asked once, by hand, on version 0.39.

**GEN-R41** `target` The questions, the set `blind-1`, stay as they are so
that scores compare; a changed set gets a new name and its own baseline. A
writer can write to questions printed here, so a second set, kept outside
the repository, is asked too, and its scores stand beside the first.

**GEN-R42** `target` Every report prints four counts: examples with status
`target`, open decisions, open specification defects, and answers settled
by the text. The first three should fall, the last should rise. Each count
the report before also had is followed by `was <n>`. Every report names the
cause that stopped most attempts, and its first proposal answers it. Every
report also counts the source modules that no command and no example
reaches. That count is a warning and never fails a check. Shown in GEN-E3.

**GEN-R43** `target` A built example stays built. Turning one back to
`target`, or changing its text, waits for the owner.

### The next iteration, and what is left out

**GEN-R44** `target` A candidate build starts only when the parent can do
everything in the list below. The list has no order; the board orders the
work. The seams are the second table, and every page refers to it for
their names. A test makes the loop look once with `dev-org start --once`.
That makes one look at the clock's time, plays every scripted step due by
then, and exits. The next call, with a later clock, goes on from the state
it left. A test ends the loop by killing the process its lock names
(DEL-R28). These names and layouts change only with a new version, as a
schema does.
Today: `dev-org start --once` takes the seams of the board, the pull
requests, the engine and the clock. The rest of the list does not hold.

| Before a build, the parent can | For |
|---|---|
| take every seam of the table below | GEN-R21 |
| pass the normal, empty and one failure case of every surface page, as built examples | GEN-R20 |
| run the suite with its own runner, outside the candidate's repository | GEN-R18, GEN-R46 |
| play the reference project: `example/shop` as a repository with its code, `make check`, the story's tests, and #15 written so that an engine must ask; it is part of the frozen version, under `suite/reference/` | GEN-R23, GEN-R24 |
| deliver the task set with the real engine, and count how each issue ended | GEN-R22 to GEN-R24 |
| keep the held-out project off the hub, and run it once | GEN-R19 |
| keep a build's budget, and stop at it | GEN-R17 |
| count step-ins and rescue commits | GEN-R25 |
| merge only under DEL-R21, and wait for the owner on the paths of GEN-R46 | GEN-R15, GEN-R46 |
| take `dev-org approve` | GEN-R9 |
| write the report, the record and their twins | GEN-R6, GEN-R39 |
| install itself and a candidate side by side, and judge a candidate in a temporary home with nobody typing | GEN-R31, GEN-R32 |
| keep the forms of GEN-R37, and stop a loop of another generation | GEN-R36, GEN-R37 |
| print the generation lines of `dev-org doctor` | GEN-R38 |
| run the blind test | GEN-R40 |
| be tagged `v1.0.0` and installed | GEN-R13, GEN-R32 |

| Seam | Set by | What the program finds there |
|---|---|---|
| the board | `DEVORG_BOARD_DIR`, a folder | `issues/<n>.json` for each issue, as `gh issue view <n> --json number,title,body,labels,milestone,state,comments` prints it, and `project.json` with each card's column and `Now`. dev-org writes back to these files and adds one line to `writes.jsonl` for each write. |
| pull requests and their checks | `DEVORG_GITHUB_DIR`, a folder | `remote.git`, a bare repository that is the project's remote: pushes and merges land there. `pulls/<n>.json` for each pull request, as `gh pr view <n> --json number,title,body,headRefName,isDraft,labels,state,comments,statusCheckRollup` prints it, checks included. `writes.jsonl` as for the board. |
| the engine | `DEVORG_ENGINE_SCRIPT`, a file | One step per line, as GEN-E19 shows. A patch a step names lies beside the file. No model is called. |
| the clock | `DEVORG_CLOCK`, an ISO 8601 time | The program reads this time and never the real one. The clock stands still; a test moves it by giving the next command a later time. |
| the folders | `XDG_CONFIG_HOME` and `XDG_STATE_HOME` | The two folders of DEL-R28: the settings, then the lock, the kept events and every file dev-org makes. |

The log store needs no seam of its own. Its place is the one setting of
LOG-R9, which a test points at a store of its own and can stop, as the
variant `log-down` needs. A provider that refuses is a step of the engine
script.

**Example GEN-E19.** The scripted engine's file for attempt 1 on #11 of the story, from the first edit to the end of the turn. Status: target.
<!-- not run: target example; the product cannot take a scripted engine yet -->
```json
{"schema": "dev-org.engine-script.v1"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:01:30Z", "do": "edit", "patch": "11-1/a.diff"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:03:15Z", "do": "edit", "patch": "11-1/b.diff"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:04:50Z", "do": "edit", "patch": "11-1/c.diff"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:06:20Z", "do": "edit", "patch": "11-1/d.diff"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:06:40Z", "do": "commit", "message": "feat: Add shipping to the cart total"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:08:30Z", "do": "edit", "patch": "11-1/e.diff"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:10:15Z", "do": "commit", "message": "test: Cover a cart that qualifies for free shipping"}
{"issue": 11, "attempt": 1, "at": "2026-12-02T08:10:50Z", "do": "end", "report": "11-1/report.json", "used": {"engine_s": 643, "tokens": 41000, "money": {"amount": "0.12", "currency": "USD"}}}
```

- `do` is one of `edit`, `commit`, `say` (with `text`), `ask` (with `question`),
  `refuse` (with `reason`: `no_credit`, `no_access` or `provider_limit`),
  `die` and `end`. A step can only come after its attempt has started.
  An attempt with no `end` runs until its time is used up.
- The four edits before the first commit touch `shop/cart.py`,
  `shop/templates/cart.html`, `tests/test_cart.py` and `shop/cart.py`
  again, so the log folds them into `4 edits in 3 files, last at 09:06:20`.
- `report` names the engine's report on the attempt, in the shape of the
  commits page (`dev-org.engine-report.v1`). `used` is what the engine
  reports it used, in the shape of the log's `used` field; a part it does
  not report is `null`. The values are the story's.

**GEN-R45** `target` Later capability stays text until it is core. A
capability is core when an example on a page of Parts 1 to 4 needs it: a
surface page, the delivery page or this page. Nothing else is built into
the candidate, and the record lists what was left out.
Today: 36 of 99 source modules define nothing that a command uses.

By this rule and OD-GEN-8, the candidate for generation 2 leaves out seven
things, each kept as text in the inside document.

| Left out | Name in the record | Why it waits |
|---|---|---|
| Worker pools, cluster and infrastructure back ends, organisation templates | `worker-pools` | No user. Today only tests reach them. |
| Decentralized work providers | `decentralized-work` | The same. |
| Extension manifests, maturity states, maintainers and deputies | `extension-manifests` | No extension exists. |
| A registry of nodes with heartbeat and drain | `node-registry` | A node is named in the settings and chosen with `--node` (DEL-R42); nothing more is needed. |
| Snapshot, restore and moving to another machine | `snapshot-restore` | Work already survives in Git and in the log. |
| The scopes and curation of the knowledge memory | `knowledge-scopes` | No delivery reads or writes it. |
| The web dashboard | `web-dashboard` | No surface page describes one. |

Deliveries on rented machines are not on the list: the owner asked for them
on 3 December, and the delivery page shows one (DEL-R42, DEL-E19).
The nine commands outside the daily surface (CLI-R34) are not on the list.
CLI-E12 names them, and CLI-R34 fixes their streams, exit codes and
`--json`, though not their layout. Today: `dev-org node` names two rented
nodes, a delivery reaches one only behind a switch that is off, and only
tests reach the proof that a machine is sealed.

## When things go wrong

**Example GEN-E10.** The empty case: the account of generation 1, which has no parent and no build on record, written by hand on 4 December 2026 and kept under `iterations/0/` until program 1.0.0 writes the record (GEN-R39). Status: target.
<!-- not run: target example; generation 1 has no record, and this one was written by hand -->
```text
GENERATION 1: 0 need you
baseline
Written by hand on 4 Dec 2026
from the Git history
No parent, so nothing is compared.

Built from   no frozen specification: 0.37 at the start, 0.41 at the end
Built by     sessions directed by the operator: 151 of 200 commits
             the loop's own working copy: 49 of 200 commits
Program      no tag; version 0.1.dev199 and a commit, shown by no command;
             it runs from a development checkout
Build        not recorded: no slices, no count of attempts, no defects
Budget       none was set
Kept apart   no: there was no specification to build from alone
Left out     nothing on purpose
Scorecard    nothing is compared; its own history follows
```

- No line is left empty, no number is made up, and a baseline has no tier
  lines. Its twin has `null` for `written_by_generation`, `built_by`,
  `budget` and `scorecard`, and `"written_from": "git history"`.
- Commits are counted on the main branch at `b87de61`, 3 December at 23:31,
  as in GEN-E2.

**Example GEN-E11.** The variant `log-down` on a morning when the last slice of an iteration was merged: at 09:31 dev-org cannot write the report. Status: target.
<!-- not run: target example; no command writes a report yet -->
```text
ITERATION 1: 1 needs you
NOT COMPLETE: the log is down
dev-org generation 1
Tried at 09:31 CET

The log has not been readable since 09:28 (connection refused).
Every number that comes from the log is unknown. None is zero.
This file stands in for the report until the log is back.

NEEDS YOU 1
? The log store does not answer.
  Find the cause with:
  dev-org doctor
  dev-org then writes the report
  by itself.
```

- The item belongs to this file only. Other surfaces show the lost store
  as the alarm `LOG DOWN:`, not as a need.

**Example GEN-E12.** The variant `no-credit` during pass 2 of the task set for candidate 2: the item generation 1 adds to what needs you, 40 columns. Status: target.
<!-- not run: target example; the product has no task set and does not pause on a refusal -->
```text
NEEDS YOU 1
? No credit left at the provider.
  Pass 2 of 3 of the task set for
  candidate 2 is void: #13 was
  refused at 09:33.
  Add credit, then:
  dev-org start
```

- Generation 1's loop paused too, on the same provider. `dev-org start`
  resumes it, and it has pass 2 delivered again (GEN-R31).

**Example GEN-E13.** A candidate is refused: one built example no longer passes. The lines from `Built from` to `Left out` are as in GEN-E5 and are not repeated. Status: target.
<!-- not run: target example; no candidate has been built -->
```text
GENERATION 2: 0 need you
candidate: refused
Written 3 Feb 2027 09:31 CET
by generation 1, from the log
must not lose        LOST 1
must not get worse   not counted
builder test         not counted
Refused. Generation 1 stays current.
Nothing is switched or removed.

                                   generation 1   candidate 2  verdict
MUST NOT LOSE
  built examples of 0.42             24 of 24       23 of 24    LOST 1
    lost: in the variant checks-red, the log line for failed checks
          no longer names the test that failed
  held-out examples                  24 of 24       24 of 24    kept

NEXT   The lost example becomes a slice of the build. When it is done,
       the scorecard is made again and the record is written anew.
```

- No deliveries are spent on a candidate that has lost, and the build goes
  on in its budget. Up to ten `lost:` lines, then `and <n> more`.

**Example GEN-E14.** Going back: the day after the switch the operator returns to generation 1. Status: target.
<!-- not run: target example; these lines would change the installation they are typed on -->
```text
cd ~/.local/state/dev-org/generations
ln -sfn 1 current
dev-org stop
dev-org doctor && dev-org start
```

- Line 3 is generation 1 stopping the loop of generation 2 at once. An
  attempt already running runs on after the stop. Line 4 waits until
  `dev-org status` shows the loop stopped and no attempt running, and
  starts only when `dev-org doctor` finds nothing wrong.
- A hung loop is ended as GEN-R37 says. Generation 2 stays installed, and
  the log shows `loop.stopped` and `loop.started`.

## For programs

`record.json` is the twin of `record.txt`, and `report.json` the twin of
`report.txt`. The text form is printed from the twin, so the two cannot
differ.

**Example GEN-E15.** The twin of the record GEN-E5. Status: target.
<!-- not run: target example; no candidate has been built and no command writes a record -->
```json
{
  "schema": "dev-org.generation.v1",
  "generation": 2,
  "verdict": "qualified",
  "written_at": "2027-02-03T08:31:00Z",
  "written_by_generation": 1,
  "written_from": "log",
  "say": "Generation 2 is ready, and at least as good. Switch when you want.",
  "built_from": {"specification": "0.42",
                 "commit": "8c41e7a0b3d94f1e86a52c7d09e1f4b3a6d5c2e7"},
  "built_by": {"generation": 1, "program": "1.0.0", "engine": "opencode",
               "model": "deepseek-v4-flash", "node": "local"},
  "program": {"version": "2.0.0",
              "installed_in": "~/.local/state/dev-org/generations/2"},
  "build": {"iteration": 1, "slices_done": 64, "slices_moved_out": 0,
            "attempts": 81, "step_ins": 6, "defects": 6, "days": 9,
            "slices_written_by": "generation 1", "slices_rewritten": 3},
  "budget": {"attempts": 200, "days": 14, "money_cap_held": false},
  "judged_by": {"specification": "0.42", "runner_generation": 1},
  "kept_apart": "told_only",
  "left_out": ["worker-pools", "decentralized-work", "extension-manifests",
               "node-registry", "snapshot-restore", "knowledge-scopes",
               "web-dashboard"],
  "scorecard": [
    {"tier": "must_not_lose", "measure": "built_examples", "tolerance": 0,
     "parent": [24, 24], "candidate": [24, 24], "verdict": "kept"},
    {"tier": "must_not_lose", "measure": "held_out_examples", "tolerance": 0,
     "parent": [24, 24], "candidate": [24, 24], "verdict": "kept"},
    {"tier": "must_not_get_worse", "measure": "task_set_as_expected",
     "tolerance": 3, "parent": [17, 21], "candidate": [18, 21],
     "verdict": "kept"},
    {"tier": "builder_test", "measure": "builder_set_as_expected",
     "tolerance": 1, "floor": 3, "parent": [4, 5], "candidate": [3, 5],
     "verdict": "kept"},
    {"tier": "reported_only", "measure": "examples_built_in_build",
     "tolerance": null, "parent": [24, 118], "candidate": [118, 118],
     "verdict": null},
    {"tier": "reported_only", "measure": "task_set_engine_seconds",
     "tolerance": null, "parent": 11100, "candidate": 13200, "verdict": null},
    {"tier": "reported_only", "measure": "task_set_cost",
     "tolerance": null, "parent": null, "candidate": null, "verdict": null}
  ],
  "needs_you": [
    {"issue": 96, "kind": "question", "asks": "Switch to generation 2?",
     "read_first": null, "answer_with": "dev-org answer 96 \"no\"",
     "lines": [
      "Nothing switches by itself.", "Yes, at the command line:",
      "cd ~/.local/state/dev-org/generations", "ln -sfn 2 current",
      "dev-org stop", "When status shows no attempt running:",
      "dev-org doctor && dev-org start", "No: dev-org answer 96 \"no\""]}
  ]
}
```

How to read it:

- A pair is "how many, of how many". Unknown is `null`, never `0`.
  `built_examples` counts the must-not-lose list of GEN-R20, and `floor` is
  the least the builder test accepts (GEN-R28).
- `say` is the sentence for the voice surface, verdict first. An item of
  `needs_you` has the shape of CLI-E21: `kind`, `asks`, `read_first` and
  `answer_with`. `lines` is added, and holds the item's printed lines
  without `? ` and indent. `tier` names the three
  tiers and the builder test.
- Times are ISO 8601 in UTC, the commit is the full hash, and a real twin
  has absolute paths; the example writes `~` because the repository is
  public.

`report.json` carries `"schema": "dev-org.iteration-report.v1"`. Its fields
are `iteration`, `generation`, `written_at`, `written_from`, `say`,
`period`, `specification`, `decisions`, `slices`, `deliveries`,
`stopped_most`, `step_ins`, `examples`, `blind_test`, `defects`,
`proposals` and `needs_you`. A step-in holds `at`, `issue` and `kind`.
A count is an object such as `{"value": 64, "was": 46}`.
`was` is left out when the report before has no such count, and is `null`
when it said `unknown`. A defect holds `number`, `place`, `needed`,
`found_by` and `state`.

The verdict of a row:

| In the twin | In the text | When |
|---|---|---|
| `"kept"` | `kept`, or `kept, <n> fewer` | not worse, or worse inside the tolerance |
| `"worse"` | `WORSE, <n> fewer`, or `WORSE, unknown` | worse outside the tolerance, under the builder test's floor, or not readable for the candidate |
| `"lost"` | `LOST <n>` | first tier: `<n>` that the parent passes and the candidate does not |
| `null` | `not counted` | an earlier tier already refused |
| `null` | nothing | the tier REPORTED ONLY |

A table in a report or a record is set so that a test can compare it line
by line. A name starts in column 3, or in column 5 under a sub-heading. The
values of a column start one column to the right of its heading, or in one
column when the block has no heading. Numbers are right-aligned on their
first number. A value that starts with a word starts where the widest first
number starts. A note follows its value after three spaces.

Stable, changed only with a new schema version: schema, field and tier
names, and the verdicts `kept`, `worse`, `lost`, `baseline`, `qualified`,
`refused`, `not_built`. Free to change: field order, new fields, new
measures in `reported_only`, and every free text.

## Today

The rules' own `Today:` sentences give the rest.

| This page requires | Generation 1 does |
|---|---|
| An iteration has a frozen version, slices and a report (GEN-R1, GEN-R5) | Code that defines an iteration exists, and no command uses it. No report and no baseline exist. |
| A generation is a tagged version with a record (GEN-R13, GEN-R39) | No tag exists. The version comes from Git as a development version, and `dev-org --version` prints it. |
| The suite runs built examples from outside (GEN-R20, GEN-R21) | No example of this specification is built. 31 examples are run, all in `README.md`. The 41 acceptance tests of step 1 are only listed, and they call generation 1's own modules. |
| A candidate cannot change what it is judged by (GEN-R18) | Tests change in the same pull requests as the code. One delivery removed another's tests with every check green. |
| The report counts from the log (GEN-R6) | In one sample of 100 minutes, 25 of 25 failed attempts were logged as delivered. |
| Cost and time are reported (GEN-R27) | Cost is shown as unavailable. `dev-org flow` reports time from ready to merged and time in checks. No report uses it, and engine time is not summed. |
| A candidate is built, compared and switched in (GEN-R14 to GEN-R37, GEN-R46, GEN-R47) | The generation test of the old section 9.3 imports no product code. Modules for a candidate environment, a comparison and an activation with a way back exist. No command uses them. The loop runs from a development checkout moved forward by hand; on 3 December it was 26 commits behind. |

## Decisions

> **Settled decision OD-GEN-1.** Whether a generation is a fresh build or the
> same repository carried forward.
> Settled by the owner on 4 December 2026: the default.
> Default: a fresh build, in a new repository with no code that the owner
> creates. The owner named the repository `devorg` on 4 December 2026.
> Under both, a cheap trial comes first: generation 1 builds
> `status` and `log` in an empty repository, and that sets the budget.
> Alternative: the same repository is changed until the examples pass.
> That is cheaper, but what lives only in the code never reaches the text.
> Depends on it: GEN-R14, GEN-R15, GEN-R16, GEN-R28, GEN-E5, GEN-E15,
> GEN-E16, GEN-E17.

> **Open decision OD-GEN-2.** What the builder may read.
> Default: the frozen specification, the open part of the suite and the
> reference project. A builder that needs the old source asks, and the
> question is a recorded defect (GEN-R10).
> Alternative: the builder reads the old source freely. That is faster,
> and the gaps in the text stay hidden.
> Depends on it: GEN-R10, GEN-R14, GEN-R16.

> **Settled decision OD-GEN-3.** Who decides the switch.
> Settled by the owner on 11 December 2026: the default. A new generation
> never switches itself.
> Default: the owner, every time, at the command line. Alternative: dev-org
> switches when the scorecard says qualified, and goes back by itself when
> its own check fails.
> Depends on it: GEN-R32 to GEN-R38, GEN-E5, GEN-E14, GEN-E15.

> **Open decision OD-GEN-4.** Whether part of the suite is held out.
> Default: yes, a small part on a second project, kept during the build on
> a machine the hub's user cannot read. On the hub nothing can be held out
> while the engine runs as the operator's user. After the last slice
> merged, the parent copies it to the hub, runs it, and removes it
> (GEN-R19). Alternative: nothing is held out. That is simpler, but a
> candidate could pass by copying the examples.
> Depends on it: GEN-R18, GEN-R19, GEN-R20, GEN-E5, GEN-E13, GEN-E15.

> **Settled decision OD-GEN-5.** The budget for one generation.
> Settled by the owner on 4 December 2026: the default.
> Default: 200 attempts, 14 days and a money cap the owner names; three
> passes of at most 6 hours; five slices in the builder set. At 30 minutes
> of engine time an attempt, the build may use `100h 00m`. Each
> generation's three passes may use `31h 30m`, and each builder set
> `7h 30m`. GEN-E5 used 81 attempts, and `3h 05m` for three passes. The
> suite and the held-out part use the scripted engine, so no engine time.
> The blind test is four engine sessions for each freeze.
> The owner named the money cap at USD 150 on 4 December 2026.
> Alternative: no cap on attempts or days, only the money cap. Or the
> least that still compares, for generation 2: one pass for each
> generation, the builder set, nothing held out (OD-GEN-4), and one blind
> builder.
> Depends on it: GEN-R17, GEN-R22, GEN-R23, GEN-R28, GEN-E5, GEN-E12,
> GEN-E15.

> **Open decision OD-GEN-6.** A second engine as a cross-check.
> Default: not in the build of generation 2; a second model family answers
> the blind questions instead. Alternative: a second engine builds five
> slices of every build, and each visible difference is a defect.
> Depends on it: GEN-R12, GEN-R40.

> **Settled decision OD-GEN-7.** How much worse still counts as at least as
> good.
> Settled by the owner on 4 December 2026: the default.
> Default: for the task set, one delivery in ten, rounded up, from the best
> result on record. The best of several noisy results drifts upward, so a
> later candidate may be refused by chance. The builder test names new
> slices each build, so it counts from its parent, with a floor of 3 of 5.
> Alternative: no tolerance; a wider one while the task set is small; or
> the task set counted from the parent alone, which has no such drift but
> lets falls add up.
> Depends on it: GEN-R26, GEN-R28, GEN-E5, GEN-E7, GEN-E15.

> **Settled decision OD-GEN-8.** What the candidate for generation 2 leaves
> out.
> Settled by the owner on 4 December 2026: the default.
> Default: the seven things under GEN-R45. Rented machines stay, with the
> example of the delivery page (DEL-R42, DEL-E19). The nine commands outside
> the daily surface (CLI-R34) stay, named in the help (CLI-E12).
> Alternative: rented machines are left out too, and `--node` goes. Or
> everything no page shows is left out, the nine commands too.
> Depends on it: GEN-R45, GEN-E5, GEN-E15, DEL-R42, DEL-E19, CLI-R34,
> CLI-E12.

> **Open decision OD-GEN-9.** How a program version names its generation.
> Default: the first number is the generation, and generation 1 is tagged
> `1.0.0` before it builds anything. Alternative: versions count on as
> today, and only the record names the generation.
> Depends on it: GEN-R13, GEN-E5, GEN-E9, GEN-E15, DEL-E2.

> **Open decision OD-GEN-10.** What becomes of the 85 acceptance rows of the
> inside document.
> Default: a row counts only once it is an example on a page here; until
> then it refuses nobody. Alternative: the rows mandatory from step 1 stay
> in the suite, and the dashboard, extension manifests and knowledge scopes
> become core.
> Depends on it: GEN-R20, GEN-R45, GEN-E4, GEN-E5.

> **Open decision OD-GEN-11.** How the switch is carried out.
> Default: four lines by hand; for some minutes no new work is picked.
> Alternative: one command that checks the record, has a dry run and does
> the four steps; or section 9.2 of the inside document, where both
> generations run and a failed check returns to the old one by itself.
> Depends on it: GEN-R32, GEN-R35, GEN-R36, GEN-R37, GEN-E5, GEN-E8, GEN-E14.

> **Open decision OD-GEN-12.** Whether anyone answers during a pass.
> Default: nobody; only the end state and its kind are compared.
> Alternative: a scripted operator gives both generations the same
> answers, and step-ins become a second measure.
> Depends on it: GEN-R23, GEN-R24, GEN-R28, GEN-E7.

> **Open decision OD-GEN-13.** Who writes the slices of a build.
> Default: a session of the parent that reads only the new repository,
> before the build starts. The owner reads the slices and marks them ready,
> and an edit by the operator after that is a step-in.
> Alternative: the owner's own sessions write them, knowing the old code.
> That is quicker, but what they know never reaches the text, and the
> record must say who wrote them.
> Depends on it: GEN-R25, GEN-R47, GEN-E5, GEN-E15, GEN-E18.

> **Open decision OD-GEN-14.** How the status page is kept true.
> Default: the pull request of each report rewrites the status page and
> the README's status, with counts a program makes from the product.
> Alternative: both are written by hand when the owner asks, as today.
> Depends on it: GEN-R55.

## How this page is checked

Every example here is `target`. None can run until the seams of GEN-R44
exist. This is how each kind becomes a test.

- **The form of the page.** `tests/test_spec_examples.py` arrives with this
  page. It holds every `text` block to 80 columns, or 40 where the caption
  says so, and does not yet measure the heads of GEN-R7.
- **The cycle (GEN-E1).** A picture, built when GEN-R1 to GEN-R9 are.
- **Reports (GEN-E3, GEN-E11, defect 25 of GEN-E6).** dev-org writes the
  file from a recorded log and a board in a directory, with the clock set,
  and the test compares it line by line.
- **Records and twins (GEN-E5, GEN-E13, GEN-E15).** The reference project is
  too small to build a generation, so the test gives the twin and compares
  the printed text line by line.
- **The tiers (GEN-E7, GEN-E12, GEN-E13).** Small scorecards are fixtures:
  a loss, falls inside and outside the tolerance, an unknown, a void pass.
- **The hand-over (GEN-E8, GEN-E9, GEN-E14).** Two builds in a temporary
  home: switch, start too early, go back, read the log. GEN-E8 is compared
  as the command-line page compares an error: stderr and the exit code.
- **The start of a build (GEN-E16, GEN-E17, GEN-E18).** Before a build, the
  parent compares the new repository's files, labels, milestone and
  settings with GEN-E16. The slice body is read by the board page's parser
  like any issue, and must name rules and examples that exist.
- **The engine script (GEN-E19).** It is a file of the base story's
  fixture. Played with `dev-org start --once` at each time of the story,
  it must give the story's log for #11.
- **The baseline (GEN-E2, GEN-E4, GEN-E10, defect 22 of GEN-E6).** A dated
  account, written by hand. The commit counts can be counted again from
  Git; the pull-request counts and blind-test scores need the saved data,
  kept under `iterations/0/`. These never become `built`.

## Annex: the 24 blind-builder questions

The blind builders get only the specification and this instruction,
shortened here. Answer as if you had to commit to exact strings, names and
layouts. Mark an answer `SPEC` with the place when the text settles it, or
`GUESS`. Never answer "unspecified" without a guess.

A judge gives three scores. Settled: one point for each question the text
fixes. Agreement: 2 when all three builders match, 1 when two do. Match:
for each builder, 2 when the answer matches the product, 1 when one main
part does. The questions keep their old words, and 77 stands for any issue.

| No. | About | Question |
|---|---|---|
| Q01 | Command line | The operator wants to know what the organization is doing right now. Which command do they type? Write the command and the complete output you expect when one delivery is in progress, one issue waits on CI, and two issues are ready but not started. |
| Q02 | Command line | List every command of the command-line tool: name plus a one-line purpose. |
| Q03 | Command line | How does the operator start continuous work on the board, and how do they stop it gracefully? Give the exact commands. |
| Q04 | Command line | A read command cannot reach the durable event log. What exactly does it print, and what is its exit code? |
| Q05 | Command line | The operator asks for work but no issue is eligible. What exactly is printed, and what is the exit code? |
| Q06 | Event log | Write the exact lines the log view prints for one successful delivery, from the moment the issue is picked until its pull request is merged: columns, event names, order. |
| Q07 | Event log | List every event type name the log can contain. |
| Q08 | Event log | How does the operator look back at one finished delivery? Give the exact command and an example of its output. |
| Q09 | tmux | A delivery of GitHub issue 77 is running. What is its tmux session called, and what do its panes show (layout and content)? |
| Q10 | tmux | How does the operator move between running deliveries in tmux, and how do they attach and detach without disturbing the work? Keys or commands. |
| Q11 | tmux | Which states can a delivery be in on the tmux overview, and which colour or mark shows each state? |
| Q12 | Voice from the phone | From the phone, by voice, the operator asks: "What is dev-org working on?" Which component answers, through which interface, and what is read back, word for word? |
| Q13 | Voice from the phone | Can the operator steer a running delivery or approve something by voice? Describe exactly how, including any confirmation step. |
| Q14 | Board and issues | Write the complete body of a well-formed issue that the organization can pick up and deliver: every section heading and marker. |
| Q15 | Board and issues | Which labels or fields decide whether an issue is picked, and in what order are eligible issues picked? |
| Q16 | Board and issues | What are the status columns of the board, and what moves an issue from one to the next? |
| Q17 | Board and issues | What is a "slice"? How big may it be, and what happens when a delivery cannot finish within its budget? |
| Q18 | Commits and pull requests | What is the name of the working branch for the delivery of issue 77? |
| Q19 | Commits and pull requests | Write one example commit message (subject and body) exactly as a delivery should produce it. |
| Q20 | Commits and pull requests | Write the title and the complete body of the pull request the delivery opens: every section heading. |
| Q21 | Commits and pull requests | Who merges a pull request, and when? What makes a pull request a draft? |
| Q22 | Operation | Which limits apply to one delivery (time, attempts, size), and what does the operator see when one is exceeded? |
| Q23 | Operation | Which agent engine and model run a delivery by default, and how does the operator choose another for one delivery? |
| Q24 | Operation | Where on the operator's machine do the credentials and configuration for a real delivery live? Give paths and file names. |
