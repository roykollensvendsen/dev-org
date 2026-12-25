# Starting a project: from an idea to work dev-org can do alone

The owner has an idea. This note proposes the way from there to a project that
dev-org delivers by itself: a conversation, a specification, a plan, and a
first piece that runs. The findings it rests on are in
[the research note](project-start-research.md). The note changes no code. The
owner has not approved it. If they do, the work is ordered on the board, not
here.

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
> **L1.** Everything works without internet.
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

The draft below has been changed for points 1 to 9, and has not been tried
again since. The example above shows the plan after the faults were mended.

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

## Appendix: a draft of the skill

This is a draft, and it is not installed. It would live in a folder named
`dev-org-start-project` beside the others in `skills/`.

```markdown
---
name: dev-org-start-project
description: Take an idea to a project dev-org can deliver by itself. Interview the owner one question at a time, show a one-page draft early, write a specification with numbered requirements and examples, cover all of it with epics, and prove it with one trial delivery. Use when somebody has an idea for a new project, says "let's start something new", or wants to carry on a start that was paused.
last_reviewed: YYYY-MM-DD (first version)
---

# Starting a project

The goal is that dev-org can work alone without guessing at what matters. The
paper is not the goal. Write as little as the size of the idea allows.

You do the finding out, the owner does the deciding. Never ask for a fact you
can look up. Never settle a matter of taste, money, privacy or scope alone.

## 0. Begin, or carry on

1. Look for `start/notes.md` in the project's hub. If it is there, read it and
   the specification. Say in two sentences where things stand, and go on from
   the first topic that is not ticked.
2. If not, make it, with the topic list below and every box empty.
3. Say what size you think this is: an evening, some weeks, or more. For an
   evening's work do steps 1, 2 and 6 only, and keep the text to half a page.

Save every answer before you ask the next question. Mark it `said`,
`accepted` (they took your suggestion) or `assumed` (you did not ask).

## 1. Understand

Ask **one question in each message**. Before you send, count the question
marks. If there are two, cut one. Use the owner's own words. No suggestions
yet, since a suggestion here becomes your idea and not theirs.

Start with the first topic. After that, follow the answer: take up a thing, a
number or a feeling they named before you change topic.

- [ ] The last time the problem really happened, from start to end
- [ ] How it is done today, and what is wrong with that
- [ ] Who uses it, how many, and who else is affected
- [ ] The place: device, network, power, other systems
- [ ] What is different when it works
- [ ] What would make it a waste
- [ ] The date it is needed, and why that date
- [ ] The money, once and each month
- [ ] What one of each central thing is ("when a husband takes it and his wife
      brings it back, is that one loan?")
- [ ] What should **not** be in it, or not be written down
- [ ] Where each list it starts with comes from, and who keeps it
- [ ] What people do when they forget, make a mistake or cheat
- [ ] What it stores about people, and who may see it
- [ ] Who runs it when the owner is away or stops

When two answers clash, set them side by side in the owner's words and ask
which one holds. Do not choose for them.

Stop for the day after about ten questions, or when the answers get short.
Topics left over are for next time. Never stop because it *feels* complete:
look at the boxes.

## 2. Show a draft early

After five to eight answers, write one page and ask "what is wrong here?".

- What it is, as if it were finished, in three sentences
- Three examples with real names and numbers. Take one from the edge of what
  it covers
- What is not in it
- Your guesses, marked as guesses. A wrong guess is quickly corrected, so make
  them exact: "late after seven days", not "late after some time"

Correct it and show it again. Do not go on until something was corrected, or
the owner has said yes to each guess by itself.

## 3. Decide the rest

Ask only when the answer changes what is built. Take the choices that are
dearest to change first.

- **Dear to change, or the owner's taste:** two or three choices, with what
  each one costs. Say which you would take, and why, after the choices.
- **Cheap to change:** choose, write it down as a default, and list the
  defaults once at the end.
- **The owner cannot know** (law, privacy, safety): do not take "whatever you
  think" as an answer. Take the careful choice as the default, say who could
  answer it, and keep it open.

## 4. Write the specification

Write `spec/README.md`: outcome, users and words, requirements (`R1`), limits
(`L1`), what is not in it, decisions (`D1`). Every requirement gets an example
(`E1`): given, when, then. Every limit gets a number. No file names, no code.

Then look for holes, in this order:

1. Run the check, when there is one. Until then, go through the numbers by
   hand: an example for each, no number twice, a default for each open one.
2. Give **only the text** to a new session: "You must build this and can ask
   nobody. What would two good builders do differently? What is needed and not
   said? Which parts of the plan need something that comes later?"
3. Sort its questions: already answered, small (choose a default), or the
   owner's. Bring at most five to the owner, one at a time.
4. Read the whole back to the owner, on another day if you can: what it does,
   what it does not, what it costs, and in which order it comes. Ask "would you
   be content with exactly this?". People change their minds here. Good.

The owner approves in writing. A yes by voice is not enough.

## 5. Make the overview

Write the epics. Each has an outcome somebody can see, and names the
requirements it covers. Put the largest doubt first, not the easiest part.

- Every requirement and limit belongs to an epic. List any that does not.
- For each epic ask: what must exist before this can be shown to somebody? It
  waits for that.
- Write small issues for the **first epic only**, at most eight, in the form
  of `.github/ISSUE_TEMPLATE/slice.md`. The first is the thinnest whole.
- Until an issue has a number, call it by a short name, and use that name
  where another one waits for it. Put in the numbers when they are filed.
- Run `dev-org issue-check --file` on each. It reads the form, not the sense.

If the owner asks for every small issue now, show the overview and say what it
costs: they rest on guesses that the first delivery will change.

## 6. Make a place to build

With the owner's yes to each thing that costs money or gives access:

1. A repository with a licence, a README, a short `AGENTS.md` with what is
   unusual here, tests, and CI on every push.
2. One function that runs, with an acceptance test. Break it on purpose, and
   see CI turn red.
3. A hub: `dev-org init --hub`. Name the project's check commands and its
   budget in the settings.

## 7. Prove it, then start

1. Let a new session deliver the first small issue from the repository alone.
   Ask it to list every choice it had to make.
2. Each choice that mattered is a hole in the specification. Mend the text,
   and then the issues.
3. Show the owner what runs. Then ask whether the loop may start.
4. File the epics and the first issues. The owner marks the first ones ready.

## When the owner changes their mind

Repeat it as a before and an after. Change the specification first, in a pull
request. Find what names the changed number. Rewrite or close what has not
begun, and ask before you stop work under way. Keep the number of a dropped
requirement, with one line on why.

## Never

- Build on the chat. Only what is written down counts.
- Say it is ready because the owner sounds pleased.
- Put a name, an address or anything told in confidence in a public repository.
```
