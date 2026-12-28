# Starting a project: from an idea to work dev-org can do alone

The owner has an idea. This note proposes the way from there to a project that
dev-org delivers by itself: a conversation, a specification, a plan, and a
first piece that runs. The findings it rests on are in
[the research note](project-start-research.md). The skill it proposes is
installed (issue #4311, part of epic #4310); the commands it names are not
built. The rest of the work is ordered on the board, not here.

## The proposal in short

- **A skill leads the conversation.** It asks one question at a time, saves
  each answer, and shows a one-page draft early.
- **The specification is complete, and the epics cover all of it.** An *epic*
  is a large piece of work with an outcome somebody can check. A program
  proves that every requirement belongs to an epic.
- **Small issues are written only for the next epic.** The refill, which
  dev-org already has, writes the rest shortly before a lane needs them.
- **A trial delivery comes before the loop starts.** The first small issue is
  built from the text alone. What it had to guess goes back into the
  specification.
- **Commands do what must be right every time:** checking, filing, setting up.

## The complete list, without its cost

The owner asks for a complete list of issues at the start. That wish holds
three needs: nothing is forgotten, the size can be seen, and there is an
order. Small issues are the dear way to meet them. They rest on guesses that
the first delivery proves wrong, and somebody must then mend them all.

So the owner gets one page that is complete and stays true:

| The owner wants to know | The overview shows |
|---|---|
| Is anything forgotten? | Every requirement, and the epic that covers it. A requirement without an epic stops the plan |
| How large is it? | The number of epics, and a guess of small, middle or large for each |
| What comes first? | The epics in order, and what each waits for |
| How far is it? | Requirements with a passing test, of all requirements |
| What is about to happen? | The small issues of the next epic |

A program makes the page from the specification and the epics. It is shown, or
printed, and never kept as a list in Git. The specification forbids a second
task list there, and a test guards it.

If the owner still wants the small issues for everything, they can be drafted
as a forecast and thrown away. They should not be filed.

## The phases

Each phase leaves something useful, also if the project stops there.

| Phase | What it makes | Who says yes | Done when |
|---|---|---|---|
| 1. Understand | Notes with every answer and where it came from | nobody | The topic list has no blank |
| 2. Early draft | One page: outcome, who it is for, three examples, what is left out, guesses marked | the owner | They have corrected it at least once |
| 3. Specification | Requirements with numbers, an example for each, limits, decisions | the owner, after a read-back | The check passes, and a fresh reader's questions are answered or have a default |
| 4. Overview | The epics, their order, and what each covers | the owner | Every requirement is covered |
| 5. Repository | Licence, tests, CI, and one function that runs | the owner, for access and money | A change that breaks the function turns CI red |
| 6. Trial delivery | The first small issue, delivered | the owner looks at what runs | What had to be guessed is in the specification |
| 7. Start | The settings, a budget, the epics filed | the owner | The first issues are marked ready |

Phases 1 and 2 should fit in one short sitting. How long that is has not been
measured. Phase 3 should be read back on another day.

### How large a start?

The start must follow the size. A tool for one evening needs phases 1, 2 and 5
and half a page of text. The skill says early which size it thinks it is, and
the owner can say no. If the idea is so unclear that nobody can give an
example, the answer is a throwaway trial and not a longer specification.

### What the specification holds

One file at first, `spec/README.md` in the new repository. It is split when it
gets too long to read in one sitting.

1. **Outcome.** What is better for whom, in the owner's words.
2. **Users**, and one definition of each central thing. "What is one loan?"
3. **Requirements**, `R1`, `R2` and on, each with an example (`E1`) that can
   become a test.
4. **Limits**, `L1` and on: speed, safety, privacy, cost, with a number each.
5. **Not in it**, and why.
6. **Decisions**, `D1` and on. Each is *settled* by the owner, a *default* the
   skill chose, or *open* with a default. A choice that is dear to change also
   gets a decision record.

A number is never used again, also when its requirement is dropped. No file
names or code belong here, since they go stale first.

The notes stay out of the repository, in the project's hub. People say things
in a conversation that a public repository should not hold.

### When is it good enough?

Three nets, and then the owner. Each net catches something else.

1. **A program checks structure, and may stop the start.** Every number is
   used once. Every requirement has an example and an epic. Every link leads
   somewhere. Every open decision has a default. The epics hold no circle.
   Vague words like "fast" only give a hint.
2. **A fresh agent reads only the text** and lists what a builder would still
   have to ask. The answers are sorted in three: already there, a small matter
   with a default, or the owner's to decide.
3. **The trial delivery** builds the first piece from the text alone.
4. **The owner** says that it is right and that it is wanted. Models almost
   always miss those two.

There is no score. "Good enough" means that no known question could change the
first two epics, and every other one has a default.

## A skill, or a command?

The rule: judgement and conversation belong to the skill. What must come out
the same every time belongs to a command, which a test can guard.

| Step | Who | Reason |
|---|---|---|
| Choosing and wording questions, spotting that two answers clash | skill | It takes judgement |
| Writing the draft, the specification and the epics | skill | It takes judgement, and the owner reads it |
| Checking numbers, examples, coverage and circles | a new command, `dev-org spec-check` | A model skips lines. A program does not |
| Filing the epics | a new command, `dev-org epics-file` | It shows first, files on a yes, and can run again without making doubles |
| Setting up the repository, labels, form and checks | `dev-org init` | Already promised in section 4 of the specification |
| Showing what a changed requirement touches | `dev-org spec-check --touches R7` | It is a look-up |
| Making the hub | `dev-org init --hub` | It exists |
| Splitting the next epic | refill | It exists, but must be shown the specification |

The two new names are proposals. No command is needed to try the skill by
hand.

## How it fits with what dev-org has

- **`dev-org init`.** The first half exists as `init --hub`. The second half,
  plain `init`, is a promise in the specification that no command keeps yet.
  Phase 5 is what it should do for an empty project. Until then the skill does
  the steps with the owner.
- **The task graph.** ADR-DEV-046 makes tasks and epics nodes in dev-org's own
  graph. Filing should go through the board contract, so the same step works
  against GitHub now and the graph later. Until step 4 of
  [that plan](own-backlog.md), the issues on GitHub decide.
- **Epics.** They follow BOARD-R32: an outcome, and "done when". The bullets
  under "done when" name the requirement numbers, so coverage can be counted.
- **An order between epics has no home today.** The board page gives an epic
  no priority and no list of what it waits for. The graph will have arrows.
  Until then the owner opens the first epic or two, and the rest wait. This
  needs a small addition to the board page.
- **The first small issues.** The skill writes those of the first epic, at
  most eight (BOARD-R34), in the present form. `dev-org issue-check` reads
  them before they are filed. The first is the thinnest whole (BOARD-R27).
- **Refill** takes over after that. It must get the requirements, limits and
  decisions an epic names, and the *new* project's module map. Today it gets
  dev-org's own map and never the specification. Without this change each epic
  must carry its requirements in full.
- **Splitting and grooming** need no change.
- **Generations.** Building dev-org anew from its own specification is the
  same path from phase 5. The two should share one recipe (GEN-R14, GEN-R16
  and GEN-R47).
- **Voice.** Phase 1 works well by voice, with names and numbers read back. An
  approval does not, since VOICE-R21 keeps decisions out of voice. The owner
  approves in text.

## Stopping, carrying on, and changing one's mind

**Stopping.** Each answer is saved before the next question. The notes say
which phase it is, which topics are done, and which question was last. A new
session reads the notes and the specification, says in two sentences where
things stand, and asks the next question. No chat has to be kept.

**Where an answer came from** is saved with it: *said* by the owner,
*accepted* when they agreed to a suggestion, *assumed* when nobody asked them.
What was accepted or assumed is the first place to look when something feels
wrong later.

**A change of mind before the loop starts** changes the text, and the check
runs again. Nothing else exists yet, which is one more reason to wait with the
small issues.

**A change of mind after it has started** goes in five steps:

1. The owner says what is different. The skill repeats it as a before and an
   after.
2. The specification changes in a pull request, and the owner merges it.
3. A look-up by number shows the epics and issues it touches.
4. Issues not begun are rewritten or closed. An issue being worked on may
   finish, if its result is still wanted. Otherwise the owner stops it.
5. Delivered work that is now wrong gets a new issue, which names the old one.

The look-up is `dev-org spec-check --touches <requirement>...`. It reads
dev-org's own backlog backup and changes nothing. Before that backup exists it
can look up nothing and says so:

```console
$ dev-org spec-check --touches R3
error: no backlog backup yet, so nothing can be looked up
```

A requirement that is dropped keeps its number and one line on why. Otherwise
a later agent may bring it back in good faith.

## A worked example: the tool shed

This project is made up. A garden club lends tools from a shed. It is also the
trial of the skill, which is described after the example.

**The idea.** "I want something to keep track of the tools we lend out from
the shed at the allotment, because things keep going missing."

**Some of the interview:**

| Question | Answer | What it gave |
|---|---|---|
| Tell me about the last time a tool went missing | A tiller worth 600 euros. Nobody knew who had it last | The outcome: see who has what |
| Who are the borrowers? | Many over seventy, and about ten without a smartphone | A screen in the shed, not an app |
| Is there power and coverage in there? | A socket, no wifi, and no signal indoors | It must work without internet |
| What would make it a waste? | "If I end up being the one typing it all in" | Borrowers tap for themselves |

**The early draft** guessed that a tool is late after a week. The owner
answered at once: "that's far too long, it's three days normally, and the
tiller is one day". Nobody had asked about that.

**From the specification**, as it stood after the last answers:

> **R3.** Anyone can take a tool that still stands as taken by another
> person. The first loan ends at that moment and the new one begins.
>
> **E2 (R3).** Given the spade stands as taken by plot 7, when plot 12 takes
> it, then the overview shows plot 12 and no longer plot 7.
>
> **L1.** Everything works without internet for 7 days.
>
> **D5 (open).** May names hang on an open screen under privacy law? Default:
> plot number only.

**The overview**, as the owner would see it:

| Epic | Covers | Waits for | Size |
|---|---|---|---|
| A. A borrower takes and returns a tool, from a fixed list | R1, R2, R3, L1, L3, L4, L5 | nothing | middle |
| B. The keeper looks after tools and plots | R6, R8 | A | middle |
| C. The keeper sees what is late | R4, R5 | A, B | small |
| D. A borrower sees that a tool is broken | R7 | B | small |
| E. It hangs in the shed, within the price | L2 | A, B, C, D | small |

All of the project is there. Only epic A gets small issues now. The first one
is "mark one tool as taken, and still see it after a restart".

**What a change of mind touched.** The owner first wanted an automatic message
to those who were late. On hearing it read back they said: "take that away
altogether, it'll feel like the police". One later epic was dropped. Had every
issue been written on the first day, its issues would have been waste.

## The trial, and what went badly

The skill was tried on the tool shed on 25 December 2026. One model led the
interview. A second session of the same model played an owner. Before the
trial it made up the project and hid its facts on a sheet. The interviewer
opened that sheet only at the end. A third session read the text as a stranger, and a fourth
built the first small issue.

**What this can show is limited.** All parts were played by one kind of model,
on one small idea. A real owner drifts, contradicts themselves and gets tired
in other ways. The interviewer did not know the facts, but had asked for the
kinds of traps to hide, such as a clash and a change of mind. So the trial was
kinder than life.

**What worked:**

- Of 17 facts on the sheet, 11 came out in full, two in part, and four not at
  all. It took 16 messages in the first sitting and three in the second.
- The early draft brought two corrections at once.
- Two statements that clashed were set side by side. The owner said, "I did
  say both, didn't I", and settled it.
- The last question, "what have I not asked about?", brought up broken tools.
  They became a requirement.
- The builder delivered the first small issue. All 13 of its tests passed when
  run again, and it tried the program over HTTP. It was not tried on a real
  screen.

**What went badly:**

1. **The deadline was never asked about.** The owner needed it by the first
   week of April. The skill said "time and money", and only money was asked.
   A line in a skill is not a guarantee. A list must be ticked off.
2. **Who looks after it later was never asked either**, though the skill named
   it. The sheet says the owner had not thought about it.
3. **The central thing was wrong until late.** A loan belongs to a *plot*, not
   to a person. That came out only in the second sitting, after the first
   issue had been built on persons. That code would need changing.
4. **An assumption was never found.** Spades and rakes are not to be written
   down at all when they stay on the grounds. The specification used a spade
   in its own examples, and the owner did not react.
5. **Three questions in one.** One turn asked who, how many and what they
   carry. Only the first got a proper answer. The rule stood in the skill, and
   was broken all the same.
6. **The specification had holes its writer did not see.** The stranger and
   the builder both found that nothing said how the first names get in. Both
   also saw that a small computer without internet may forget the date after a
   power cut. All lateness rests on that date.
7. **The plan had faults that no check saw.** The stranger found three epics
   that did not wait for something they needed. The second small issue said it
   waits for nothing, though it builds on the first. `dev-org issue-check`
   passed it. A draft has no number yet, so there was nothing to point at.
8. **The privacy question got no good answer.** The owner said "whatever you
   think is best". The skill had no better step than a default.
9. **The owner had to leave at message 16.** That is more than a tired person
   may want in one go.
10. **Stopping and starting again was not really tested.** The second sitting
    came minutes later, in the same session. Setting up a repository, CI and
    refill was not tried at all.

The skill was changed for points 1 to 9, and tried again on a second project;
that trial is the next section.

## The second trial: the Tuesday dinner

The mended skill was tried on 25 December 2026 (issue #4311). A session of a
smaller model, not the interviewer's, made up a project and wrote 17 facts on
a sheet before the interview. The interviewer, following the skill, never saw
the sheet until the owner was told the trial was over. The project: Marit runs
a weekly dinner in a church hall for lonely or poor neighbours, and the paper
list no longer holds.

It took 12 questions and one early draft in a single sitting. The owner said
they needed to stop at question 12. The interviewer stopped there and saved
the notes, the open topics and the next question.

**What came out.** Of 17 facts, 14 came out in full, two in part, and one not
at all.

- The deadline came out at once when asked: 3 February, because a grant needs
  a report, and without it the kitchen is lost. So did the money (0 kroner
  now, at most 300 a month) and who takes over: nobody, which the owner had not
  thought about. All three were missed or half asked in the first trial.
- The central thing came out before the draft: one guest is a household, a
  carer is not counted, and children are not counted at all.
- The early draft brought five corrections in one answer. They covered the
  closing time for signing up and that the cook counts plates, not households.
  The report holds three monthly numbers only, and phone numbers make the
  owner uneasy. The change of mind on the sheet came here.
- A clash was set side by side: "children don't count when we plan the food"
  against "the cook plans per plate". It was no clash, but it brought out a
  rule nobody had named: a guest may take a second plate home for a neighbour.
- The owner corrected an earlier answer by herself: not everyone signs up
  alone, since half have no smartphone.
- The last question, "what have I not asked about?", brought three facts: the
  six cooks, two of whom cannot use apps, the law question, and what success
  looks like.

**What was missed.**

- **The hall's oven takes about 40 plates at most.** No question asked about
  limits of the place, and the owner never named it. The topic list now asks
  "how many at most" under the place.
- **Shopping and the cooks' rota** were part of the idea on the sheet. They came
  up only at the end, and were never asked about.
- **The change of mind went another way** than on the sheet. The owner was to
  ask for full names, and change her mind on hearing it read back. The draft
  guessed first names already, so she went straight to a nickname and a number.
  The read-back that should catch a change of mind was not tested.

**What went badly.**

1. **Two asks under one question mark.** Question 2 was "who are the people
   who sign up, and how do they sign up today?". Question 6 joined a date and
   its reason the same way. Counting question marks did not catch either. The
   skill now counts asks joined by "and" too. The topic for the deadline
   itself invites a double question.
2. **The topics were not worked in order.** Three topics were never asked:
   what is different when it works, what would make it a waste, and what
   people do when they forget or cheat. The final question rescued two of
   them. The topics left over were named when the sitting stopped.
3. **The legal question has still no good answer.** The owner raised it
   herself and could not answer it. The skill's default was to keep no phone
   numbers, which she accepted.
4. **Stopping and carrying on was only half tested.** The notes were written
   with the phase, the ticked topics and the next question, but no new session
   carried on from them.
5. **Only phases 1 and 2 were tried.** No specification was written, no fresh
   reader looked for holes, and no first issue was built. The time for the
   delivery did not allow it.
6. **The trial was still kind.** The interviewer wrote the list of the kinds of
   trap to hide, so it knew there would be a clash and a change of mind.

The skill was changed for points 1 and the missed limit of the place. The
other points need a longer trial, on a real project. The example above shows the plan after the faults were mended.

## What to build first

Each step is useful by itself, and the order can stop after any of them.

1. **The skill, installed, with the form for the specification.** Use it by
   hand on one real, small project of the owner's. Everything else waits for
   what that teaches. *Useful alone: a good specification, also for work that
   dev-org will not do.*
2. **`dev-org spec-check`.** It proves structure and coverage, and prints the
   overview. `scripts/spec_pages.py` does similar work for dev-org's own
   specification. *Useful alone: any project can run it in CI.*
3. **Refill reads the project's specification and its own module map.**
   *Useful alone: it also helps a project whose epics were filed by hand.*
4. **`dev-org epics-file`**, with a first look before anything is filed, and
   the order between epics. It must let one draft wait for another by a name
   until both have numbers. *Useful alone: no more copying by hand.*
5. **Plain `dev-org init` for an empty project.** It makes the board, the
   form, CI and the first running function, and can be run again safely.
   *Useful alone: it keeps a promise the specification already makes.*
6. **The change of mind by look-up**, `--touches`. *Useful alone: any change
   to a specification shows its reach.*

`dev-org epics-file --dry-run FILE` gives the first look over a file of
drafts: each draft's title, the requirements it covers and the drafts it
waits for, in waiting order, with nothing filed. A wait for an unknown name,
or a circle of waits, is refused with the names involved. Without
`--dry-run` the command shows the filing, and files it after `--yes`.

Step 3 comes before 4 for a reason. Filing epics that refill then splits
blindly would make poor work faster.

Before step 2 the specification of dev-org needs a section on how a project
starts, with acceptance tests. That is a pull request the owner merges.

**How to tell that it works.** On the first real projects, count these: how
many questions the builders had to guess at, how many issues were rewritten,
and how often the owner was asked during the first two epics. No target is
set, since there is nothing yet to compare with.

## Open questions for the owner

1. **Is a complete list of epics enough?** Proposed: yes, with the overview
   above, and small issues only for the first epic. The rest builds on this.
2. **Which project is the first?** Proposed: a real and small one that the
   owner wants for themselves, so the answers are real.
3. **Who marks the first issues ready?** The board page says the owner. Refill
   does it by itself today. Proposed: the owner for the first epic, and refill
   after the trial delivery.
4. **Where do the owner's notes live?** Proposed: in the hub, not in the
   repository, since that may be public.
5. **May dev-org create the repository itself?** It needs wider access than
   today. Proposed: the owner creates it, and `init` fills it. The generations
   page already says the same.
6. **How does an epic say what it waits for** before the graph takes over?
   Proposed: wait for the graph, and open one or two epics at a time.

## The skill

The draft that stood here as an appendix is now installed as
[the skill for starting a project](../../skills/dev-org-start-project/SKILL.md)
(issue #4311). It is kept in one place only, so the two cannot drift apart.
`tests/test_start_project_skill.py` checks that it keeps the topic list, the
rule of one question in each message, and the steps for stopping and carrying
on.

