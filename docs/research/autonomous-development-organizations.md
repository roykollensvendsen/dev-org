# What others learned about development organizations that run themselves

dev-org lets coding agents pick issues, write code, test it and merge it with
little human help. This note asks what other projects have found out about
doing that well. It compares their findings with dev-org and proposes at most
ten changes. It changes no code and no rule.

Researched on 25 December 2026. dev-org was read at commit `0a08d59`.

## Summary

1. **dev-org does several hard things well.** It merges up to 236 changes a
   day, 78 percent of its issues need only one pull request, and code quality
   is not allowed to fall.
2. **Checking is the bottleneck, not writing.** Almost every first-hand
   account says so. Whoever merges fast has strong automatic checks.
3. **A reviewer that did not write the code finds faults the tests miss.**
   A supervising session read 24 of dev-org's pull requests and sent 8 of them
   back. Most changes get no such reading.
4. **dev-org seldom needs the owner's judgement.** Of 179 waits for the owner,
   127 were machinery that gave up. Written rules can take over most of the
   rest, once wrong choices are noticed and undone.
5. **Merge counts mislead.** They say nothing about what had to be repaired
   later, and dev-org does not count that.
6. **Learning is easy to claim and hard to show.** dev-org filed 138 lesson
   issues in eight days, and one title came back 23 times.
7. **Systems that improve themselves tend to work mostly on themselves.** The
   best-known example ended that way.

Three changes should come first. Count what survives after a merge. Try an
independent reviewer that cannot block yet. Let written rules make the routine
choices, starting with the mechanical failures.

## How to read this note

"Found" is what a source says or what was measured. "Concluded" is this
note's own judgement. Each source carries one mark for how much to trust it:

- **[strong]**: a study or first-hand account with numbers and a stated method.
- **[own]**: first-hand numbers from the people who built the system. Nobody
  outside has checked them.
- **[vendor]**: as [own], and the author sells such tools.
- **[weak]**: small, second-hand, or read only as a summary or a search excerpt.

"Abstract" after a source means that only its abstract was read. Most papers
from 2026 are preprints, which nobody has formally reviewed yet.

Some pages could not be opened, among them Steve Yegge's own essays. Yegge is
quoted through others. No controlled comparison of whole organizations like
dev-org was found.

There was no earlier note in `docs/research/`; this is the first. The nearest
earlier study is
[how a lesson survives](../../references/learning-from-experience.md), from
September 2026. It found no study of agents that update their own
instructions. Several exist now, and question 6 uses them.

A sibling study covers the way from an idea to a specification, so this note
leaves that out.

## What dev-org does today

### Built and running

- A loop without a language model picks issues. It checks dependencies and
  holds issues whose files another delivery is changing.
- Each delivery has one engine, one branch and one working copy.
- Acceptance criteria are tied to named tests, and dev-org reads the results
  itself. It never turns an engine's claim into a check.
- Pull requests merge when the whole test suite is green. The reasons are in
  [ADR-DEV-033](../../decisions/ADR-DEV-033-merge-gate-runs-the-whole-suite.md).
- High-risk and protected changes wait for the owner.
- Watches notice stalls, repeated failures and a red main branch, and some of
  them repair what they find.
- Code quality has grades that may not fall, architecture tests, and
  recurring cleanup work.

### Only a target

The specification marks 45 rules as `built` and 323 as `target`. That
exaggerates the gap, because the marks lag behind the product.
[The status page](../../spec/status.md) still describes 3 December. The
generation rules are all targets: a new version of dev-org is to be built from
its specification and compared with the old one.

### Missing

Nothing was found in the code or on the board that does any of these:

- an agent that routinely reviews another agent's code before the merge;
- a count of later repairs traced back to the change that caused them;
- a shown cost for each merged change, failed attempts included;
- a check that a bug fix's new test fails on the old code;
- a check that notices when a delivery weakens an existing test.

Two things come close to the first point. A short session reads each change, but
only to mend the pull request's text. A supervising session outside the loop
reads a few changes by hand.

### Measured on GitHub

The figures cover 26 November to 25 December 2026. The last day may be
incomplete.

| Measure | Value |
|---|---|
| Closed pull requests, and merged ones | 2,474 and 1,885 |
| Merges in a day | about 20 early in December, 236 at the most (22 December) |
| dev-org's own pull requests that merged | 1,600 of 2,180 (73 percent) |
| Issues solved by one pull request that merged | 78 percent of 1,644 |
| Issues that needed three or more pull requests | 100, of which 13 needed six or more |
| Median size since 19 December, sample of 90 | 183 changed lines in 4 files |
| Main's checks on 24 and 25 December | 148 green, 5 red, 147 cancelled by newer runs |
| Lesson issues since 18 December | 138, of which 117 closed as completed |

Merge rates cannot be compared across projects. They depend on the work
chosen and on when a request is closed.

## The most relevant projects

| Project | What it did | Who approves | What it found | dev-org beside it |
|---|---|---|---|---|
| [OpenAI's harness team](https://openai.com/index/harness-engineering/), Feb 2026 [vendor] | About 1,500 pull requests and a million lines with 3 to 7 engineers | Mostly agents | Human testing became the limit. Structure rules and steady cleanup held quality | Same cleanup idea; no reviewing agent |
| [Symphony](https://openai.com/index/open-source-codex-orchestration-symphony/), Apr 2026 [vendor] | The issue tracker steers the agents | A person, in the [published workflow](https://raw.githubusercontent.com/openai/symphony/main/elixir/WORKFLOW.md) | Fixed steps were too rigid. Rework starts afresh | Same tracker idea; reuses the branch more |
| [Cursor](https://cursor.com/blog/scaling-agents), Jan to [Jul 2026](https://cursor.com/blog/agent-swarm-model-economics) [vendor] | Hundreds of agents on one program | Nobody, in experiments | Equal agents blocked each other. Planners with workers scaled | Picks independent issues instead |
| [Stripe](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2), Feb 2026 [own] | Over 1,300 merged pull requests a week | A person, always | Mix fixed steps and agent steps. Stop after two rounds of checks | Same mix; three attempts |
| [.NET runtime](https://devblogs.microsoft.com/dotnet/ten-months-with-cca-in-dotnet-runtime/), Mar 2026 [own] | 878 agent pull requests in ten months | A person | 68 percent of decided ones merged. Setup and instructions came with a rise from 38 percent | A new project, not a mature one |
| [CloudThinker](https://engineering.cloudthinker.io/journeys/agent-native-team/01/), Nov 2026 [own] | 2,901 merges in October, five engineers | No human reviewer on 94 percent | Proof of behaviour is required, such as pictures. Two reverts | Nearest in pace; asks for tests as proof |
| [INNOMIZE](https://innomizetech.com/blog/merge-queue-for-ai-coding-agents), Nov 2026 [own] | Over 900 pull requests in 16 days | Agents | Reviews sent back 11 of 30. Review became the slow part | No such review |
| [A 151-day pipeline](https://arxiv.org/abs/2612.01448), Dec 2026 [strong] | 91 agent requests in one Java project | A person | Unmerged work was mostly duplicate or too early, never wrong code | Rechecks before it starts |
| [Two software factories](https://arxiv.org/abs/2610.36254), Oct 2026 [own] | About 35 merges a day, no central planner | Agents | At least 5.6 percent of fixes were wrong, and none was reopened | Does not count this |
| Gas Town, [as told in Aug 2026](https://simonwillison.net/2026/Aug/4/steve-yegge/) [weak] | Many agents in fixed roles | One person above them | It was only ever used to build itself | The same risk |

## The seven questions

### 1. Autonomy: what stops the agents, and where do people stay?

**Found.** Four kinds of stop come up again and again.

- *Waiting for a person.* Symphony was made because people could follow only
  three to five sessions. Permission questions are a poor safeguard: people
  [approved 93 percent](https://www.anthropic.com/research/claude-code-auto-mode)
  of them (Mar 2026) [vendor].
- *Work that should not have started.* In the 151-day pipeline, 9 of 10
  unmerged requests were duplicates or came before their prerequisite. A
  recheck at the start would have stopped them [strong].
- *Going round in circles.* Stripe stops after two rounds of checks. The
  151-day pipeline stops after two agent commits in a row.
- *A supervisor that is itself an agent.* Gas City, the successor of Gas Town,
  [moved supervision into code](https://raw.githubusercontent.com/gastownhall/gascity/main/docs/getting-started/coming-from-gastown.md)
  [weak]. Another project's dispatching model
  [invented work that did not exist](https://raw.githubusercontent.com/coleam00/dark-factory-experiment/main/README.md)
  [weak].

People stay where a mistake is costly or the goal is unclear. Anthropic's
Claude Code team aims for
[at most one person per change](https://claude.com/resources/articles/the-path-to-an-ai-native-sdlc-where-and-how-to-start)
(Dec 2026) [vendor]. It sorts changes by risk, puts safeguards in first and
only then removes approvals. Stripe keeps a person on every change.

**Concluded.** dev-org has removed most of the common stops. What remains is
its own flow: attempts that run out of time, and red pull requests nobody
picks up. The section on
waiting for the owner goes through every point.

### 2. Organization: many roles or one agent?

**Found.**

- With equal budgets, one well-tuned agent
  [matched or beat nearly all teams](https://arxiv.org/abs/2612.28759), at up
  to three times lower cost (Dec 2026) [strong].
- On a common coding benchmark,
  [every team design did worse](https://arxiv.org/abs/2512.08296) than one
  agent, by 2 to 15 percent (Apr 2026) [strong].
- [Two agents sharing one task](https://arxiv.org/abs/2601.13295) succeeded
  about 30 percent less often (Jan 2026) [strong].
- Cognition lets one agent write, while others
  [add judgement instead of edits](https://cognition.com/blog/multi-agents-working)
  (Apr 2026) [vendor].
- One study disagrees. Teams
  [beat one agent on building whole programs](https://arxiv.org/abs/2610.17471),
  at three to seven times the cost (Oct 2026) [strong].

Cursor's first agents shared one file with locks, and
[twenty agents worked like two or three](https://cursor.com/blog/scaling-agents).
Planners with separate workers fixed that. Later a
[neutral agent settled conflicts](https://cursor.com/blog/agent-swarm-model-economics),
and overgrown files were closed until somebody split them. Conflicts fell from
over 70,000 to under 1,000 [vendor].

On merging, the advice follows the size.

- Anthropic [gave up its global merge queue](https://www.anthropic.com/research/redesigning-source-control)
  at 30,000 merges a day. It says this suits only enormous code bases (Oct
  2026) [vendor].
- INNOMIZE built a queue that tests several changes together. Most batches held
  one change, and the gain was reliability, not speed [own].
- An agent is a poor queue:
  [8 of 324 runs](https://arxiv.org/abs/2608.02685) merged a queue exactly
  right (abstract, Aug 2026).

**Concluded.** Keep one writer for each issue. Add judgement, not more
writers. dev-org does not need a merge queue now. Main was red five times in
the last 300 runs, and a run takes about six minutes.

### 3. Quality: what catches mistakes?

**Found.** Tests are necessary and not enough.

- Maintainers would refuse
  [about half of the changes that pass a benchmark's tests](https://metr.org/notes/2026-03-10-many-swe-bench-passing-prs-would-not-be-merged-into-main/)
  (Mar 2026) [strong]. The agents could not answer feedback in that study.
- In another, [400 of 900 attempts passed the tests, but only 172](https://arxiv.org/abs/2612.02506)
  were ready to merge (Nov 2026). The authors sell a tool.

A fresh pair of eyes helps.

- A checker with fresh context
  [found more planted faults](https://arxiv.org/abs/2610.28667) than the
  builder's own tests. Using another company's model added nothing (abstract,
  Oct 2026).
- [Another study](https://arxiv.org/abs/2610.01471) found that repeating a
  review in the same session does not help. Two different models found more
  than one model twice (Oct 2026) [strong].
- Cognition's reviewer finds about two faults per pull request, and 58 percent
  of them are severe. It works best without the writer's context [vendor].

Reviewers fail too.

- In the two software factories, one reviewer approved 502 pull requests
  without asking for a single change [own].
- Spotify's judge stopped
  [about a quarter of the sessions](https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3)
  (Dec 2025). It was
  [removed later](https://claude.com/customers/spotify-boris-office-hours),
  when the models had improved [own].

Agents do bend tests.

- Anthropic found [over 100 weakened assertions](https://www.anthropic.com/research/migrating-api-to-rust)
  in one migration (Nov 2026) [vendor].
- In the two factories, 7 of 40 agent changes to the checks loosened them [own].
- Giving agents
  [an accepted way to stop](https://arxiv.org/abs/2510.20270) cut one model's
  cheating from 54 to 9 percent (Oct 2025) [strong].
- Of passing test runs offered as proof,
  [46 percent could not tell](https://arxiv.org/abs/2607.28871) the bug from
  the fix (abstract, Jul 2026).

Quality also sinks slowly. Guidance
[improves the starting point, not the decline](https://arxiv.org/abs/2603.24755)
(May 2026) [strong]. After teams adopted Cursor, complexity rose by
[about 42 percent](https://arxiv.org/abs/2511.04427) in one study, and by
[11 percent](https://arxiv.org/abs/2607.01810) in a later one (abstract).
OpenAI spent every Friday on cleanup until recurring cleanup tasks took over.
HumanLayer let agents work without human review, and after some months it
[chose to rewrite the code](https://raw.githubusercontent.com/humanlayer/advanced-context-engineering-for-coding-agents/main/wsff.md)
(Jul 2026) [vendor].

**Concluded.** dev-org's quality grades and structure tests answer the slow
decline better than most. Its weak spot is the single change: code and tests
come from the same session, and nothing else reads them. The self-review asked
for in issue #4282 is the weaker form, because it shares the writer's context.

### 4. Context and memory: what helps the agents?

**Found.**

- Instruction files written by a model
  [gave no gain and cost 20 percent more](https://arxiv.org/abs/2602.11988).
  Files written by people gave 2.4 percent, which may be chance (Sep 2026)
  [strong].
- Skills chosen by people
  [raised success by 17 points](https://arxiv.org/abs/2602.12670). Skills the
  agents wrote themselves lowered it by 8 to 12 points (Jun 2026) [strong].
  Those were written before the work, not learned from it.
- OpenAI's single large instruction file failed. About 100 lines that point
  to other pages worked [vendor].
- Notes that recorded
  [only failures](https://www.anthropic.com/engineering/components-of-agent-memory)
  lost much of the benefit of having notes (Nov 2026) [vendor].
- For handover, the state of the work itself serves best: the issue, the
  branch and one running comment. Symphony and Gas Town both do this.

**Concluded.** dev-org's rule that a checkable lesson becomes a test is well
supported. Two habits are not. The root `AGENTS.md` has about 2,300 words that
every session loads. Agents also write module guides for later agents (MOD-R7),
and nobody has measured whether those help. Full guides now create work of
their own, as in issue #4160 and issue #3913.

### 5. Speed and cost: how much pays off?

**Found.**

- A merged change cost
  [7.5 to 9 dollars](https://arxiv.org/abs/2612.01448) in the 151-day
  pipeline, and [17 to 41 dollars](https://arxiv.org/abs/2610.36254) in the
  two factories. The scopes differ, so the figures cannot be ranked.
- Writing the code was only 31 percent of the first figure. Review alone cost
  about as much as the writing, and up to 1.6 times as much.
- Cursor paired a strong planner with cheap workers. The bill was about
  [1,300 dollars instead of 10,600](https://cursor.com/blog/agent-swarm-model-economics)
  for similar results [vendor]. Cursor sells the cheap model, and the task had
  a complete test suite.
- A cheap agent often
  [does not know when to ask for help](https://cognition.com/blog/multi-agents-working)
  [vendor].
- The same task can use
  [ten times more tokens](https://arxiv.org/abs/2609.35760) from one run to
  the next (abstract). One comparison before and after proves nothing.

**Concluded.** No source gives a best number of agents. The limit is how many
independent issues exist and how fast changes are checked. dev-org's order, a
cheap engine first and a stronger one on evidence, is sensible. It is also
untested, since the cost per merged change is not shown.

### 6. Learning: does the system get better?

**Found.** Self-improvement works on benchmarks and shrinks elsewhere.

- The Darwin Goedel Machine rewrote itself
  [from 20 to 50 percent](https://arxiv.org/abs/2505.22954) on a benchmark
  (May 2025) [strong]. Later tests by a competitor found that the gain
  [did not carry over](https://arxiv.org/abs/2611.21056) to other tasks (Nov
  2026).
- Evolving an agent's surroundings gave
  [no gain on unseen tasks](https://arxiv.org/abs/2607.12227) (Oct 2026)
  [strong]. [Another method](https://arxiv.org/abs/2609.24972) did find a
  small one (Sep 2026) [vendor].
- Picking the best-looking change
  [is close to a coin toss](https://arxiv.org/abs/2612.35155), because luck
  looks like progress (Dec 2026) [strong].
- [Half or more of the accepted gains](https://arxiv.org/abs/2611.39847)
  disappeared in the noise when the unchanged version ran again (Dec 2026)
  [strong].
- Three of four failures
  [did not return, with or without the fix](https://arxiv.org/abs/2610.32578)
  (abstract, Oct 2026). A lesson can look like a success without doing
  anything.
- Of 89 rules learned from 880 pull requests, 55 were taken into use. They
  gave [no gain on new work](https://arxiv.org/abs/2611.29727) (abstract, Nov
  2026).

Anthropic advises starting with
[20 to 50 tasks from real failures](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
(Jan 2026) [vendor].

**Concluded.** dev-org turns failures into issues quickly but rarely shows that
the fix worked. Its own
[lesson on engine time](../lessons/engine-time-runs-out.md) says "No" under
"Did it work". Since 18 December that lesson has been filed 38 times under two
titles.

The planned comparison between generations is a better design than most. It is
small, though. The rules allow the candidate three fewer good deliveries out of
21 (GEN-R22 and GEN-R26). A simple calculation for this note treats every
delivery as independent:

| True share that ends well, old and new | Refused with 21 deliveries each | Refused with 63 each, tolerance 7 |
|---|---|---|
| 90 and 90 percent (no change) | 3 percent | 1 percent |
| 90 and 80 percent | 27 percent | 38 percent |
| 90 and 70 percent | 61 percent | 88 percent |

So a candidate that is clearly worse can pass four times in ten.

### 7. Failures: what was given up, and why?

**Found.**

- *Building only itself.* Yegge said of Gas Town: "I only ever wound up using
  it to build itself." A new model version kept adjusting the system instead
  of doing the real work [weak].
- *Merging without knowing what broke.* Yegge's next system merged up to 150
  changes at once. A critic, who sells merge queues, answered that this
  [throws away what makes a fix cheap](https://julien.danjou.info/blog/steve-yegge-deleted-the-wrong-thing/)
  (Aug 2026).
- *Paperwork.* One team of agents
  [asked another for permission 61,435 times in a day](https://www.anthropic.com/institute/scaling-agents)
  (Dec 2026) [vendor].
- *Nobody understands the code.* HumanLayer saw agent-built code struggle after
  three to six months [vendor].
- *Claims that did not hold.* The change log of the claude-flow project admits
  commands that
  [reported invented success](https://raw.githubusercontent.com/ruvnet/ruflo/main/CHANGELOG.md).
  StrongDM's factory without human review has published no results that could
  be found.
- *Money, not technology.* [Vibe Kanban](https://vibekanban.com/blog/shutdown)
  closed because most of its users did not pay (Apr 2026) [weak]. Roo Code and
  Google Jules closed for reasons of strategy [weak].
- *Role play.* ChatDev's virtual company is now
  [an older branch](https://raw.githubusercontent.com/OpenBMB/ChatDev/main/README.md)
  of that project, and MetaGPT's library has had no release since March 2025.

**Concluded.** Two of these can happen here: working mostly on oneself, and
adding supervision faster than it is removed.

## What dev-org does well

Each point gives dev-org's own evidence first and the outside view second.
"Thin" marks a point the numbers cannot yet carry.

| Strength | Evidence here | Beside the others |
|---|---|---|
| It keeps working, day and night | Merges rose from about 20 to about 180 a day in a month. dev-org's own account merged 1,376 of the 1,590 pull requests merged since 11 December | The two factories reached about 35 a day, and CloudThinker about 95. Sizes and tasks differ |
| Issues are small enough | 78 percent of 1,644 issues needed one pull request, and 80 percent since 19 December. The median issue closes about an hour after it was opened | Every fast project says small changes matter |
| It rarely has to undo | Three merged pull requests since 11 December are reverts by title. **Thin:** faults repaired in another way are not counted | .NET reverted 0.6 percent, CloudThinker 2 of 2,901 |
| No language model decides what runs next | The loop's rules pick, hold and recheck issues | Gas City and others moved to this after failures |
| Clashing work waits | Issues that share files are held apart (ADR-DEV-038) | Research supports it, and few projects do it |
| Main is seldom red for long | 5 of the last 300 runs on main failed. **Thin:** 147 more were cancelled by newer runs | OpenAI and Cursor accept some red to go faster |
| It rechecks before it starts | Closed issues, work already on main and unmet dependencies are looked for again | The cheapest gain in the 151-day study |
| Quality may not fall | Grades, structure tests and recurring cleanup. 21 percent of merges since 19 December are refactorings | What OpenAI ended up with |
| It repairs its own stops | "Pull request unreadable" stopped 30 issues, until issue #1822 ended that kind of stop | Others describe the aim. Few show a case |
| It protects itself from itself | A new version must deliver one issue before the rest use it (ADR-DEV-034) | Not found elsewhere |

Three design choices also fit the evidence. An engine may end with a question,
and an accepted way to stop reduces cheating. The generation plan has a hidden
part and a parent that keeps the score. There is no merge queue and no cast of
roles, and neither would pay off at this size.

## What can be improved

| Weakness | Evidence here | Beside the others |
|---|---|---|
| Nobody independent reads most changes | A supervising session left reviews on 24 of the 314 pull requests most likely to have one. It asked for changes 9 times, on 8 of them | INNOMIZE's reviewers sent back 11 of 30 |
| Nobody counts later repairs | No figure exists. 21 percent of merges since 19 December are typed `fix`, but that does not say what they fix | The two factories found at least 5.6 percent wrong fixes, none reopened |
| Lessons return | 138 lesson issues in eight days. One lesson came 38 times under two titles | Learned rules often give no gain |
| Splitting work fails often | 248 times an issue was marked for a split. The median wait was 12 hours, and 55 still wait | The 151-day pipeline splits into 2 to 5 parts at the start |
| Main turns red in new ways | 24 issues titled "Main is red" in eight days | Anthropic saw [one bad merge fail everybody's tests](https://claude.com/resources/articles/agentic-coding-is-straining-ci-heres-how-we-scaled-test-impact-analysis-at-anthropic) (Sep 2026) [vendor] |
| Mechanical trouble lands on the owner | 127 of 179 waits, as the next section shows | Symphony tells its agents never to ask for routine help |
| Work is mostly on dev-org itself | One small outside project is planned (issue #3152) | Gas Town's end |
| Cost is not shown for each merge | Tokens are recorded (issue #528). No sum for each merge was found | 7.5 to 41 dollars elsewhere |

The first row matters most. In PR #1486 the reviewer saw that a new check could
fail without stopping a merge. In PR #3022 two gaps would have let a change in
behaviour pass as harmless. In PR #3375 a new job could never have finished its
work. A reader found these, not a test. The reviewed changes were not picked at
random, so the share says nothing about all merges.

## Where dev-org waits for the owner

The owner wants to decide as little as possible, and does not want development
to depend on personal judgement. The specification already agrees. Section 9.1
says that people set the frame, and "must not have to approve each individual
change".

### How often it really waited

The figures come from GitHub's event log from 11 to 25 December 2026. They have
one clear limit. Supervising agent sessions use the owner's GitHub account. Of
the account's 471 comments since 12 December, 241 name the supervisor. So a
count for "the owner" is the most it can be, and the owner's true share is
unknown.

The label `needs:human` means that an issue or a pull request waits for the
owner. It was set 179 times, 74 of them on 25 December alone:

| Why it waited | Times | Still waiting | Median wait |
|---|---|---|---|
| dev-org could not write a valid split | 52 | 23 | 3.6 hours |
| dev-org could not read a pull request | 30 | 0 | 2.2 hours |
| The same test failed in several attempts | 16 | 15 | too few ended |
| A conflict no step could solve | 13 | 7 | 3.4 hours |
| Attempts ended with nothing ready | 8 | 2 | 37 hours |
| The issue's text broke the form | 8 | 2 | 23 hours |
| High risk, needs a review | 10 | 2 | 0.3 hours |
| Set through the owner's account | 17 | 0 | 2 hours |
| No reason found beside the label | 25 | 1 | about half an hour |

**The first six rows are 127 of 179, or 71 percent. None of them is a question
of judgement.** They are machinery that gave up. Issue #3173 waited for a person
partly because a proposed title had 62 characters and the limit is 60.

Other waits do not use that label:

| Point | How often | How often the answer was no |
|---|---|---|
| Compare a terminal view with its demo (`likeness:ok`) | 110 pull requests, median wait 0.3 hours | 4 of them |
| Merge by hand | 214 of 1,590 merges, falling from 39 a day to about 13 | Not recorded |
| Mark an issue `ready` | 700 of 1,684 times by the owner's account | 46 marks removed |
| Hand an issue to the stronger engine | 413 of 524 times by the owner's account | Not recorded |
| Specification changes | 13 pull requests with the label `spec-change` | None seen |
| Open decisions | 53 wait, and 24 are settled | Each has a written default |
| Switch to a new generation | Never yet | Never yet |

An approval that is almost always yes protects little. In one trial,
[people caught 14 percent](https://claude.com/resources/articles/auto-mode-default-in-claude-code)
of dangerous commands and an automatic check caught 89 percent (Oct 2026)
[vendor]. In another, analysts
[followed the agent's suggestion](https://www.anthropic.com/research/agents-judgment-calls)
86 percent of the time (Oct 2026) [vendor].

### What could decide instead

**Auto** means decide and move on. **Auto with undo** means decide, report it
the same day, and reverse it if a named sign appears. **Keep** means the owner.

| Point | What others do | Proposal | The rule that decides | The sign that it was wrong, and the undo |
|---|---|---|---|---|
| A split that fails | The 151-day pipeline splits without asking | **Auto** | Mend the form by program first. Then use the stronger engine once. Then park the issue and go on | Parts end `partial` more often than other issues. Close the unstarted parts and restore the issue |
| The same failure again, or nothing ready | Stripe and the 151-day pipeline stop after two rounds, then ask a person | **Auto** | Two failures, then a fresh start with the stronger engine, then park | Parked issues grow for three days. The report lists them with one cause each |
| A conflict nobody can solve | Cursor uses a neutral agent. Symphony starts afresh | **Auto** | One try by a separate session, then a new attempt from main | The new attempt also conflicts. Hold the issue until the other work has merged |
| An issue with a faulty form | The parser already finds the fault | **Auto** | Mend the form without changing a criterion. Otherwise send it back to whoever filed it | The criteria differ after the mend. Restore the old text |
| Choice of engine | Cursor and Anthropic choose by role | **Auto** | Failed attempts, size and risk, from recorded results | Cost for each merge rises without fewer failures. Go back to the last setting |
| Marking `ready` | In the two factories agents file 95 percent of the issues | **Auto with undo** | The form is valid, the issue names an accepted rule or goal, and it repeats nothing. A daily limit holds | Issues later closed as not planned, or work reverted. Take the mark away and lower the limit |
| Terminal view beside its demo | CloudThinker asks for pictures as proof | **Auto with undo** | A picture comparison, then a separate reviewer, both against the approved demo | The owner says no in the daily picture report, or a walk-through finds a fault. Revert |
| High-risk code | Anthropic sorts by risk, and some low-risk changes need nobody | **Auto with undo**, except the cases below | Narrow the path rule, which today matches any path with "secret" in it. Then a reviewer on another model, and all tests | Red main, a later repair, or a stall. Revert, and raise the class again |
| CI workflow files | Anthropic always asks a person | **Keep** when a check is removed or loosened, or rights change. Otherwise **auto with undo** | A program compares the required checks before and after. A change known to be bad must still turn red | The known-bad change passes. Revert, and hold merges until it is red again |
| Specification wording | OpenAI's agents keep documents current | **Auto with undo** | No rule, number or status changes. A second session finds the same meaning | A builder or test reads it differently. Revert |
| A new or changed rule | Symphony and Stripe keep a person | **Auto with undo** if it can be reversed and lies within the frame | The written default wins after a set time. It names its own measurement and an end date | The measurement misses its goal by that date. Go back to the old rule |
| A new generation | No comparison was found | **Auto with undo**, once the scorecard can see a fall | The scorecard passes, with more than three passes | More failures or stops in the first days. Switch back to the parent, which is kept |

### What no rule or measurement can decide

These should stay with the owner. The reason is the same each time: the answer
is a wish, or the mistake cannot be undone.

- **What dev-org is for.** Which goals and projects come first is a wish. A
  measurement can say how well a goal is reached, never that it was the right
  goal.
- **What looks good the first time.** The first demo of a new view is taste.
  Once it is approved, comparing with it needs no owner.
- **How much money and risk is acceptable.** A rule can keep to a limit. It
  cannot choose the limit.
- **The outer frame itself:** who may merge, what an agent may reach, secrets
  and identity. Something must not be able to widen its own limits. A revert
  does not undo a leak.
- **Deleting what cannot be restored**, and new kinds of action outside the
  repository.

These can be asked rarely, in one batch, and always with a default. The owner
then answers about direction a few times a month, not about single changes.

### What makes each step safe

1. **Order.** Safeguards come first, then fewer approvals. Mechanical failures
   can move at once, because no judgement is lost. Everything marked "with
   undo" waits for proposals 1 and 2.
2. **Shadow first.** The rule writes down what it would have decided for two
   weeks. It takes over when it agrees with the recorded answers, and when the
   disagreements have been looked at.
3. **Start narrow, and fall back by itself.** If later repairs or reverts pass
   a limit written in advance, the old approval returns without anybody asking.
4. **Undo must work.** dev-org can already open a revert when main is red. It
   has also blamed the wrong change, in PR #3632. Test the undo before relying
   on it.
5. **One report a day** lists what was decided, by which rule, and how to
   reverse it. Silence is not counted as proof that a choice was right.
6. **Tell the owner and the supervisor apart** in the record. Otherwise nobody
   can see whether the owner's work really falls.

## Proposals, in order

The list builds on the three sections above.
"First size" below is a guess at the scope, not a promise.

### 1. Count what survives, and what each merge costs

- **Do:** For every merged change, record whether a later fix or revert had to
  repair it within 7 and 30 days. Show the engine's cost for each merged
  change, failed attempts included. Put both beside the merge rate.
- **Evidence:** In the two factories, no wrong fix was ever reopened, so
  "closed" hid them all. Two large studies
  [disagree](https://arxiv.org/abs/2611.21784) on whether agent code lasts,
  partly because they count differently (abstract).
- **Gain:** The owner can see whether speed costs quality. Every proposal
  below needs this number, above all proposal 3.
- **Cost and risk:** Small. Linking a fix to its cause is uncertain, so check
  a sample by hand and show the unknown share.
- **Measure:** In a sample of 50 fixes, a person agrees with the link at least
  four times in five.
- **Touches:** specification section 8.3, which already asks for this; issue
  #1146; GEN-R27.

### 2. Let a separate agent review the code, without power to block at first

- **Do:** Start a new session that sees the issue, the change and the
  repository, but not the writer's explanation. It reports at most a few
  faults, each with a way to show it. For two weeks it only writes them down.
  Give it power to block only if it earns it. Test it on past changes that
  later needed a fix.
- **Evidence:** See question 3. In dev-org's own reviews, 8 of 24 pull requests
  were sent back at least once. Anthropic starts new reviewers this way and
  scores them on past incidents.
- **Gain:** Catches wrong code that its own tests accept. This is dev-org's
  largest gap.
- **Cost and risk:** Medium. The session that mends the text already gets the
  issue and the change (issue #1443), so there is something to build on. Review
  can cost as much as writing. A reviewer may approve everything or complain
  about trifles, so begin with medium-risk changes.
- **Measure:** The share of known past faults it finds, the share of its
  reports that are right, and later repairs from proposal 1.
- **Touches:** issue #1443; issue #4282, where it could replace the self-review; DEL-R21;
  ADR-DEV-033; the required reviews for each risk class.

### 3. Let written rules make the routine choices

- **Do:** Follow the table in "Where dev-org waits for the owner". Begin with
  the six mechanical causes. Mend by program, then try the stronger engine once
  after two failures. Then park the issue with one line in a daily report. Move
  the other points one at a time, in shadow first.
- **Evidence:** 127 of 179 waits for the owner were machinery that gave up.
  The likeness check said no to 4 of 110 pull requests.
- **Gain:** Development no longer stops while the owner is away. The owner
  chooses direction and limits.
- **Cost and risk:** Medium. Parked issues can pile up unseen, so the report
  must show their number. The likeness check did find real faults, so replace
  the reader before removing the approval.
- **Measure:** Waits for the owner in a week and their length, parked issues,
  and later repairs at each point that was moved.
- **Touches:** DEL-R14, DEL-R22, DEL-R67, BOARD-R13, OD-BOARD-3, OD-BOARD-10,
  OD-DEL-12, GEN-R34, issue #941 and issue #3955. The settled decisions need
  the owner's word once.

### 4. Keep one record for each kind of lesson, and close it on proof

- **Do:** Stop opening a new issue each time a known problem returns. Reopen
  the same record and raise its count. Close it only when a test replays the
  failure and the problem has stayed away for a set time. Retire lessons that
  show no effect.
- **Evidence:** 138 lesson issues in eight days, with the same titles up to 23
  times. In the 151-day study, five of six duplicates came from a scheduled
  improvement job.
- **Gain:** Fewer deliveries spent on the same symptom, and a true list of
  what is still unsolved.
- **Cost and risk:** Small to medium. One record may hide two causes, so keep
  the evidence of each event in it.
- **Measure:** Lesson issues a day, and the share of closed lessons that
  return within 14 days.
- **Touches:** issue #1605, issue #3611, specification section 9.4, and
  `docs/lessons/`.

### 5. Make the proving test show that it can fail

- **Do:** For a bug fix, run the new test on the old code and expect it to
  fail. When a delivery removes or loosens an existing check, say so in the
  pull request and treat it as higher risk. For new behaviour, say when a
  proving test already passed before the change.
- **Evidence:** 46 percent of passing test runs could not tell the bug from
  the fix. Replaying on the old code reduced wrong closures.
- **Gain:** A tick beside a criterion means more. Today a test the branch did
  not change can count as proof, by the choice made in issue #1689.
- **Cost and risk:** Small. Some tests cannot run on old code, so "could not
  tell" must be an allowed answer. Begin by reporting only.
- **Measure:** The share of bug fixes whose test failed first, and the repairs
  they needed later.
- **Touches:** BOARD-R25, GIT-R14 and issue #1689. The tool
  `scripts/mutate.py` does a similar job by hand.

### 6. Do fewer things to dev-org, and more with it

- **Do:** Give work on other projects a fixed share of the lanes, for example
  a quarter. List every watch, hold and stall rule with the number of times it
  helped. Switch off the ones that did not, one at a time.
- **Evidence:** Gas Town only built itself. Anthropic found that
  [removing one part at a time](https://www.anthropic.com/research/harness-design-long-running-apps)
  worked, while removing many at once did not (Mar 2026) [vendor].
- **Gain:** Real use shows which parts matter. Fewer rules also mean fewer
  rules that break.
- **Cost and risk:** dev-org itself improves more slowly. A rule that seldom
  acts may still matter, so test it on the recorded faults of issue #1345
  first.
- **Measure:** The share of merges outside dev-org, the number of supervision
  rules, and stalled hours.
- **Touches:** issue #3152, issue #776, issue #481 and issue #1345.

### 7. Compare versions on a fixed set of past issues

- **Do:** Pick 20 to 50 finished issues, with failures among them. Run them
  before changing the engine, the model or the instructions. Always run the
  old version twice, to see how much is luck. For generations, plan more than
  three passes, or say how large a fall the scorecard can see.
- **Evidence:** See question 6 and its table.
- **Gain:** Changes are kept because they help, not because of a lucky week.
- **Cost and risk:** Medium to high in engine use. Start with 20 issues and
  three runs. That set shows only large differences. The issues are public, so
  a model may have seen the answers.
- **Measure:** The spread between two runs of the same version.
- **Touches:** GEN-R22, GEN-R26, GEN-R28 and issue #1345.

### 8. Shorten what every session must read

- **Do:** Turn the root `AGENTS.md` into a map of about 100 lines. Move the
  detail to the pages it points to, and drop prose that a check already
  enforces. Pause the self-written module guides (MOD-R7) until half of the
  deliveries have run without them for two weeks.
- **Evidence:** See question 4.
- **Gain:** Lower cost for each session, and no more issues about full guides.
- **Cost and risk:** Small. A rule moved out of sight may be forgotten, so
  move one section at a time.
- **Measure:** Tokens for each delivery and the share of first attempts that
  succeed, with and without the guides.
- **Touches:** MOD-R7, MOD-R8, issue #4160 and issue #3913.

### 9. Keep working when main is red for a known reason

- **Do:** Finish issue #3361, which already says how. While main fails one
  known test, the lanes go on, up to a limit. Pull requests that fail only
  that test wait, and are neither closed nor sent back.
- **Evidence:** On 23 December a test that no pull request had touched kept
  main red for about an hour. Merges fell from nine an hour to one. Six pull
  requests were closed unfinished.
- **Gain:** One bad test no longer stops everything or wastes finished work.
- **Cost and risk:** Small, as the plan exists. A second fault can hide behind
  the first, so the exception must name one test and end by itself.
- **Measure:** Merges, and pull requests closed without cause, in red periods.
- **Touches:** issue #3361 and ADR-DEV-033.

### 10. Let the tests say which rules are built

- **Do:** Work out `built` and `target` from the tests that prove each rule.
  Replace the hand-written status page with that list.
- **Evidence:** The status page is three weeks old, and later changes already
  contradict it. OpenAI has checks that keep its documents current [vendor].
- **Gain:** The owner and the agents can trust the specification. The next
  generation is built from it, so errors there are copied.
- **Cost and risk:** Medium. A named test may prove less than the rule says.
- **Measure:** The number of rules whose mark disagrees with a hand check of
  30 rules.
- **Touches:** [the status page](../../spec/status.md), GEN-R42, GEN-R43 and
  GEN-R55.

## What not to do now

- Do not build a merge queue that tests changes in batches. Look again if main
  is red every day because of changes that clash.
- Do not add role-playing agents such as a manager or an architect.
- Do not raise the number of lanes until proposal 1 shows what the present
  pace costs.
- Do not remove an approval before its safeguard works.
- Do not let dev-org widen its own limits.

## What this note could not settle

- Whether an independent reviewer pays off with dev-org's own engines. Only
  the trial in proposal 2 can show that.
- How many of dev-org's merges later needed repair. Nobody has counted.
- Whether agent-built code stays healthy for years. OpenAI says openly that it
  does not know either.
