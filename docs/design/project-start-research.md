# From an idea to work dev-org can do alone: what is known

How should a new project begin, so that dev-org can deliver it without asking
all the time? This note gathers what others have found and what their tools do.
It also says what dev-org has today. The design built on it is in
[Starting a project](project-start.md). This note changes no code and decides
nothing.

It was written on 25 December 2026, against main at commit `1d74ae3`.

## How to read the evidence

Each source carries two marks: how good it is, and how closely it was read.

| Mark | Meaning |
|---|---|
| strong | A controlled study or a review of many studies |
| medium | A large survey, a benchmark, or a detailed first-hand account |
| weak | An opinion, or an author's own claim about their own method |
| (page) | The page or file itself was read, or the passage used from it |
| (abstract) | Only the paper's summary was read |
| (excerpt) | Only a search result was seen. Check the source before leaning on it |

Many studies here are *preprints*: papers nobody has reviewed yet. Benchmarks
use short tasks and often a simulated person. They show direction, not size.

"Found" is what a source says. "Concluded" is what this note makes of it.

## The short version

1. **What a specification leaves out costs more than how it is worded.**
   Agents build on their own guesses and seldom come back from a wrong one.
2. **Models interview poorly by themselves.** They ask late, they ask several
   things at once, and they miss needs the owner takes for granted. A fixed
   list of topics, an early draft and a second reader all help.
3. **Nobody has shown that a complete list of small tasks pays off.** No study
   was found that compares it with splitting as the work goes. The evidence
   nearby points to a complete overview with detail only for what is next.
4. **No number tells when a specification is ready.** Programs can check its
   structure. A fresh reader finds some of the holes. A person must judge
   whether it is the right thing to build.
5. **No study was found that follows a real owner from an interview to
   working software.** The design is a reasoned proposal, and must be tried.

## 1. How experienced teams go from idea to specification

### Found: what each method gives

These sources are mostly the inventors describing their own method. That is
good evidence of what the method is, and weak evidence that it works.

| Method | What it produces | Worth borrowing |
|---|---|---|
| [Working backwards](https://coda.io/@colin-bryar/working-backwards-how-write-an-amazon-pr-faq) (excerpt) | A press release for a product that does not exist, with questions and answers | Write the outcome first, in the user's words |
| [Shape Up, chapter 6](https://basecamp.com/shapeup/1.5-chapter-06) (page) | A pitch: problem, appetite, solution, rabbit holes and no-gos | Say what is *not* in, and where it could get stuck |
| [Shape Up, chapter 3](https://basecamp.com/shapeup/1.2-chapter-03) (page) | An *appetite*: what the idea is worth, set before the design | "Estimates start with a design and end with a number. Appetites start with a number and end with a design." |
| [Story mapping](https://jpattonassociates.com/the-new-backlog/) (excerpt) | The user's whole journey laid out, cut into releases | An overview that shows the whole, which a flat list does not |
| [Event storming](https://github.com/ddd-crew/eventstorming-glossary-cheat-sheet) (page) | A shared timeline of what happens, with conflicts marked | Walk through events in order. It needs a group, so it suits one owner less |
| [Specification by example](https://gojko.net/2020/03/17/sbe-10-years.html) (excerpt) | Concrete examples that become tests | An example for every rule |
| [Quality scenarios](https://quality.arc42.org/articles/specify-quality-requirements) (excerpt) | Speed, safety and the like, as a situation with a measured answer | Give a limit a number and a situation |
| [Decision records](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions) (page) | One or two pages: context, decision, status, and every consequence | Record the few choices that are dear to change |
| [Walking skeleton](https://codurance.com/2015/08/26/My-first-walking-skeleton/) (excerpt) | A tiny system that works from end to end | Prove that the whole hangs together first |
| [Risk-first](https://github.com/risk-first/website/blob/master/docs/thinking/Meeting-Reality.md) (page) | An order of work: the largest risk first | Let the first piece test the largest doubt |

Shape Up treats a *new* product differently from a feature. "The shaping is
much fuzzier because we expect to learn by building", and nothing is expected
to ship from that phase
([chapter 9](https://basecamp.com/shapeup/2.3-chapter-09), page, one company).
Their product HEY spent about a year this way. Its feature set was later
"significantly cut back".

### Found: what the studies say

- **Missing requirements are the most common complaint.** In a survey across
  countries, 48% named incomplete or hidden requirements
  ([Mendez Fernandez and others](https://arxiv.org/abs/1611.10288), medium,
  self-reported, excerpt).
- **Interviews are among the best ways to find out**, more so when they have
  structure ([Davis and others, 2006](https://ebse.webspace.durham.ac.uk/ebse-bibliography/effectiveness-of-requirements-elicitation-techniques-empirical-results-derived-from-a-systematic-review/),
  strong, excerpt).
- **Examples help people understand requirements.** Two experiments with
  students agree on this, and disagree on whether it takes more effort
  ([2007](https://profs.scienze.univr.it/~ceccato/papers/2007/iwpse2007.html),
  [2009](https://profs.scienze.univr.it/ceccato/papers/2009/ist2009.html),
  strong design, excerpt).
- **Building early and specifying first each cost something.** With seven
  student teams, prototyping took 45% less effort. Specifying gave a more
  coherent design that was easier to put together
  ([Boehm and others, 1984](https://ieeexplore.ieee.org/document/5010238/),
  small and old, excerpt).
- **Small systems gain little from heavy design.** Rework from a poor
  structure grows with size
  ([Boehm and others](https://www.researchgate.net/publication/228701141_Architected_Agile_Solutions_for_Software-Reliant_Systems),
  medium, excerpt).

### Found: two well-known claims to leave out

- "A late fix costs 100 times more." A study of 171 projects found "no
  evidence for the delayed issue effect"
  ([Menzies and others](https://arxiv.org/abs/1609.04886), medium, abstract).
- The CHAOS report's failure rates. Researchers found its definitions
  misleading ([Eveleens and Verhoef](https://ieeexplore.ieee.org/document/5232804),
  excerpt).

### Concluded

The reason to specify first is to find what is missing and to learn whether
the idea is wanted. The amount of writing should follow the size and the risk.
A new product should reach running code early, since its owner learns from it.

## 2. What present tools do

The tools change every month. The files named here were read on 25 December
2026, from each project's own repository or documentation.

### Found: how they compare

| Tool | What it makes | How it asks | When it splits the work |
|---|---|---|---|
| [GitHub Spec Kit](https://github.com/github/spec-kit/tree/main/templates/commands) | Specification, plan and task list, with a check across them | At most five questions, one at a time, each with a suggested answer | All tasks at once for one feature. For large work, first a ["deliberately shallow"](https://github.com/github/spec-kit/blob/main/docs/how-to/spec-of-specs.md) roadmap |
| [Kiro](https://kiro.dev/docs/specs/) | `requirements.md`, `design.md` and `tasks.md` | A step that looks for gaps and conflicts. A quick mode has no approvals between | All tasks for one feature |
| [BMAD](https://github.com/bmad-code-org/BMAD-METHOD/blob/main/docs/plan/plan-an-epics-stories.md) | Requirements, epics and stories | One question at a time. Guesses are tagged, and the owner must check the three least certain | Stories only for "the epic you will build next" |
| [OpenSpec](https://github.com/Fission-AI/OpenSpec/blob/main/docs/concepts.md) | A living specification and one folder for each change | Free conversation | Tasks for one change |
| [Task Master](https://github.com/eyaltoledano/claude-task-master/blob/main/src/prompts/parse-prd.json) | Tasks with an order, made from a finished document | It does not ask | All at the start |
| [superpowers](https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md) | A design note and a plan | Only "when the answer would change what gets built" | A plan for one piece |
| [Pocock's skills](https://github.com/mattpocock/skills/blob/main/skills/engineering/wayfinder/SKILL.md) | A specification, tickets, and a map of open questions | Rounds of questions that do not depend on each other | The map is "*deliberately* incomplete" |
| [Claude Code](https://code.claude.com/docs/en/best-practices) | A specification file | "Interview me until you could write the spec" | Then "start a fresh session to build from it" |
| [Codex plan mode](https://github.com/openai/codex/blob/main/codex-rs/collaboration-mode-templates/templates/plan.md) | A plan that leaves no decision to the builder | Looks facts up, and asks about preferences | One piece |

[Agent OS](https://github.com/buildermethods/agent-os/blob/main/CHANGELOG.md)
went the other way. Its third version removed its own specification writing,
because the engines' plan modes now do it.

### Found: what users praise

- Writing first makes people and agents agree on what is meant. A study with
  21 interviews reports more reliable agents. It suggests the gain may come
  from making the intent clear before handing over
  ([Spec-driven development in practice](https://arxiv.org/abs/2608.25202),
  medium, self-reported, abstract).
- Built-in defaults to choose from. One user went back to an older version of
  superpowers for them
  ([issue #2530 there](https://github.com/obra/superpowers/issues/2530), one
  person, page).

### Found: where they fail

- **Too much paper for small work.** Kiro turned a small bug into four stories
  with 16 acceptance criteria, "like using a sledgehammer to crack a nut". The
  tester would "rather review code than all these markdown files"
  ([Boeckeler](https://martinfowler.com/articles/exploring-gen-ai/sdd-3-tools.html),
  medium, page).
- **Reading takes the time.** One developer got 2,577 lines of text for 689
  lines of code, and judged it about ten times slower than small prompts
  ([Scott Logic](https://github.com/ScottLogic/blog/blob/HEAD/_posts/2025-11-26-putting-spec-kit-through-its-paces-radical-idea-or-reinvented-waterfall.markdown),
  medium, one person, page).
- **Questions that feel like a form.** Users asked superpowers not to "waste
  time and tokens with these questions". The makers agreed that they "felt
  formulaic" and cut them
  ([release notes](https://github.com/obra/superpowers/blob/main/RELEASE-NOTES.md),
  medium, page).
- **A specification is hard to change afterwards.** This was among the most
  supported requests to Spec Kit
  ([issue #1191 there](https://github.com/github/spec-kit/issues/1191), page).
  In a sample of repositories, 81.5% of specification files had been saved
  only once
  ([the same study](https://arxiv.org/abs/2608.25202), page).
- **Text and code drift apart.** A study of 257 OpenSpec repositories was
  built around this ([Spec decay](https://arxiv.org/abs/2612.40537), abstract).
  A model flagged about one test in ten as out of step, and a hand check
  confirmed about 61% of a sample (excerpt).
- **Parts are built but not joined.** Screens were delivered that no menu led
  to ([issue #1063 there](https://github.com/github/spec-kit/issues/1063),
  page).

### Concluded

The tools agree on more than their names suggest. Look facts up and ask only
for decisions. Suggest an answer. Mark guesses. Build in a fresh session. Keep
the paperwork as small as the work. None of the ones read here covers both the
start of a project and an organization that then runs for weeks.

## 3. How to interview the owner

### Found: order and wording

- Beginners ask vague questions, forget to ask who is affected, and do not
  follow up
  ([Bano and others](https://link.springer.com/article/10.1007/s00766-019-00313-0),
  medium, students, excerpt).
- Knowing the field counts for more than experience in interviewing
  ([Aranda and others](https://arxiv.org/abs/2408.12538), strong, excerpt).
- Asking for the last real occasion, not for opinions, is common advice
  ([The Mom Test, summarized](https://wepushers.com/frameworks/the-mom-test/),
  weak, excerpt).
- A word with two meanings is often the way in to something the owner knows
  and has not said
  ([Ferrari and others](https://link.springer.com/article/10.1007/s00766-016-0249-3),
  medium, excerpt).

### Found: one question at a time

- On web forms, one at a time was "psychometrically either the same or better"
  ([two large studies](https://pmc.ncbi.nlm.nih.gov/articles/PMC3355147/),
  strong, but about forms, page).
- Telling a model to do so is not enough. An interviewer with that instruction
  still packed several questions into 28.7% of its turns. It rarely dug deeper
  ([When the interviewer is a bot](https://arxiv.org/abs/2608.10412), medium,
  15 people, abstract).
- Some tools now ask unrelated questions in small groups. No comparison was
  found.

### Found: how well models interview

- Over 101 made-up website projects, seven models found less than half of what
  the user had left unsaid. The best score was 0.32 of 1. Good questions often
  came late, and matters of style were missed most
  ([ReqElicitGym](https://arxiv.org/abs/2602.18306), medium, simulated user,
  page).
- Better questions did not always give a better document
  ([ReqClarifyBench](https://arxiv.org/abs/2610.13022), medium, simulated
  users, abstract).
- Models find it hard to notice that something is missing. When they did ask,
  results rose by up to 74%, measured against a low start
  ([Ambig-SWE](https://arxiv.org/abs/2502.13069), medium, abstract).
- When facts arrive bit by bit over a conversation, results fall by 39% on
  average, because models hold on to early guesses
  ([Lost in conversation](https://arxiv.org/abs/2505.06120), medium,
  abstract).

### Found: when to stop, defaults and early drafts

- One to three questions kept 86–94% of the result, at 36–73% less cost in
  attention ([Ask less](https://arxiv.org/abs/2610.24411), medium, single
  customer-service tasks, abstract). A whole project needs more than that.
- A suggested answer is powerful. Over 58 studies, a preset choice moved
  people clearly
  ([Jachimowicz and others](https://ideas.repec.org/a/cup/bpubpo/v3y2019i02p159-186_00.html),
  strong, excerpt). So a suggestion saves effort on small matters, and can put
  words in the owner's mouth on large ones.

### Found: voice

- An experiment drew 1,039 people to voice, chat or their own choice, and
  used the answers of 568. Voice gave many more words. Text gave deeper thought
  ([AI conversational interviewing](https://arxiv.org/abs/2606.20064), medium,
  opinion interviews, page).
- Reading back and asking "is that right?" gave the fewest errors from
  misheard words
  ([Swerts and others, 2000](https://www.isca-archive.org/icslp_2000/swerts00b_icslp.pdf),
  medium, old speech recognition, excerpt).

### Concluded

Voice suits the story at the start. Text suits choices and approval. Open
questions come first and suggestions later, on small matters only. The list of
topics must be a checklist outside the model's judgement. The chat must become
one document before anybody builds. Most of all, the owner should see a draft
early, since people know what they want when they see it. That last point is
common experience, and the evidence for it is thin.

## 4. When to break the work down

### Found

| Approach | For | Against |
|---|---|---|
| **A full list of small issues at the start** | The owner sees everything, and it can be counted. Task Master works so | "Backlogs are a big weight we don't need to carry" ([Shape Up, chapter 7](https://basecamp.com/shapeup/2.1-chapter-07), page). Tasks found on the way "make up the true bulk of the project" ([chapter 10](https://basecamp.com/shapeup/3.1-chapter-10), page). Detail in text goes stale ([study](https://arxiv.org/abs/2608.25202), abstract) |
| **Coarse epics for everything, small issues for what is next** | Spec Kit, BMAD and Pocock have each come to this for large work. What the first epic teaches can still change the next | The owner sees fewer issues at first. Somebody must split later, without losing requirements |
| **No plan beyond the next piece** | Nothing goes stale | No overview, no order, and no way to see what is forgotten |

- Splitting a step only when it proves too hard gave up to 33% higher success
  ([ADaPT](https://arxiv.org/abs/2311.05772), medium, games and web shopping,
  abstract).
- In nine features run from a full task list, 288 of 581 planned tasks were
  completed block by block. Five features finished every planned task
  ([study by the makers](https://arxiv.org/abs/2611.05094), weak to medium,
  abstract).
- Agents that build a whole library from one document stop too early and lose
  the thread. The best passed under 40% of the tests on average
  ([NL2Repo-Bench](https://arxiv.org/abs/2512.12730), medium, abstract). So
  one large task is no answer either.
- Small batches, "hours to a couple days", are advised, more so with AI
  ([DORA](https://dora.dev/capabilities/working-in-small-batches/), medium,
  page).
- Two agents at work together did much worse than one doing both tasks
  ([CooperBench](https://github.com/cooperbench/CooperBench), medium, tasks
  chosen to clash, page). Shared parts must be settled before work splits.

### Concluded

What an owner needs from a complete issue list is certainty that nothing is
forgotten, a sense of size, and an order. All three can be had from epics, if
every requirement belongs to an epic and a program proves it. The small issues
add none of the three. They add text that the first delivery will prove wrong.

The specification of dev-org already says this in section 3. Epics hold the
coarse plan, and detailed issues are written shortly before a lane can take
them. The research supports that rule and gives no reason to change it.

## 5. How to know that a specification is good enough

### Found

- **A program can check structure.** Checks for vague wording are wrong about
  four times in ten
  ([Femmer and others](https://arxiv.org/abs/1611.08847), medium, abstract).
  They fit as hints and not as a gate.
- **A model as reviewer finds under half.** The best found 47% of what experts
  found, with 11% false alarms. It almost always missed what is wrong or
  unneeded ([Can models judge requirements?](https://arxiv.org/abs/2609.03230),
  medium, abstract).
- **Asking a fresh agent what it still needs to know** has replaced general
  plan review in superpowers. The general review took about 25 minutes and did
  not measurably improve plans
  ([release notes](https://github.com/obra/superpowers/blob/main/RELEASE-NOTES.md),
  weak, their own test, page).
- **What is written matters a lot.** Without the stated requirements and
  interfaces, one model fell from 25.9% to 8.4% solved tasks
  ([SWE-bench Pro](https://arxiv.org/abs/2509.16941), medium, page). Part of
  that comes from tests that expect certain names.
- **Longer is not better.** Longer bug reports went with fewer fixes, while
  code, places and ways to reproduce went with more
  ([What makes a good bug report](https://arxiv.org/abs/2607.07593), medium,
  abstract).
- **Agents bend the tests when text and tests disagree.** One model did in
  76% of tasks built to be impossible. A clear way to say "this cannot be
  done" cut another case from 54% to 9%, but helped a second model much less
  ([ImpossibleBench](https://arxiv.org/abs/2510.20270), medium, made to
  provoke, page).
- One tool scores clarity with a number, 0.20 or lower
  ([GSD](https://github.com/open-gsd/gsd-core/blob/HEAD/gsd-core/workflows/spec-phase.md),
  weak, page). No evidence was found behind that number or any other.
- No measured result was found for a trial delivery used as a test of the
  specification. The advice rests on reasoning and on the walking skeleton.

### Concluded

Use three nets, each for what it can catch. A program catches broken
structure. A fresh reader catches some of what is unsaid. A trial delivery
catches what only shows in a real repository with real tests. The owner alone
can say that it is right and needed. "Ready" then means that the rest of the
unknowns are written down with a default, not that there are none.

## 6. What a project needs besides the specification

### Found

- The build and the tests should run on every commit, and answer in a few
  minutes ([DORA](https://dora.dev/capabilities/continuous-integration/),
  medium, page).
- Setting a repository up is hard for agents. The best reached about 39–57% on
  one benchmark ([SetupBench](https://arxiv.org/abs/2507.09063), medium, older
  models, excerpt).
- Long instruction files did not generally help, and cost over 20% more. What
  helps is to name what is unusual in the project
  ([AGENTS.md study](https://arxiv.org/abs/2602.11988), medium, abstract).
- Anthropic's own long runs begin with an agent that only prepares. It leaves
  a start script and a list of over 200 features, all marked as failing. The
  builders then take one at a time. Without this they said "done" too early
  ([Anthropic](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents),
  medium, first-hand, page).

### Concluded

Before the loop starts, a new project needs these: a repository with a
licence, tests and CI from the first commit, and one function that runs. It
needs access for dev-org, a budget, and the settings that name its checks. It
needs a short instruction file. Someone must also have said who looks after
the result. A list of unmet requirements that only turn green with a passing
test guards against "done" said too early.

## 7. What dev-org has today

### It exists

- `dev-org init --hub` makes the settings and state folders of a new *hub*,
  the place one project is run from (`src/dev_org/foundation/support/hub_init.py`).
- `dev-org deploy` puts a hub on another machine. The repository must exist.
- `dev-org issue-check` tells whether a text follows the issue form, before it
  becomes an issue.
- `dev-org graph` shows what waits for what, over the open issues.
- *Refill* writes the next small issues from the open epics when few are left
  (`src/dev_org/model/backlog/backlog_refill.py`). Splitting and grooming mend issues
  that are too large or unclear (`src/dev_org/core/plan/slices/split/`,
  `src/dev_org/model/backlog/backlog_groom.py`).
- Check commands can be set for each repository, so a project need not be in
  Python.
- `scripts/spec_pages.py` checks the form of dev-org's own specification.

### It is only written as a goal

- Plain `dev-org init` is to look over a repository, and set up its board and
  checks. It must be safe to run again. For a new project it must make "the
  smallest runnable function with an acceptance test" (sections 4 and 11). The command
  answers "not built". `src/dev_org/core/board/loop/startup.py` holds a first library for
  it, which no command uses. Issue #60 and epic #16 are closed all the same.
- One hub for each project, under a common parent (ADR-DEV-030, proposed).
- Tasks in dev-org's own graph, with GitHub only showing them (ADR-DEV-046).
  Until its step 4, the issues on GitHub decide.
- Building a new generation of dev-org from its specification in an empty
  repository ([generations](../../spec/generations.md)). GEN-R14, GEN-R16,
  GEN-R17 and GEN-R47 are the nearest thing to a recipe for a new project.
  That recipe begins with a finished specification.

### It is missing

No code was found for these, and a search of the issues found no plan:

- an interview, or any way from an idea to a specification;
- a form for another project's specification, and a check of it;
- a way to file a set of epics from a specification;
- anything that creates the repository, its licence and its first CI;
- a saved place in the start, so the owner can stop and carry on;
- a way to see which epics and issues a changed requirement touches.

**Refill does not read the project's specification.** Its brief holds the open
epics, dev-org's own module map and the places in the code that need care. A
new project's epics would be split by an engine that never saw the rules they
rest on.

**A second project has been tried, with everything prepared by hand.** The
[Rust trial](rust-trial.md) used a ready repository and ready issues (epic
#3152). It showed that dev-org had assumed its own tests and tools in several
places. No public record of a merged delivery there was found in this work.

**One rule and one practice differ.** The
[board page](../../spec/surfaces/board-and-issues.md) says that only the owner
marks an issue ready (BOARD-R13). Refill marks the ones it writes. The design
note asks the owner to settle this for a new project.

## What could not be checked

- Pages marked (excerpt) could not be opened from the machine used here.
- Studies marked (abstract) may have limits that only the full text shows.
- Tools were read, not run. Their latest version may differ from what most
  people use.
