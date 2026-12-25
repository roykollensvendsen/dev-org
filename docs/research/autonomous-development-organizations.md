# What others learned about development organizations that run themselves

dev-org lets coding agents pick issues, write code, test it and merge it with
little human help. This note asks what other projects have found out about
doing that well. It compares their findings with dev-org and proposes at most
ten changes. It changes no code and no rule.

Researched on 25 December 2026. dev-org was read at commit `0a08d59`.

## Summary

1. **Checking is the bottleneck, not writing.** Almost every first-hand
   account says so. Whoever merges fast has strong automatic checks.
2. **A reviewer that did not write the code finds faults the writer missed.**
   dev-org has no such reviewer. A change below high risk merges on its tests
   alone.
3. **One writer per change, and many independent changes at once.** dev-org
   already works this way. Teams of role-playing agents did not pay off.
4. **Merge counts mislead.** They say nothing about what had to be repaired
   later. dev-org measures its merge rate well and its later repairs poorly.
5. **Learning is easy to claim and hard to show.** Lessons that agents write
   for themselves often give nothing. dev-org filed 138 lesson issues in eight
   days, and one title came back 23 times.
6. **Systems that improve themselves tend to work mostly on themselves.** The
   best-known example ended that way.

Three changes should come first. Count what survives after a merge. Try an
independent reviewer that cannot block yet. Keep one record for each kind of
lesson.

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

- an agent that reviews another agent's code before the merge (a short session
  does read each change, but only to mend the pull request's text);
- a count of later repairs traced back to the change that caused them;
- a shown cost for each merged change, failed attempts included;
- a check that a bug fix's new test fails on the old code;
- a check that notices when a delivery weakens an existing test.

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
picks up. The owner's time is best spent on goals, structure and high-risk
changes, not on reading ordinary ones.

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

## Where dev-org is ahead, or rightly different

- **No language model decides what runs next.** Others arrived there after
  failures.
- **Overlapping files wait.** Research on parallel agents supports this, and
  few projects do it.
- **It rechecks before starting.** Closed issues, work already on main and
  unmet dependencies are looked for again. This is the cheapest gain in the
  151-day study.
- **It runs only the affected tests locally and the whole suite before the
  merge.** INNOMIZE ended up with the same split.
- **Quality may not fall.** Grades, structure tests and recurring cleanup are
  what OpenAI ended up with.
- **A failure is diagnosed before a retry**, and an engine may end with a
  question. An accepted way to stop reduces cheating.
- **A new dev-org version proves itself on one delivery first**
  ([ADR-DEV-034](../../decisions/ADR-DEV-034-pinned-known-good-delivery.md)).
- **The generation plan has a hidden part and a parent that keeps the score.**
  No public project was found that does this for a whole system.
- **No merge queue and no cast of roles.** Both choices fit the evidence at
  this size.

## Proposals, in order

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
  below needs this number.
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
- **Evidence:** See question 3. Anthropic starts new reviewers this way and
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

### 3. Keep one record for each kind of lesson, and close it on proof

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

### 4. Make the proving test show that it can fail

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

### 5. Do fewer things to dev-org, and more with it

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

### 6. Compare versions on a fixed set of past issues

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

### 7. Shorten what every session must read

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

### 8. Keep working when main is red for a known reason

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

### 9. Change the approach after the second failed attempt

- **Do:** Lower the limit from three attempts to two. After that, start afresh
  with the stronger engine or split the issue. Do not repair the same branch a
  third time.
- **Evidence:** Stripe and the 151-day pipeline both stop at two. Symphony
  starts rework afresh.
- **Gain:** Limited, as only 100 of 1,644 issues needed three or more pull
  requests. Those hold lanes for a long time.
- **Cost and risk:** Small. The strong engine is used more, within its daily
  limit.
- **Measure:** Lane time and cost for issues that fail twice.
- **Touches:** DEL-R14, DEL-E12 and issue #941.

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
- Do not remove the owner from high-risk changes.

## What this note could not settle

- Whether an independent reviewer pays off with dev-org's own engines. Only
  the trial in proposal 2 can show that.
- How many of dev-org's merges later needed repair. Nobody has counted.
- Whether agent-built code stays healthy for years. OpenAI says openly that it
  does not know either.
