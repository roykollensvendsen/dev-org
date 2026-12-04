# Decisions that wait for the owner

The specification is written to the recommended defaults below. The owner
changes a default by saying so in the review of the pull request, or by
editing the line on its page. Nothing here is decided until the owner
approves a frozen version or changes a default.

Approving a frozen version takes the default of every open decision the
owner has not changed, and the record lists each as "taken by default".
Only a decision the owner marks `hold` makes the loop refuse the slices that
depend on it (GEN-R3). So a decision you leave alone blocks nothing.

This page only collects. Each decision is stated in full on its own page,
with the rules and examples that depend on it, and that page is the one to
change. There are 75 decisions on nine pages, and one choice that has no
page of its own yet. The story and the status page have no decisions of
their own.

Read the twelve below in ten minutes. The rest are choices the writers
made: say if you disagree.

## The twelve that change your day

These twelve change what you do or see most. The one with the widest
consequence for you comes first. Each says what you get under the default,
what the other answer costs, and what you will notice. The identifiers come
last, for the builder.

### 1. Who merges

- **Question.** When may dev-org merge a pull request by itself, and which kinds of change must wait for you?
- **Default.** dev-org merges its own pull request when it is complete, green, up to date, and outside the six protected classes of the [delivery page](delivery.md). Under the default your own sessions' pull requests are no longer merged for you. In dev-org's own repository the specification and its examples are protected. A change that only moves a rule or an example from `target` to `built`, with the test that proves it, merges by itself (GEN-R18). Every other change to an example waits for you.
- **If you choose the other.** You merge everything, as the old specification says: every green pull request waits for you, and the story's merge of #21 at 09:20 waits too. Or dev-org merges everything green, as the script does today: nothing waits for you, and the protected classes go. Or a third: dev-org also merges a person's pull request labelled `merge-when-green`, under the same rule and protected classes, so your sessions are merged for you again.
- **You will notice.** A protected pull request shows in `dev-org status` as an approval that needs you, answered with `dev-org approve <issue>`. The log's `merged` line names who merged and under which rule.
- **On its page.** OD-GIT-2 on the [commits page](surfaces/commits-and-pull-requests.md). Depends on it: GIT-R22, GIT-R23, GIT-R29, GIT-E6, GIT-E15, DEL-R22, GEN-R3, GEN-R9, GEN-R18, GEN-R43, and the `merged` line of the log (OD-LOG-3).

### 2. Whether routine work waits for you

- **Question.** Who marks an issue ready, and does the split of an issue that ran out of time wait for your yes?
- **Default.** Only you mark an issue ready. dev-org adds `ready` only to the slices of a split you approved with `dev-org approve 16`. A night with nothing marked ready delivers nothing. Every delivery that runs out of time waits for your yes at a terminal, since a split is not taken by voice: today about one pull request in three (BOARD-R26).
- **If you choose the other.** dev-org marks a slice ready itself, and carries out a split that meets BOARD-R29 at once, telling you as news. Nothing waits for your go. A wrong slice or a poor split then runs once, with its engine time, before you read it. You mend it by editing the issues, or hold one back with `needs:human`.
- **Your words on 2 December.** "start delivering immediately [...] without asking", and "only real decisions reach a human".
- **You will notice.** Under the default, #16's split is a `needs you` item of kind split in every view, until you type `dev-org approve 16`.
- **On its page.** OD-BOARD-3 and OD-BOARD-10 on the [board page](surfaces/board-and-issues.md), one question in two parts. Depends on it: BOARD-R13, BOARD-R28, BOARD-R30, BOARD-R31, BOARD-R38, BOARD-E6, BOARD-E8, BOARD-E9, BOARD-E16.

### 3. What a delivery's tmux window shows

- **Question.** Does a delivery's tmux window show dev-org's view of the work, or the engine itself, running and typed into?
- **Default.** dev-org's view, drawn from the log. You speak to a delivery with `dev-org say`, from any shell.
- **If you choose the other.** The engine runs in the window with its own screen, as you asked for sessions that matter. dev-org then needs a new way to talk to the engine, since today's engine talks through its standard input and output. Closing a window could then stop work.
- **You will notice.** Under the default your voice bridge's own session tools never see a delivery. The voice reaches one only through dev-org's plug-in, and talking to it by voice works only once the yes of item 4 is settled.
- **On its page.** OD-TMUX-2 on the [tmux page](surfaces/tmux.md). Depends on it: TMUX-R14 to TMUX-R20, TMUX-E6; OD-TMUX-7 loses its point under the other answer.

### 4. What you may change by voice

- **Question.** What may you change by speaking to the phone, and how is a spoken yes carried out?
- **Default.** Look and steer: answer a question, say words to a running delivery, start and stop the loop, each after a read-back and a clear yes. Nothing is approved, merged, closed or deleted by voice, and no single delivery is stopped. Steering by voice works only after your bridge marks voice calls, a change to your bridge. Until the bridge marks voice calls, every step two is refused (OD-VOICE-6).
- **If you choose the other.** Look only: the three write tools go, and the bridge needs no change. Or more: also "deliver this issue now", or approving a merge with a yes bound to the pull request's newest commit. For the yes itself, a tenth tool `devorg_confirm` that the bridge offers to the voice alone. That too is a change to your bridge, made in the same change as the plug-in.
- **You will notice.** Until the bridge is changed, a yes by voice gets: "The voice bridge cannot take a yes for dev-org yet. Nothing was sent. At a terminal: <command>."
- **Needs a change to your bridge.** Yes for steering, under either way of carrying out a yes. No for look only.
- **On its page.** OD-VOICE-2, OD-VOICE-6 and OD-VOICE-8 on the [voice page](surfaces/voice.md). Depends on it: VOICE-R16, VOICE-R17, VOICE-R21, VOICE-R22, VOICE-R27, VOICE-R28, VOICE-E5, VOICE-E8, VOICE-E13, VOICE-E14, VOICE-E15, VOICE-E20, VOICE-E23, VOICE-E24, VOICE-E25, and the refusal table.

### 5. Which engine does which work

- **Question.** May an issue name the engine that delivers it, so that Claude Code takes planning, review and hard slices, and a cheap model the routine ones?
- **Default.** No. Every issue is delivered by the engine and model of the project's settings, and the issue template has no `Executor:` line. Every slice runs on one engine, and a hard one may run out of time where a stronger engine would not.
- **If you choose the other.** A label `engine:<name>` on the issue chooses the engine and model, and `dev-org deliver <issue> --engine <name>` does it for one delivery. Generation 2 must then keep a Claude Code engine beside OpenCode: two engines to build, test and pay for, and a label someone must set right.
- **Your words on 2 December.** "routing by difficulty and risk (DeepSeek routine slices; Claude Code planning, hard tasks, reviews, self-improvement)".
- **You will notice.** Under the default every `started` line names the same engine, as in the story: `attempt 1: opencode, deepseek-v4-flash, local`.
- **On its page.** OD-BOARD-5 on the [board page](surfaces/board-and-issues.md). Depends on it: BOARD-R4, BOARD-R11, BOARD-E5, GEN-R45, and the options of `dev-org deliver`.

### 6. How often dev-org tries before it asks you

- **Question.** How many times may dev-org try one issue, and for how long each time, before it asks you?
- **Default.** Three failed attempts on an issue, each with at most 30 minutes of engine time. Then the issue needs you, of kind `stopped`.
- **If you choose the other.** No limit, as today: you are never asked, and an issue may be tried, and paid for, without end. Or the old specification's three attempts within 60 minutes of model time: you are asked sooner.
- **You will notice.** Under the default `stopped: 3 of 3 attempts failed` shows among what needs you.
- **On its page.** OD-DEL-5 on the [delivery page](delivery.md). Depends on it: DEL-R11, DEL-R12, DEL-R14, DEL-E4, DEL-E12, DEL-E16, the story's table of limits, OD-DEL-9, and the attempts in OD-GEN-5.

### 7. Labels or board columns

- **Question.** Does the loop take its orders from the labels on an issue, or from the column a card stands in on the project board?
- **Default.** Labels. The issue carries all that steers; the board is a display that dev-org keeps, and a card you drag is put back.
- **If you choose the other.** The `Ready` column is the switch, as you first asked, and dev-org reads the board at every look. A dragged card becomes an order instead of a mistake to undo. The columns (OD-BOARD-9) must then be ones a person can steer with.
- **You will notice.** Under the default you start work with the `ready` label, and a card you drag goes back at the next look.
- **On its page.** OD-BOARD-1 on the [board page](surfaces/board-and-issues.md). Depends on it: BOARD-R1, BOARD-R21, BOARD-R38, BOARD-E6.

### 8. How heavy a new generation is

- **Question.** Is the next dev-org built fresh from the specification, and what may building it cost?
- **Default.** A fresh build, in a new repository with no code that you create. A cheap trial comes first: generation 1 builds `status` and `log` in an empty repository, and that sets the budget. The budget is 200 attempts, 14 days and a money cap you name. The new dev-org still counts as at least as good when it does worse on at most one delivery in ten.
- **If you choose the other.** The same repository is changed until the examples pass. That is cheaper, but what lives only in the code never reaches the text. Or no cap on attempts or days, only the money cap. Or no tolerance at all.
- **You will notice.** You name the money cap, and you decide the switch to the new generation yourself (OD-GEN-3).
- **On its page.** OD-GEN-1, OD-GEN-5 and OD-GEN-7 on the [generations page](generations.md). Depends on it: GEN-R14, GEN-R15, GEN-R16, GEN-R17, GEN-R22, GEN-R23, GEN-R26, GEN-R28, GEN-E5, GEN-E7, GEN-E12, GEN-E15, GEN-E16, GEN-E17. Under the other answer to OD-GEN-1, OD-GEN-2 and OD-GEN-4 lose most of their point.

### 9. A container for each delivery

- **Question.** Must the engine run in a container before dev-org is trusted to deliver?
- **Default.** Not in this generation. The engine runs as your user, and `dev-org doctor` prints that risk.
- **If you choose the other.** A container for each attempt, built before anything else, as the old specification says. Everything else comes later in the build order. A part of the suite could then be held out on the hub itself (OD-GEN-4).
- **You will notice.** Under the default `dev-org doctor` shows one risk line for it.
- **On its page.** OD-DEL-2 on the [delivery page](delivery.md). Depends on it: DEL-R23, DEL-R30, DEL-R31, DEL-E2.

### 10. The names of the daily commands

- **Question.** Are the daily commands renamed now, or do today's names stay?
- **Default.** Rename now: `log` instead of `follow`, `say` instead of `steer`, `start` instead of `work --loop`. Each old name stays as an alias for one generation.
- **If you choose the other.** Keep today's names, and change only what they print and return. Every page, hint, log line and voice read-back then names the old commands.
- **You will notice.** What you type every day.
- **On its page.** OD-CLI-2 on the [command-line page](surfaces/command-line.md). Depends on it: CLI-R33, CLI-E12, and the command names on every page.

### 11. A plan before work, and review of each commit

- **Question.** Does an issue get a written plan before work starts, and is each commit reviewed when it is made?
- **Default.** Neither in this generation. The writer of a slice plans, in `## Why` and the criteria. Review is per pull request, under "What a reviewer should push on".
- **If you choose the other.** A planning session posts a `plan` comment before the first attempt: one more engine session for each slice, at most 30 minutes. Each commit is reviewed when it is made, with the findings in the pull request: one more engine turn for each commit, two for #11 of the story.
- **Your wish on 2 December.** Both: a planning phase before an issue starts, and "review per commit instead of one long self-review at the end".
- **You will notice.** Under the default an issue has no `plan` comment, and a pull request carries one review section.
- **On its page.** OD-BOARD-12 on the [board page](surfaces/board-and-issues.md) and OD-GIT-8 on the [commits page](surfaces/commits-and-pull-requests.md). Depends on it: BOARD-R4, BOARD-R23, BOARD-R29, GEN-R14, GIT-R13, GIT-R17.

### 12. The layout of your own pull requests

- **Question.** Do your own sessions' pull requests keep your template, or follow the same layout as dev-org's?
- **Default.** Two layouts. Your sessions keep the project's own template, with its check boxes and its "Testing done". Only dev-org's deliveries follow the commits page.
- **If you choose the other.** One layout for both: the same title rule, headings, last line and `Issue:` trailer. Your template's nine check boxes and its "Testing done" leave, so boxes count criteria only.
- **You will notice.** Under the default nothing changes in your own sessions' pull requests.
- **On its page.** OD-GIT-3 on the [commits page](surfaces/commits-and-pull-requests.md). Depends on it: GIT-R7, GIT-R10, GIT-R11, GIT-R13, GIT-R14.

Next in line: OD-GIT-9, under which a review of yours that requests changes
starts a new attempt. Then OD-DEL-7 with OD-LOG-3, which make supervision
part of the product and keep the loop alive. Then OD-DEL-8 and OD-DEL-1, on where the
truth about work lives and whether work goes on while the log store is down.
Then OD-CLI-4, which sets every time in every example, and OD-TMUX-1, OD-VOICE-1
and OD-BOARD-6.

## Every decision, page by page

Apart from the twelve above, these are choices the writers made. They need
no answer: approving a frozen version takes their default. Say if you
disagree, or mark one `hold`. Each table follows its page's order. The
identifier links to the page that states the decision in full, with what
depends on it.

### The black box

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-BOX-1](black-box.md) | Whether dev-org has a web dashboard in this generation | No; the live picture is `dev-org status`, the tmux session `devorg` and the board, and all three fit a phone | A read-only page in a browser that shows the overview and the log, for the phone |
| [OD-BOX-2](black-box.md) | How many projects one hub serves | One; a second project in the settings is refused, and every view shows one project | Several projects on one hub, for what the owner calls "our projects", each with its own board, branches and limits; every view then names the project of each issue |

### The command line

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-CLI-1](surfaces/command-line.md) | What `dev-org` prints with no command | The status overview | The help text; today it prints one line of advice |
| [OD-CLI-2](surfaces/command-line.md) | Whether the daily commands are renamed now | Rename now, and keep each old name as an alias for one generation | Keep today's names and change only what they print and return |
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
| [OD-LOG-6](surfaces/log.md) | How the log shows more than one project | A view shows one project, named on line 2, chosen as `dev-org status` chooses it | One view of every project, with each issue written `shop#13` |

### tmux

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-TMUX-1](surfaces/tmux.md) | One session with a window per delivery, or one session per delivery | One session `devorg`, so one status line shows everything | One session per delivery, as today |
| [OD-TMUX-2](surfaces/tmux.md) | dev-org's own view, or the engine's own screen | dev-org's view, drawn from the log; the operator speaks with `dev-org say` from any shell, and by voice only once OD-VOICE-6 is settled | An engine that runs in the window, with its own screen and typed input; needs a new way to talk to the engine |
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
| [OD-VOICE-2](surfaces/voice.md) | What voice may change, and when | Look and steer (answer, say words to a delivery, start and stop the loop), built once the six look tools work on the phone; nothing of the decide class | Look only, refused as `look_only`; or also "deliver this issue now", or approving a merge bound to the newest commit | Steering waits for the change of OD-VOICE-6; look only needs none |
| [OD-VOICE-3](surfaces/voice.md) | Where the plug-in lives | In the dev-org repository, installed for the bridge from a clean copy dev-org owns, never from the checkout the loop runs from | A repository of its own, as the bridge's other plug-ins have | No |
| [OD-VOICE-4](surfaces/voice.md) | The language of what is said and passed on | Every `say` is in English and the assistant speaks it in the operator's language; `text` is passed as spoken | `say` texts in the operator's language, kept outside the tracked files; or the assistant translates `text` into English | No |
| [OD-VOICE-5](surfaces/voice.md) | Which session leads dev-org for the words lane | One lead session that dev-org starts, of a kind the bridge can reach, with an address the bridge knows | No words lane in this generation; such matters wait for a terminal | Default: the bridge is given the lead session's address. Alternative: no |
| [OD-VOICE-6](surfaces/voice.md) | How a spoken yes is carried out | The same steer tool called again with only the code; it needs the bridge to mark which calls come from the voice, and until then every step two answers `not_voice` | A tenth tool, `devorg_confirm`, which the bridge offers to the voice alone | Yes, either way: the default needs voice calls marked; the alternative needs `devorg_confirm` offered to the voice alone, in the same change as the plug-in |
| [OD-VOICE-7](surfaces/voice.md) | How news of a new need reaches the phone | dev-org hands the bridge one news item, through a new way for a plug-in to add to the bridge's news | No push: the assistant calls `devorg_whats_new` whenever it reads the news; or the lead session sends the item as a reply | Default: yes, a new way for a plug-in to add news. Alternatives: no |
| [OD-VOICE-8](surfaces/voice.md) | Which voice changes wait for a spoken yes | All three: answering, saying words to a delivery, and starting or stopping the loop | Starting and stopping the loop happen at once and are said back; the other two keep the yes | No |

### The board and issues

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-BOARD-1](surfaces/board-and-issues.md) | Whether labels or board columns are the switch | Labels steer; the board is a display dev-org keeps, and a dragged card is put back | The `Ready` column is the switch, as the owner first asked; dev-org reads the board at every look |
| [OD-BOARD-2](surfaces/board-and-issues.md) | Lines in the body, or GitHub's own sub-issues and dependency links | Lines in the body (`Part of epic #10`, `## Depends on`) | GitHub's links are the source and the body lines go; whether dev-org's identity may set them is not verified |
| [OD-BOARD-3](surfaces/board-and-issues.md) | Who may mark an issue ready | The operator only; dev-org adds `ready` only to the slices of a split the operator approved | dev-org marks an issue ready itself once it is a slice |
| [OD-BOARD-4](surfaces/board-and-issues.md) | Whether an iteration is a milestone | Yes, a milestone `Iteration <n>` that the operator sets; an epic is an outcome with a cap on its open children | One epic collects the slices of an iteration, with no cap |
| [OD-BOARD-5](surfaces/board-and-issues.md) | Whether an executor line in an issue means anything | No; no `Size:`, `Parallel:` or `Executor:` line in the template | A label `engine:<name>` that the loop reads to choose the engine and model for that issue, and `dev-org deliver <issue> --engine <name>`; Claude Code then takes planning, review and hard slices |
| [OD-BOARD-6](surfaces/board-and-issues.md) | Whether the counts of a slice are a gate or a note | A note: an issue over a count is shown as large and may still be picked; a missing priority stays a fault | A gate, so such an issue cannot be ready; apart from that, a missing priority could sort last, as today |
| [OD-BOARD-7](surfaces/board-and-issues.md) | Whether a reply on the issue is an answer | No; answer with `dev-org answer` or by voice, or reply and take `needs:human` off by hand | A reply from the operator's own login takes the label off by itself |
| [OD-BOARD-8](surfaces/board-and-issues.md) | Whether an issue that waits rises in the order | No aging: priority, then issue number | Aging, as ADR-DEV-023 decided, with a step measured in days |
| [OD-BOARD-9](surfaces/board-and-issues.md) | Which columns the project board has | Six: `Needs you`, `Running`, `Checking`, `Ready`, `Waiting`, `Done` | The five of the old specification, or today's three, kept true by dev-org |
| [OD-BOARD-10](surfaces/board-and-issues.md) | Whether a split waits for the operator | Yes: dev-org proposes, and `dev-org approve 16` carries it out | dev-org carries out a proposal that meets BOARD-R29 at once and writes the note as news |
| [OD-BOARD-11](surfaces/board-and-issues.md) | Whether a policy label still holds an issue back | No: the label informs, and a protected change waits for the operator at the merge (DEL-R22) | As today, `area:policy` holds the issue before any engine runs |
| [OD-BOARD-12](surfaces/board-and-issues.md) | Whether an issue gets a written plan before work starts | No planning step in this generation; the writer of a slice plans in `## Why` and the criteria | A planning session posts a `plan` comment before the first attempt; the delivery does not wait for it |

### Commits and pull requests

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-GIT-1](surfaces/commits-and-pull-requests.md) | Rebase or squash when a pull request is merged | Rebase, as today: every commit lands as written and must be good alone, and dev-org's own commit of GIT-R8 stays in the history | Squash: the title and body become one commit, and the trailers of each attempt are lost |
| [OD-GIT-2](surfaces/commits-and-pull-requests.md) | When dev-org may merge by itself, and which classes are protected | Its own pull request when complete, green, up to date and outside the six protected classes of the delivery page; the owner's own sessions' pull requests are no longer merged for him | The operator merges everything; or dev-org merges everything green, as the script does today; or dev-org also merges a person's pull request labelled `merge-when-green`, under the same rule and protected classes |
| [OD-GIT-3](surfaces/commits-and-pull-requests.md) | One pull-request layout for a person's session and for dev-org | Two: a person's session keeps the project's own template, in dev-org's own repository the owner's, with its check boxes and "Testing done"; only dev-org's deliveries follow the page | One layout for both: the same title rule, headings, last line and `Issue:` trailer; the template's nine check boxes leave |
| [OD-GIT-4](surfaces/commits-and-pull-requests.md) | Who ticks acceptance criteria, and where | dev-org alone: in the pull request when it saw the named test pass, and in the issue after the merge. Ticking boxes is one of the three exceptions, listed in BOARD-R38, to the rule that dev-org changes only text it wrote | dev-org ticks only its own pull request; or a person ticks at review |
| [OD-GIT-5](surfaces/commits-and-pull-requests.md) | Machine facts in commit trailers | Four trailers written by dev-org, and no number in a subject | `Issue` only, with the rest in the log; git alone then cannot say which model wrote a line |
| [OD-GIT-6](surfaces/commits-and-pull-requests.md) | The changelog | No hand-kept file; the list is made from `feat` and `fix` subjects when a version is tagged | One line for each merged pull request, checked by CI; or today's hand-kept file |
| [OD-GIT-7](surfaces/commits-and-pull-requests.md) | Whose commit rules a delivery follows in a project other than dev-org | The project's own rules where it has them, plus always `identifier_in_subject`, `closing_keyword` and `trailers`; the whole table where it has none | The whole table for every project |
| [OD-GIT-8](surfaces/commits-and-pull-requests.md) | Review per commit, or per pull request | Per pull request, in "What a reviewer should push on" | Each commit is reviewed when it is made, and the findings stand in the pull request as a comment |
| [OD-GIT-9](surfaces/commits-and-pull-requests.md) | What dev-org does with a review on its pull request | A review by the operator's login that requests changes starts a new attempt on the same branch, with the review's text and its line comments; nobody else's review or comment reaches the engine | dev-org ignores reviews, and the operator uses `dev-org say` |

### One delivery

| Decision | Question | Default | Alternative |
|---|---|---|---|
| [OD-DEL-1](delivery.md) | Whether the log store must be up for a delivery to run | No: deliveries go on, events are kept on the hub and written later, every view says the store is unreachable | Yes, as the old specification says: the loop pauses |
| [OD-DEL-2](delivery.md) | Whether a delivery needs a container | Not in this generation; the engine runs as the operator's user and `dev-org doctor` prints the risk | A container for each attempt before anything else is built |
| [OD-DEL-3](delivery.md) | Which installed version the loop runs, and how it is updated | A version installed from a commit on the main branch, updated by hand: stop, install, start | Between deliveries the loop installs the newest version itself |
| [OD-DEL-4](delivery.md) | What dev-org does with uncommitted work left by an earlier attempt | The next attempt continues in the same working copy and is told which files were left | Set the work aside as a patch and start from the last commit; or refuse the issue until it is cleaned up, as today |
| [OD-DEL-5](delivery.md) | The limit on attempts | Three failed attempts per issue, each with at most 30 minutes of engine time, then the operator is asked | No limit, as today; or three attempts within 60 minutes of model time |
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
| [OD-GEN-1](generations.md) | Whether a generation is a fresh build or the same repository carried forward | A fresh build in a new repository with no code, created by the owner; under both, a cheap trial first sets the budget | The same repository is changed until the examples pass |
| [OD-GEN-2](generations.md) | What the builder may read | The frozen specification, the open part of the suite and the reference project; each request for the old source is a recorded defect | The builder reads the old source freely |
| [OD-GEN-3](generations.md) | Who decides the switch | The owner, every time, at the command line | dev-org switches when the scorecard says qualified, and goes back by itself when its own check fails |
| [OD-GEN-4](generations.md) | Whether part of the suite is held out | Yes, a small part on a second project, kept on a machine the hub's user cannot read | Nothing is held out |
| [OD-GEN-5](generations.md) | The budget for one generation | 200 attempts, 14 days and a money cap the owner names; three passes of at most 6 hours; five slices in the builder set | No cap on attempts or days, only the money cap; or the least that still compares for generation 2: one pass each, the builder set, nothing held out, one blind builder |
| [OD-GEN-6](generations.md) | A second engine as a cross-check | Not in the build of generation 2; a second model family answers the blind questions instead | A second engine builds five slices of every build, and each visible difference is a defect |
| [OD-GEN-7](generations.md) | How much worse still counts as at least as good | One delivery in ten, rounded up, counted from the best result on record | No tolerance; a wider one while the task set is small; or counted from the parent alone |
| [OD-GEN-8](generations.md) | What the candidate for generation 2 leaves out | The seven things under GEN-R45; rented machines stay, with the example DEL-E19, and today's nine commands outside the daily surface stay, named in the help | Rented machines are left out too; or everything no surface page shows is left out, those too |
| [OD-GEN-9](generations.md) | How a program version names its generation | The first number is the generation; generation 1 is tagged `1.0.0` before it builds anything | Versions count on as today, and only the record names the generation |
| [OD-GEN-10](generations.md) | What becomes of the 85 acceptance rows of the inside document | A row counts only once it is an example on a page here; until then it refuses nobody | The rows mandatory from step 1 stay in the suite, and the dashboard, extension manifests and knowledge scopes become core |
| [OD-GEN-11](generations.md) | How the switch is carried out | Four lines by hand; for some minutes no new work is picked | One command with a dry run that checks the record and does the four steps; or both generations run, as section 9.2 of the inside document says |
| [OD-GEN-12](generations.md) | Whether anyone answers during a pass | Nobody; only the end state and its kind are compared | A scripted operator gives both generations the same answers, and step-ins become a second measure |
| [OD-GEN-13](generations.md) | Who writes the slices of a build | A session of the parent that reads only the new repository, before the build starts; the owner reads them and marks them ready | The owner's own sessions write them, knowing the old code, and the record says who wrote them |

## A choice that has no page of its own yet

This one is still open, but no page states it as an open decision with an
identifier. It names the page that should.

| Choice | Default | Alternative | Belongs on |
|---|---|---|---|
| How the [status page](status.md) is kept true | Whoever writes the iteration report rewrites the status page in the same pull request, a program makes the counts, and the owner approves | The page stays written by hand, and is rewritten only when the owner asks | The [generations page](generations.md), which owns the iteration report |

## The six places where the old text and the product disagree

The [status page](status.md) lists six places where the old specification
and today's product disagree. Each is an open decision, and the pages are
written to the defaults.

| Topic | Default | Decided under |
|---|---|---|
| How often the loop looks | Every 60 seconds | OD-DEL-10 |
| Time budget | 30 minutes for each attempt, 3 attempts, then `needs you` | OD-DEL-5 |
| What steers selection | Labels steer; dev-org keeps the board true as a display | OD-BOARD-1 |
| Board columns | Six columns that cover every state | OD-BOARD-9 |
| Isolation of a delivery | A worktree per delivery; the missing container is a written, accepted risk | OD-DEL-2 |
| Who merges | dev-org, under its own identity, outside the protected classes | OD-GIT-2 |

The old specification says the loop looks every 2 minutes; today it looks
every 60 seconds. The alternative of OD-DEL-10 would change how fast a card
moves after a change by hand (BOARD-R20). It would also change the age at
which the board's stamp counts as old.

## Where decisions overlap

Some questions are asked on more than one page. Answer each group once.

- **The log store is down.** OD-DEL-1 decides it, and the log page is written to its default. OD-DEL-8 belongs here too: events kept on the hub until the store answers must not become a fourth place of truth.
- **Who merges, and who watches the loop.** OD-GIT-2 decides who merges. OD-LOG-3 makes that merge, and every other supervision action, an event, and names OD-GIT-2 itself. OD-BOARD-11 leans on the protected classes of OD-GIT-2: a policy label informs only because such a change waits at the merge. OD-DEL-7 is the other half of supervision.
- **What keeps the loop alive.** OD-DEL-7 and OD-TMUX-5 must agree. The tmux alternative, a loop that runs in window 1, would let closing a window stop the loop that the default service keeps alive.
- **Where sessions run, and how the voice reaches them.** OD-TMUX-2 asks whether the engine runs in tmux, where the voice bridge can see it. OD-VOICE-5 asks which session the bridge reaches for the words lane, and OD-TMUX-7 shows a transcript only because the engine is not in the window. Under the default of OD-TMUX-2, talking to a delivery by voice waits for OD-VOICE-6.
- **What voice may change.** OD-VOICE-2, OD-VOICE-6 and OD-VOICE-8 are one question in three parts: which changes, how a yes is given, and which changes need it. A look-only answer to OD-VOICE-2 settles the other two. Any other answer needs a change to the operator's voice bridge (OD-VOICE-6).
- **Who makes work ready.** OD-BOARD-3 and OD-BOARD-10 meet at a split. Under the default, dev-org adds `ready` only to the slices of a split the operator approved. If splits no longer wait (OD-BOARD-10), OD-BOARD-3 must say who readies those slices.
- **How the board steers.** OD-BOARD-1 and OD-BOARD-9 are the third and fourth of the six places above. If a column is the switch, the columns must be ones a person steers with.
- **Iterations and epics.** OD-BOARD-4 makes an iteration a milestone, and GEN-R4 on the generations page follows it. A build keeps an epic of its own, an outcome whose body holds the budget (GEN-R17).
- **Attempts.** OD-DEL-5 sets the limit; OD-DEL-9 pushes the branch "when the attempts are used up", so it needs a limit; OD-GEN-5 counts a generation's budget in the same attempts. OD-DEL-4 decides what the next attempt finds.
- **Isolation.** OD-DEL-2 and OD-GEN-4: while the engine runs as the operator's user, nothing on the hub can be held out.
- **Versions.** OD-DEL-3 (which version the loop runs), OD-GEN-9 (how a version names its generation), OD-GEN-11 (how the switch is made) and OD-GIT-6 (a changelog made when a version is tagged) all rest on one way of making and installing a version.
- **The switch.** OD-GEN-3 decides who switches, OD-GEN-11 how. One command that switches by itself fits only the alternative of OD-GEN-3.
- **What the builder starts from.** OD-GEN-1, OD-GEN-2 and OD-GEN-4 hang together: a fresh build makes the limits on reading the old source and the held-out part matter.
- **What generation 2 must have.** OD-GEN-8, OD-GEN-10 and OD-CLI-2 decide which of today's commands and acceptance rows the candidate must keep.
- **Commit history.** OD-GIT-1 and OD-GIT-5: a squash loses the trailers of each attempt that OD-GIT-5 puts in.
- **Words that reach a delivery.** OD-GIT-9 passes the operator's review to a delivery as words, the way `dev-org say` does. Its alternative leaves `dev-org say` as the only way.
- **Whose layout and rules.** OD-GIT-3 (one layout for a person and for dev-org) and OD-GIT-7 (whose rules in another project) are both about where dev-org's own rules stop.
- **Clock and width everywhere.** OD-CLI-4 sets the clock and OD-CLI-3 the narrow form for every page, the log included. The log page has no decision of its own on either.
- **One project or several.** OD-BOX-2 decides how many projects a hub serves, and OD-LOG-6 how the log shows more than one. The alternative of OD-LOG-6 matters only if a hub serves several.
