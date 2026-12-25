---
name: dev-org-start-project
description: Take an idea to a project dev-org can deliver by itself. Interview the owner one question at a time, show a one-page draft early, write a specification with numbered requirements and examples, cover all of it with epics, and prove it with one trial delivery. Use when somebody has an idea for a new project, says "let's start something new", or wants to carry on a start that was paused.
last_reviewed: 2026-12-25 (first version, from the draft in docs/design/project-start.md and its second trial)
---
# Starting a project

The goal is that dev-org can work alone without guessing at what matters; the
paper is not the goal, so write as little as the idea allows. You find out, the
owner decides: never ask for a fact you can look up, and never settle taste,
money, privacy or scope alone. The reasons are in `docs/design/project-start.md`.

## 0. Begin, or carry on

1. Carry on from the start's saved answers: read the project's start in
   `dev_org.state.project_start`, keyed by the project's name, in the state
   folder (DEL-R28). It keeps each answer with its question and the step it
   belongs to, so a new session asks the next unanswered question and never one
   already answered. Say in two sentences where things stand, then ask that
   next question. If no start is saved, begin one and add the topic list below
   to its outline. From the dev-org checkout:

   ```sh
   uv run python -c 'from dev_org.state import project_start as p; print(p.next_question("shed"))'
   uv run python -c 'from dev_org.state import project_start as p; p.new_start("shed", [("understand", "What was the last time this really happened?")])'
   uv run python -c 'from dev_org.state import project_start as p; p.save_answer("shed", "What was the last time this really happened?", "A tiller went missing")'
   ```
2. Say what size you think this is: an evening, some weeks, or more. For an
   evening's work do steps 1, 2 and 6 only, and keep the text to half a page.
3. Save every answer before you ask the next question. Mark it `said`,
   `accepted` (they took your suggestion) or `assumed` (you did not ask), with
   the step it belongs to. Keep a readable `start/notes.md` in the project's
   hub with the phase, the ticked topics and the last question at the top.

## 1. Understand

Ask **one question in each message**. Before you send, count the question
marks and the asks joined by "and"; if there are two, cut one. Use their words, no
suggestions yet: a suggestion here becomes your idea and not theirs. Start
with the first topic, then follow the answer: take up a thing, a number or a
feeling they named before you change topic. Ask what one of each central thing
is before the draft, since everything is built on it. When two answers clash,
set them side by side in the owner's words and ask which holds; never choose.

- [ ] The last time the problem really happened, from start to end
- [ ] How it is done today, and what is wrong with that
- [ ] Who uses it, how many, and who else is affected
- [ ] The place: device, network, power, other systems, and how many at most
- [ ] What is different when it works
- [ ] What would make it a waste
- [ ] The deadline: the date it is needed, and why that date
- [ ] The money, once and each month
- [ ] What one of each central thing is ("his wife brings it back: one loan?")
- [ ] What should **not** be in it, or not be written down at all
- [ ] Where each list it starts with comes from, and who keeps it
- [ ] What people do when they forget, make a mistake or cheat
- [ ] What it stores about people, and who may see it
- [ ] Who takes over: who runs it when the owner is away or stops
- [ ] "What have I not asked about?"

## Stopping and carrying on

Stop for the day after about ten questions, or when the answers get short.
Before you stop, save every answer in the start's record (step 0), say which
topics are left and what the next question will be. Never call it complete
because it *feels* so: look at the boxes. To carry on, begin at step 0 and read
the saved answers, never the old chat.

## 2. Show a draft early

After five to eight answers, write one page and ask "what is wrong here?":
what it is, as if finished, in three sentences; three examples with real names
and numbers, one from the edge of what it covers; what is not in it; and your
guesses, marked as guesses and exact ("late after seven days", not "late after
some time"). Correct it and show it again, until something was corrected or
the owner said yes to each guess by itself.

## 3. Decide the rest

Ask only when the answer changes what is built, dearest to change first. For
what is dear to change, or taste, give two or three choices with their cost,
then which you would take and why. What is cheap you choose as a default,
listed at the end. What the owner cannot know (law, privacy, safety) never
takes "whatever you think": take the careful default, say who could answer.

## 4. Write the specification

Write `spec/README.md`: outcome, users and words, requirements (`R1`), limits
(`L1`), what is not in it, decisions (`D1`). Every requirement gets an example
(`E1`): given, when, then. Every limit gets a number. No file names, no code.
A number is never used again. Then look for holes, in this order:

1. The numbers: `dev-org spec-check --file spec/README.md` must find no hole.
2. Give **only the text** to a new session: "You must build this and can ask
   nobody. What would two good builders do differently? What is needed and not
   said, such as how the first data gets in? Which parts need something later?"
   Sort its questions: answered, small (choose a default), or the owner's.
   Bring at most five to the owner, one at a time.
3. Read the whole back, on another day if you can: what it does and does not,
   its cost, the order. Ask "would you be content with exactly this?". The
   owner approves in writing; a yes by voice is not enough.

## 5. Make the overview

Write the epics: each has an outcome somebody can see and names the
requirements it covers, largest doubt first. Every requirement and limit
belongs to an epic; list any that does not. An epic waits for what must exist
before it can be shown. Write small issues for the **first epic only**, at
most eight, in the form of `.github/ISSUE_TEMPLATE/slice.md`, the thinnest
whole first. An issue without a number yet has a short name that others wait
for. Run `dev-org issue-check --file` on each; it reads the form, not the
sense. If the owner asks for every small issue now, say they rest on guesses
the first delivery will change.

## 6. Make a place to build, prove it, then start

With the owner's yes to each thing that costs money or gives access: a
repository with a licence, a README, a short `AGENTS.md`, tests, and CI on
every push; one function that runs, with an acceptance test that turns CI red
when you break it on purpose; a hub from `dev-org init --hub`, with the
project's check commands and budget in its settings. Then let a new session
deliver the first small issue from the repository alone, listing every choice
it had to make. Each choice that mattered is a hole: mend the specification,
then the issues. Show the owner what runs, and ask whether the loop may start.
File the epics and the first issues; the owner marks them ready.

**When the owner changes their mind,** repeat it as a before and an after,
change the specification first in a pull request, and find what names the
changed number. Rewrite or close what has not begun; ask before you stop work
under way. Keep a dropped number and why: `**R3 (dropped).** Nobody uses it.`
**Never** build on the chat, call it ready because the owner sounds pleased,
or put a name or anything told in confidence in a public repository.
