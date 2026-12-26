# Decisions that wait for the owner

The specification is written to the recommended defaults below. The owner
changes a default by saying so in the review of the pull request, or by
editing the line on its page. A decision is open until the owner settles it,
or approves a frozen version.

Approving a frozen version takes the default of every open decision the
owner has not changed, and the record lists each as "taken by default".
Only a decision the owner marks `hold` makes the loop refuse the slices that
depend on it (GEN-R3). So a decision you leave alone blocks nothing.

This page only collects. Each decision is stated in full on its own page,
with the rules and examples that depend on it, and that page is the one to
change. 55 decisions on nine pages are open, and one choice has no page of
its own yet. The owner settled 18 more on 4 December 2026, in the twelve
that change the operator's day most. They are listed at the end. The story
and the status page have no decisions of their own.

## Read these first

The twelve that change your day most are settled. Of the decisions still
open, these come next, the one with the widest consequence first.

- OD-GIT-9: a review of yours that requests changes starts a new attempt.
- OD-DEL-7 with OD-LOG-3: supervision becomes part of the product, and
  keeps the loop alive.
- OD-DEL-8 and OD-DEL-1: where the truth about work lives, and whether work
  goes on while the log store is down.
- OD-CLI-4: which clock every time in every example uses.
- OD-TMUX-1, OD-VOICE-1 and OD-BOARD-6.

## Every open decision, page by page

These are the decisions still open, the choices the writers made. They
need no answer: approving a frozen version takes their default. Say if you
disagree, or mark one `hold`. Each table follows its page's order. The
identifier links to the page that states the decision in full, with what
depends on it.

### The black box

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-BOX-1](black-box.md) | Whether dev-org has a web dashboard in this generation | No; the live picture is `dev-org status`, the tmux session `devorg` and the board, and all three fit a phone | A read-only page in a browser that shows the overview and the log, for the phone |

### The command line

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-CLI-1](surfaces/command-line.md) | What `dev-org` prints with no command | The status overview | The help text; today it prints one line of advice |
| [OD-CLI-3](surfaces/command-line.md) | The width of the narrow form | 40 columns, chosen automatically below 80 | The width of the operator's own phone terminal, once it is measured |
| [OD-CLI-4](surfaces/command-line.md) | Which clock people see | Local time, with the zone named once in each view | UTC everywhere, as `follow` prints today |
| [OD-CLI-5](surfaces/command-line.md) | Where the operator's identity comes from on the hub | Whoever runs the program as the operator's user is the operator | A login on the hub too, given once by `dev-org login` |
| [OD-CLI-6](surfaces/command-line.md) | When `dev-org deliver` returns | When the attempt has started; `--wait` stays until it ends | Stay until the attempt ends, as today, with progress on stderr |
| [OD-CLI-7](surfaces/command-line.md) | Where the lead time of `dev-org flow` starts | At `picked`, which the log holds, so `flow` reads the log alone | When the issue was marked `ready`, as the owner asked; that time comes from GitHub |

### The log

What dev-org does while the log store cannot be written is OD-DEL-1, on the
delivery page. Where the list of events lives (LOG-R3) and the exit code
after Ctrl-C (LOG-R19) are first guesses the log page owns, not decisions.

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-LOG-3](surfaces/log.md) | Whether supervision actions are events | Yes: `merged` with who and under which rule, `loop stopped` and `loop started`, `LOOP PAUSED`, `cleaned up` | Supervision stays a script outside the product, with its own text file, as today |
| [OD-LOG-4](surfaces/log.md) | Whether messages between roles are events | No; only what waits on the operator is an event, `NEEDS YOU`; messages stay with `send`, `inbox` and `thread` | Events for a message sent and a message read, as today |
| [OD-LOG-5](surfaces/log.md) | What an `edited` line rests on | The engine's report of each edit, marked `(claimed)` | dev-org's own look at the working tree, as today: checked, counting files |

### tmux

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-TMUX-1](surfaces/tmux.md) | One session with a window per delivery, or one session per delivery | One session `devorg`, so one status line shows everything | One session per delivery, as today |
| [OD-TMUX-3](surfaces/tmux.md) | How long an ended window stays | A merged delivery's window closes at its clean-up (DEL-E1) | It stays 10 minutes, so a glance at the phone shows `✓` |
| [OD-TMUX-4](surfaces/tmux.md) | Using the operator's own option `@waiting` | Set it to `box` where something needs the operator | Set only `@devorg_need` |
| [OD-TMUX-5](surfaces/tmux.md) | Whether the loop runs inside its tmux window | No; window 1 is a view of the log, so closing it stops nothing | The loop runs in window 1, and closing it stops the loop |
| [OD-TMUX-6](surfaces/tmux.md) | Who draws the status line of `devorg` | dev-org, in its own session only, replacing the operator's own status line there | dev-org sets options, and the operator's own format draws them |
| [OD-TMUX-7](surfaces/tmux.md) | Whether a delivery window shows the transcript beside its view | From 120 columns a second pane with the transcript; below 120 columns none | Never a second pane; the transcript is `dev-org transcript 13` |

### Voice

The last column says whether the answer needs a change to the operator's
voice bridge, which is a program of its own.

| Decision | Question | Default | Alternative | Needs a change to your bridge |
|---|---|---|---|---|
| [OD-VOICE-1](surfaces/voice.md) | How the assistant reaches dev-org | A dev-org plug-in in the operator's voice bridge: one more process, no public address | The assistant connects to dev-org directly, with its own address, sign-in and tool server | Default: the bridge loads one more plug-in. Alternative: no |
| [OD-VOICE-3](surfaces/voice.md) | Where the plug-in lives | In the dev-org repository, installed for the bridge from a clean copy dev-org owns, never from the checkout the loop runs from | A repository of its own, as the bridge's other plug-ins have | No |
| [OD-VOICE-4](surfaces/voice.md) | The language of what is said and passed on | Every `say` is in English and the assistant speaks it in the operator's language; `text` is passed as spoken | `say` texts in the operator's language, kept outside the tracked files; or the assistant translates `text` into English | No |

### The board and issues

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-BOARD-2](surfaces/board-and-issues.md) | Lines in the body, or GitHub's own sub-issues and dependency links | Lines in the body (`Part of epic #10`, `## Depends on`) | GitHub's links are the source and the body lines go; whether dev-org's identity may set them is not verified |
| [OD-BOARD-4](surfaces/board-and-issues.md) | Whether an iteration is a milestone | Yes, a milestone `Iteration <n>` that the operator sets; an epic is an outcome with a cap on its open children | One epic collects the slices of an iteration, with no cap |
| [OD-BOARD-6](surfaces/board-and-issues.md) | Whether the counts of a slice are a gate or a note | A note: an issue over a count is shown as large and may still be picked; a missing priority stays a fault | A gate, so such an issue cannot be ready; apart from that, a missing priority could sort last, as today |
| [OD-BOARD-7](surfaces/board-and-issues.md) | Whether a reply on the issue is an answer | No; answer with `dev-org answer` or by voice, or reply and take `needs:human` off by hand | A reply from the operator's own login takes the label off by itself |
| [OD-BOARD-8](surfaces/board-and-issues.md) | Whether an issue that waits rises in the order | No aging: priority, then issue number | Aging, as ADR-DEV-023 decided, with a step measured in days |
| [OD-BOARD-9](surfaces/board-and-issues.md) | Which columns the project board has | Six: `Needs you`, `Running`, `Checking`, `Ready`, `Waiting`, `Done` | The five of the old specification, or today's three, kept true by dev-org |
| [OD-BOARD-11](surfaces/board-and-issues.md) | Whether a policy label still holds an issue back | No: the label informs, and a protected change waits for the operator at the merge (DEL-R22) | As today, `area:policy` holds the issue before any engine runs |
| [OD-BOARD-13](surfaces/board-and-issues.md) | Whether an issue takes the priority of the work that waits for it | No: its own priority, then its number | Inheritance, as an earlier delivery built |

### Commits and pull requests

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-GIT-1](surfaces/commits-and-pull-requests.md) | Rebase or squash when a pull request is merged | Rebase, as today: every commit lands as written and must be good alone, and dev-org's own commit of GIT-R8 stays in the history | Squash: the title and body become one commit, and the trailers of each attempt are lost |
| [OD-GIT-4](surfaces/commits-and-pull-requests.md) | Who ticks acceptance criteria, and where | dev-org alone: in the pull request when it saw the named test pass, and in the issue after the merge. Ticking boxes is one of the three exceptions, listed in BOARD-R38, to the rule that dev-org changes only text it wrote | dev-org ticks only its own pull request; or a person ticks at review |
| [OD-GIT-5](surfaces/commits-and-pull-requests.md) | Machine facts in commit trailers | Five trailers, the last naming the session, on every commit, and no number in a subject | `Issue` only, with the rest in the log; git alone then cannot say which model wrote a line |
| [OD-GIT-6](surfaces/commits-and-pull-requests.md) | The changelog | No hand-kept file; the list is made from `feat` and `fix` subjects when a version is tagged | One line for each merged pull request, checked by CI; or today's hand-kept file |
| [OD-GIT-7](surfaces/commits-and-pull-requests.md) | Whose commit rules a delivery follows in a project other than dev-org | The project's own rules where it has them, plus always `identifier_in_subject`, `closing_keyword` and `trailers`; the whole table where it has none | The whole table for every project |
| [OD-GIT-9](surfaces/commits-and-pull-requests.md) | What dev-org does with a review on its pull request | A review by the operator's login that requests changes starts a new attempt on the same branch, with the review's text and its line comments; nobody else's review or comment reaches the engine | dev-org ignores reviews, and the operator uses `dev-org say` |

### One delivery

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-DEL-1](delivery.md) | Whether the log store must be up for a delivery to run | No: deliveries go on, events are kept on the hub and written later, every view says the store is unreachable | Yes, as the old specification says: the loop pauses |
| [OD-DEL-3](delivery.md) | Which installed version the loop runs, and how it is updated | A version installed from a commit on the main branch, updated by hand: stop, install, start | Between deliveries the loop installs the newest version itself |
| [OD-DEL-4](delivery.md) | What dev-org does with uncommitted work left by an earlier attempt | The next attempt continues in the same working copy and is told which files were left | Set the work aside as a patch and start from the last commit; or refuse the issue until it is cleaned up, as today |
| [OD-DEL-6](delivery.md) | Whether a later attempt is tested again for overlapping files | No; a delivery in flight keeps its place, and its next attempt needs only a free place | It waits until no running delivery expects its files, and the variant `checks-red` changes |
| [OD-DEL-7](delivery.md) | What keeps the loop alive | `dev-org start` sets up a service of the operator's user, recorded as dev-org's own, that restarts the loop after a crash and after a restart of the hub | A second dev-org process watches the loop, but not after a restart of the hub |
| [OD-DEL-8](delivery.md) | Where the truth about work lives | GitHub, git and the log, and no fourth place | A state store is the authority for holders, approvals and what was sent |
| [OD-DEL-9](delivery.md) | What happens to work that dev-org cannot propose | Failed local checks propose nothing, the branch is pushed when the attempts are used up, and a conflict goes to the next attempt | As today, a draft after each failed check, and a conflict ends the delivery |
| [OD-DEL-10](delivery.md) | How often the loop looks at the board | Every 60 seconds, as today: the `look_every` line in the table of limits | Every 2 minutes, as the old specification says |
| [OD-DEL-11](delivery.md) | Whether a migration, a change to the shape of stored data, is a protected class of its own | No; the six classes stand, and a migration merges by itself when green unless its paths fall in one of them | A seventh class with the key `migrations`, as the owner also asked |
| [OD-DEL-12](delivery.md) | Whether a project can switch its level of autonomy | Not in this generation; every project has one level, and a protected class waits for the operator | Three levels a project sets, automatic, plan approval and manual, which a label on an issue can override |
| [OD-DEL-13](delivery.md) | When the loop looks in the story. The early looks fall at 09:00:05, 09:01:05, 09:12:05 and 09:13:05, the later ones at 09:21:00 and 09:22:00, and no 60-second rhythm gives both | The times stay. The fixture asks for each look, so no example depends on the 60-second rhythm, which is tested on its own | The pick of #13 moves to 09:21:05; attempt 1 starts at 09:21:07 and has run 9m 53s at 09:31 |

### Generations

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-GEN-2](generations.md) | What the builder may read | The frozen specification, the open part of the suite and the reference project; each request for the old source is a recorded defect | The builder reads the old source freely |
| [OD-GEN-4](generations.md) | Whether part of the suite is held out | Yes, a small part on a second project, kept on a machine the hub's user cannot read | Nothing is held out |
| [OD-GEN-6](generations.md) | A second engine as a cross-check | Not in the build of generation 2; a second model family answers the blind questions instead | A second engine builds five slices of every build, and each visible difference is a defect |
| [OD-GEN-9](generations.md) | How a program version names its generation | The first number is the generation; generation 1 is tagged `1.0.0` before it builds anything | Versions count on as today, and only the record names the generation |
| [OD-GEN-10](generations.md) | What becomes of the 85 acceptance rows of the inside document | A row counts only once it is an example on a page here; until then it refuses nobody | The rows mandatory from step 1 stay in the suite, and the dashboard, extension manifests and knowledge scopes become core |
| [OD-GEN-11](generations.md) | How the switch is carried out | Four lines by hand; for some minutes no new work is picked | One command with a dry run that checks the record and does the four steps; or both generations run, as section 9.2 of the inside document says |
| [OD-GEN-12](generations.md) | Whether anyone answers during a pass | Nobody; only the end state and its kind are compared | A scripted operator gives both generations the same answers, and step-ins become a second measure |
| [OD-GEN-13](generations.md) | Who writes the slices of a build | A session of the parent that reads only the new repository, before the build starts; the owner reads them and marks them ready | The owner's own sessions write them, knowing the old code, and the record says who wrote them |
| [OD-GEN-14](generations.md) | How the status page is kept true | Each report's pull request rewrites it and the README's status, with counts a program makes | Written by hand when the owner asks, as today |

## A choice that has no page of its own yet

This one is still open, but no page states it as an open decision with an
identifier. It names the page that should.

| Choice | Default | Alternative | Belongs on |
|---|---|---|---|
| How the [status page](status.md) is kept true | Whoever writes the iteration report rewrites the status page in the same pull request, a program makes the counts, and the owner approves | The page stays written by hand, and is rewritten only when the owner asks | The [generations page](generations.md), which owns the iteration report |

## The six places where the old text and the product disagree

The [status page](status.md) lists six places where the old specification
and today's product disagree. Each is a decision. The owner settled four of
them on 4 December 2026. The other two are open, and the pages are written
to their defaults.

| Topic | Answer | Decision |
|---|---|---|
| How often the loop looks | Default: every 60 seconds | OD-DEL-10, open |
| Time budget | Settled: 30 minutes for each attempt, 3 attempts, then one with the strongest engine, then set aside | OD-DEL-5 and OD-BOARD-14, settled |
| What steers selection | Settled: labels steer; dev-org keeps the board true as a display | OD-BOARD-1, settled |
| Board columns | Default: six columns that cover every state | OD-BOARD-9, open |
| Isolation of a delivery | Settled: a worktree per delivery; the missing container is a written, accepted risk | OD-DEL-2, settled |
| Who merges | Settled: dev-org, under its own identity, outside the protected classes | OD-GIT-2, settled |

The old specification says the loop looks every 2 minutes; today it looks
every 60 seconds. The alternative of OD-DEL-10 would change how fast a card
moves after a change by hand (BOARD-R20). It would also change the age at
which the board's stamp counts as old.

## Where decisions overlap

Some questions are asked on more than one page. Answer each group once.
Where a group holds a decision the owner settled, that decision is named as
settled, and the open ones are written to agree with it.

- **The log store is down.** OD-DEL-1 decides it, and the log page is written to its default. OD-DEL-8 belongs here too: events kept on the hub until the store answers must not become a fourth place of truth.
- **Who merges, and who watches the loop.** OD-GIT-2, settled, decides who merges. OD-LOG-3 makes that merge, and every other supervision action, an event, and names OD-GIT-2 itself. OD-BOARD-11 leans on the protected classes of OD-GIT-2: a policy label informs only because such a change waits at the merge. OD-DEL-7 is the other half of supervision.
- **What keeps the loop alive.** OD-DEL-7 and OD-TMUX-5 must agree. The tmux alternative, a loop that runs in window 1, would let closing a window stop the loop that the default service keeps alive.
- **Where sessions run, and how the voice reaches them.** OD-TMUX-2, settled, keeps the engine out of the tmux window, where the voice bridge could see it. OD-VOICE-5 asks which session the bridge reaches for the words lane, and OD-TMUX-7 shows a transcript only because the engine is not in the window. Talking to a delivery by voice waits for the change to the bridge that OD-VOICE-6, settled, asks for.
- **How the board steers.** OD-BOARD-1 and OD-BOARD-9 are the third and fourth of the six places above. OD-BOARD-1, settled, makes labels the switch, so the columns of OD-BOARD-9 are a display that dev-org keeps.
- **Iterations and epics.** OD-BOARD-4 makes an iteration a milestone, and GEN-R4 on the generations page follows it. A build keeps an epic of its own, an outcome whose body holds the budget (GEN-R17).
- **Attempts.** OD-DEL-5, settled, sets the limit, and OD-BOARD-14, settled, says what follows it. OD-DEL-9 pushes the branch "when the attempts are used up", and OD-GEN-5, settled, counts a generation's budget in the same attempts. OD-DEL-4 decides what the next attempt finds.
- **Isolation.** OD-DEL-2, settled, runs the engine as the operator's user, so under OD-GEN-4 nothing on the hub can be held out.
- **Versions.** OD-DEL-3 (which version the loop runs), OD-GEN-9 (how a version names its generation), OD-GEN-11 (how the switch is made) and OD-GIT-6 (a changelog made when a version is tagged) all rest on one way of making and installing a version.
- **The switch.** OD-GEN-3 decides who switches, OD-GEN-11 how. One command that switches by itself fits only the alternative of OD-GEN-3.
- **What the builder starts from.** OD-GEN-1, settled, makes the next generation a fresh build. That makes the limits on reading the old source (OD-GEN-2) and the held-out part (OD-GEN-4) matter.
- **What generation 2 must have.** OD-GEN-8 and OD-GEN-10 decide which of today's commands and acceptance rows the candidate must keep. OD-CLI-2, settled, renames the daily ones.
- **Commit history.** OD-GIT-1 and OD-GIT-5: a squash loses the trailers of each attempt that OD-GIT-5 puts in.
- **Words that reach a delivery.** OD-GIT-9 passes the operator's review to a delivery as words, the way `dev-org say` does. Its alternative leaves `dev-org say` as the only way.
- **Whose layout and rules.** OD-GIT-3, settled again on 11 December, gives one layout to a person's session and to dev-org. OD-GIT-7, whose rules apply in another project, asks the same question: where dev-org's own rules stop.
- **Clock and width everywhere.** OD-CLI-4 sets the clock and OD-CLI-3 the narrow form for every page, the log included. The log page has no decision of its own on either.

## Settled by the owner

On 4 December 2026 the owner approved the default of each of the thirteen
below. Each decision is stated on its page as a settled decision, and the
pages are written to it.

1. **Who merges** ([OD-GIT-2](surfaces/commits-and-pull-requests.md)). dev-org merges its own pull request when it is complete, green, up to date, and outside the six protected classes of the [delivery page](delivery.md). In dev-org's own repository the specification and its examples are protected: a change that only moves a rule or an example from `target` to `built`, with the test that proves it, merges by itself (GEN-R18). The owner's own sessions' pull requests are no longer merged for the owner.
2. **Whether routine work waits for you** ([OD-BOARD-3 and OD-BOARD-10](surfaces/board-and-issues.md)). Only the operator marks an issue ready. dev-org adds `ready` only to the slices of a split the operator approved with `dev-org approve`, and a split waits for that yes.
3. **What a delivery's tmux window shows** ([OD-TMUX-2](surfaces/tmux.md)). dev-org's view, drawn from the log. The operator speaks to a delivery with `dev-org say`, from any shell.
4. **What you may change by voice** ([OD-VOICE-2, OD-VOICE-6 and OD-VOICE-8](surfaces/voice.md)). Look and steer: answer a question, say words to a running delivery, start and stop the loop, each after a read-back and a clear yes. The yes calls the same tool again with its code. Nothing that decides is done by voice. Steering waits until the voice bridge marks which calls come from the voice, a change to the bridge.
5. **Which engine does which work** ([OD-BOARD-5](surfaces/board-and-issues.md)). Reopened on 11 December, when OpenCode and Claude Code both became engines. Settled again on 12 December: the loop chooses the engine for each task. OpenCode with an inexpensive model implements most issues, and dev-org calls Claude Code to find and fix what keeps it stuck. The operator can name the engine for one delivery with `--engine`.
6. **How often dev-org tries before it asks you** ([OD-DEL-5](delivery.md)). Three failed attempts on an issue, each with at most 30 minutes of engine time. What follows them changed on 25 December: see number 19.
7. **Labels or board columns** ([OD-BOARD-1](surfaces/board-and-issues.md)). Labels steer. The board is a display that dev-org keeps, and a card dragged by hand is put back.
8. **How heavy a new generation is** ([OD-GEN-1, OD-GEN-5 and OD-GEN-7](generations.md)). A fresh build in a new repository with no code, which the owner creates, after a cheap trial that builds `status` and `log`. The budget is 200 attempts, 14 days and a money cap the owner names. A candidate still counts as at least as good when it does worse on at most one delivery in ten.
9. **A container for each delivery** ([OD-DEL-2](delivery.md)). Not in this generation. The engine runs as the operator's user, and `dev-org doctor` prints that risk.
10. **The names of the daily commands** ([OD-CLI-2](surfaces/command-line.md)). Renamed now: `log` for `follow`, `say` for `steer`, `start` for `work --loop`. Each old name stays as an alias for one generation.
11. **A plan before work, and review of each commit** ([OD-BOARD-12](surfaces/board-and-issues.md) and [OD-GIT-8](surfaces/commits-and-pull-requests.md)). Neither in this generation. The writer of a slice plans, in `## Why` and the criteria, and review is per pull request.
12. **The layout of your own pull requests** ([OD-GIT-3](surfaces/commits-and-pull-requests.md)). One layout since 11 December. The owner's sessions follow the commits page as dev-org does, with the same trailers on every commit.

13. **What generation 2 leaves out** ([OD-GEN-8](generations.md)). The seven things under GEN-R45 stay out; rented machines stay, and the nine commands outside the daily surface stay, named in the help (CLI-R34, CLI-E12). Settled with the original twelve on 4 December 2026.

On 11 December 2026 the owner settled three more, and reopened OD-BOARD-5:

14. **Who switches to a new generation** ([OD-GEN-3](generations.md)). The owner, every time. A new generation never switches itself.
15. **Which session leads the words lane** ([OD-VOICE-5](surfaces/voice.md)). One OpenCode lead session, reached over its own HTTP surface, as the code builds it.
16. **How news of a need reaches the phone** ([OD-VOICE-7](surfaces/voice.md)). dev-org hands the bridge one news item, as the code builds it on dev-org's side.

On 13 December 2026 the owner settled two more, in
[ADR-DEV-030](../decisions/ADR-DEV-030-project-hubs-under-a-parent-org.md):

17. **How many projects one hub serves** ([OD-BOX-2](black-box.md)). One, as the default says. More projects are more hubs, under a small parent, and each hub can run on a place the owner chooses.
18. **How the log shows more than one project** ([OD-LOG-6](surfaces/log.md)). Both: a hub's views show its one project, and the parent's views write each issue as `shop#13`.

On 25 December 2026 the owner settled one more:

19. **When dev-org may ask you** ([OD-BOARD-14](surfaces/board-and-issues.md)). Only for a question about the goal, an approval, money, access or deletion. Work that gave up is labelled `stopped` and tried once more with the strongest engine. If that fails too, it is set aside for a daily report while the other work goes on. In two weeks 127 of 179 waits for the owner were machinery that gave up. The sign that the rule is wrong: the count of work set aside grows three days in a row.

Three of these ask something more of the owner later: the money cap of a
generation's budget (OD-GEN-5), the new repository for a fresh build
(OD-GEN-1), and the change to the voice bridge that lets a spoken yes
through (OD-VOICE-6).
