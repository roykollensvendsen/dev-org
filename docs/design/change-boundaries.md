# Where the boundaries between modules should go, read from the history

Many agents change dev-org at the same time. They work side by side only when
each change stays inside one part of the code, and when two changes at once
rarely need the same file. This note reads the whole Git history to see how
well the present boundaries do that, and which ones to move. It changes no
code. The board, not this note, orders any work that follows.

A *module* here is what `dev-org quality` measures: a folder or file at the
top of `src/dev_org`, or one inside `core/` or `commands/`. A *pull request*
(PR) is one reviewed change that was merged.

## Summary

- **The module boundaries are mostly sound.** A merged pull request touches
  2.35 modules on average, and 2.18 in the last week. Every boundary move
  tried here, all together, would have saved about 0.1 module per change.
- **The collisions come from a few shared files, not from the module map.** In
  the last week 409 pairs of pull requests that were open at once shared a
  file. Two printed pages and `src/dev_org/commands/work.py` were the only
  shared files in about half of them.
- **Splitting one shared file has worked before.** Overlaps on
  `src/dev_org/service.py` fell from 109 pairs to 13 once its jobs moved out.
  Overlaps on `CHANGELOG.md` fell from 248 to none once only a release wrote it.
- **The three changes to make first:** build the loop outside the work
  command, stop storing printed pages in every change, and stop keeping lists
  by hand that the files themselves can give.
- **There are enough modules.** Of 363 modules, 120 have under 100 lines, and
  171 were touched by at most two pull requests ever. More small pieces would
  cost more than they give.

## Method

Read on main at commit `0a08d594`, 25 December 2026: 3794 commits since 26
November, and all 2405 pull requests from GitHub.

**What one change is.** Main is merged by rebase, so one pull request can
leave several commits. GitHub names the last commit of each merged pull
request. The commits after the one before it, up to that commit, are the
change. For 120 pull requests drawn at random, GitHub's own commit count
agreed every time. This grouping matters more than any other choice:

| Counted by | Changes to product code | Mean modules | One module | Four or more |
|---|---|---|---|---|
| Commit | 1968 | 1.82 | 58.4 % | 8.9 % |
| Pull request | 1353 | 2.35 | 43.2 % | 18.6 % |
| Issue | 1380 | 2.34 | 43.7 % | 18.2 % |

The commit row confirms the first rough count (1969 commits, 58 %, 9 %,
1.84). But it makes the boundaries look better than they are, since a pull
request often puts each module in a commit of its own.

**What was left out or kept apart.**

- Renames are followed backwards, so a file's old changes count under its name today.
- A pure rename is no change. The two pull requests with more than 25 product files are left out of the ties.
- Tests, including those inside `src/dev_org/tui/tests/`, and documents are kept apart from product code.
- One variant keeps only behaviour changes: features, fixes and speed work, with no refactoring or formatting. Moving code from A to B always ties A to B, so this variant is the one to trust. It holds 868 changes.
- Another variant halves the weight of a change for every seven days of age.

**How a tie is measured.** *Support* is how many changes touched both.
*Confidence* is the share of one side's changes that also touched the other,
given both ways. *Lift* compares with chance: 1 means the two meet as often as
two unrelated modules would. A tie below is called strong when a pair has
support 4 or more, lift 1.5 or more, and confidence 0.25 or more one way.

**What the numbers cannot show.**

- Four weeks is a short history, and 62 % of the changes to product code are from the last week. Any tie under ten changes is weak evidence.
- Git does not follow code that is cut out of one file into another. As a check, `git blame` with copy detection was run on all 797 product files. It gives much the same strongest pairs.
- The loop refuses to start an issue whose expected files a running delivery holds. So the overlaps counted here are what is left after that queue, not the full demand for a file.
- Sharing a file is not the same as clashing in it; see below.

## How the boundaries have done

| Week before 25 December | PRs with product code | Mean modules |
|---|---|---|
| Fourth | 120 | 2.19 |
| Third | 76 | 3.63 |
| Second | 311 | 2.59 |
| Last | 835 | 2.18 |

The third week is before the large files were split. The split helped, and
the gain has held while the pace rose elevenfold.

### Changed together against imported

Among the 63 modules with at least five behaviour changes:

| | Import between them | No import between them |
|---|---|---|
| **Strong tie** | 23 pairs: look at whether it is one module | 33 pairs: look for a hidden coupling |
| **No strong tie** | 162 pairs: a stable, sound boundary | 1735 pairs: nothing to do |

So 88 % of the imports between these modules cross a boundary that holds. Of
the 33 pairs with no import, 17 are joined through one module between them,
such as a front door or a wiring module. The import is there, one step away.
Another 11 share only a caller. Five have neither, and they are where a hidden
agreement is most likely.

### The strongest ties

Counted over all pull requests, with how many are from the last week.

| Pair | Together | Confidence, each way | Lift | Last week | Why they change together |
|---|---|---|---|---|---|
| `cli`, `completion` | 49 | 0.50, 0.65 | 9.0 | 3 | A new command is entered in tables in both files |
| `commands.work`, `core.board_loop` | 27 | 0.21, 0.31 | 3.3 | 11 | A new loop step is added in one and wired in the other |
| `agents`, `core.delivery` | 28 | 0.16, 0.15 | 1.2 | 8 | Chance: both change often |
| `core.merge`, `gateway` | 19 | 0.32, 0.14 | 3.1 | 5 | A contract and the adapter that fulfils it |
| `commands.quality`, `core.quality` | 17 | 0.68, 0.22 | 11.9 | 17 | A new measure and the line that prints it |
| `commands.work`, `loop_wiring` | 17 | 0.13, 0.38 | 4.0 | 17 | Two halves of one job: building the loop |
| `attempts`, `service` | 15 | 0.45, 0.10 | about 4 | 15 | Code still moving out of the service |
| `core.quality`, `tui` | 12 | 0.16, 0.12 | 2.1 | 12 | A measure and its view share one document |
| `core.limits`, `runtime` | 8 | 0.40, 0.42 | 28.4 | 4 | One rule on machine room, held in two layers |
| `commands.refill_wiring`, `core.backlog_refill` | 6 | 0.46, 0.55 | 56.7 | 4 | One feature, the refill, in three layers (few changes) |
| `core.main_watch`, `core.main_watch_step` | 5 | 0.62, 0.62 | 105.5 | 4 | One job in two files (few changes) |

The same picture, with the ties that call for work in solid lines and those
that are sound in dotted ones:

```mermaid
flowchart LR
  work["commands.work"] ---|27| loop["core.board_loop"]
  work ---|17| wiring["loop_wiring"]
  work ---|5| groom["core.idle_groom_round"]
  cli["cli"] ---|49| completion["completion"]
  watch["core.main_watch"] ---|5| step["core.main_watch_step"]
  merge["core.merge"] -.-|19| gateway["gateway"]
  quality["core.quality"] -.-|17| qcmd["commands.quality"]
  quality -.-|12| tui["tui"]
```

### What clusters of files say

Files were grouped by how they change together, with `networkx`. There were
64 runs: all or behaviour changes, with and without the weight on newer ones,
two ways to weigh a pair, and three methods (Louvain, label propagation and
greedy modularity). A group counts only if its files met in at least 80 % of
the runs. That left 34 groups of three files or more.

Only 3 of them lie inside one module, and 18 span four or more. *Modularity*,
from 0 to 1, says how well a grouping fits the changes. It is 0.63 to 0.69 for
the found groups, and 0.18 to 0.23 for the folders, when a change is weighed
by its size.

That does not mean the folders are wrong. dev-org is cut by *layer* (rule,
adapter, wiring, view), and a feature runs through the layers. The largest
groups are features: quality from the reader to the tab, the idle spell, and
the red pull request from GitHub to the loop. The layers buy other things: a
core that knows no adapter, and engines and boards that can be replaced. The
groups are useful in another way. They show which files *inside* a layer
belong together.

### Where changes that run at once collide

A pull request is counted as running from its first commit, or its opening if
that is earlier, until its merge. In the last week 1134 pull requests made
6459 pairs that ran at once.

| | Before the last week | Last week |
|---|---|---|
| Pairs that ran at once | 2721 | 6459 |
| Of them, sharing any file | 584 (21.5 %) | 409 (6.3 %) |
| Sharing `CHANGELOG.md` | 248 | 0 |
| Sharing `src/dev_org/service.py` | 109 | 13 |
| Sharing `src/dev_org/core/delivery/__init__.py` | 66 | 8 |
| Sharing `src/dev_org/cli.py`, `completion.py` or `commands/help.py` | 52 | 2 |
| Sharing `src/dev_org/commands/work.py` | 9 | 68 |
| Sharing a printed page (the module list or the layer diagram) | 14 | 176 |

The old collision points are nearly gone. Two new ones have taken their place.

**Most sharing is harmless.** Each shared file of the last week was replayed
to see whether the two edits touch the same lines. Of 512 cases, 362 were
clean and 76 clashed. For 74 the replay could not tell. The clashes fall in
57 pairs, with `commands/work.py` and the layer diagram first (6 pairs each),
then `src/dev_org/core/flow/AGENTS.md` (4). The module list is the opposite:
the most shared file of all, yet it clashed in only 2 pairs.

**Some clashes stop work.** Since 18 December dev-org has sent 53 pull requests
back to their engine over a conflict no step could solve. That is about 4 for
every 100 merged. In 13 of them the only files named were printed pages or
folder guides, where nobody had disagreed about anything.

**The queue pays too.** An issue waits while another delivery holds a file it
names. Of 1214 issues opened with expected files in the last week, 599 named a
file that another open issue also named. For 38 of them the only such file was
the page with the printed module list. For 24 it was
`tests/test_architecture.py`. Not all of them waited, since only a started
delivery holds its files.

## Tested against held-back weeks

**Do ties last?** Of 32 strong ties from before the last week whose modules
both stayed active, 16 were still tied in it. A tie seen once is a coin toss.

**Would merging by the numbers help?** The 15 strongest pairs from before the
last week were merged by rule, with nobody choosing. The last week would then
have touched 0.063 fewer modules per change, against 0.013 for random merges.
But 251 more pairs of pull requests would have met in the same module.
**Merging by numbers alone buys little and crowds the agents.**

**Would the chosen moves help?** These were picked after seeing the whole
history, so this is a check of size and not a blind test. The base is 835 pull
requests, 2.178 modules each, and 391 pairs that met in a module.

| Move | Modules per change | Pairs meeting in a module | PRs it touches |
|---|---|---|---|
| `work.py` and its wiring files into `loop_wiring` | -0.042 | +27 | 97 |
| Grooming files into one core folder | -0.018 | +1 | 24 |
| Files that watch main into one core folder | -0.011 | 0 | 8 |
| Command tables in one place | -0.004 | +1 | 15 |
| Split `agents` into engines, quality readers and grooming | +0.006 | -20 | 100 |
| Split the terminal view into top, stats and quality | +0.005 | -16 | 66 |
| Split the local checks out of `core.delivery` | +0.013 | -10 | 86 |
| Idle-spell files out of `core.flow` and `core.stall` | -0.001 | -6 | 28 |
| Red pull request files into one core folder | -0.024 | +49 | 82 |

The command tables show why age matters. Before the last week that move would
have saved 0.114 modules per change, the most of all. The last week it would
have saved 0.004, because few commands are added now.

**Would fixing shared files help?** This is where the gain is. Without the two
printed pages, the 409 sharing pairs become 263. Without `work.py` as well,
207. Without the folder guides too, 184. The page with the module list and
`work.py` led in the first four days of that week, and still led in the last
three.

## The changes, ranked

Ranked by expected gain for agents that work side by side, against cost.

### 1. Build the loop outside the work command, one file per step

- **Do:** Move the building of the loop from `src/dev_org/commands/work.py` to `src/dev_org/loop_wiring/`. Give each group of steps its own file there: watching, handing back, grooming, refilling and merging. The command keeps its arguments, its messages and its exit code.
- **Evidence:** 82 of 835 product changes in the last week edited this file, and they touched 4.2 modules on average. It was shared by 68 pairs, clashed in 6, and was named in 3 returned pull requests. The edits are mostly new steps in the functions that wire the loop.
- **Gain:** A new loop step adds or edits one small file, so two agents can add two steps at once.
- **Cost and risk:** Medium. The order of the steps matters, so it must stay in one short, tested list. Moving the file whole gives nothing: the collision moves with it. Several earlier changes moved single steps out this way, so the pattern is proven.
- **Touches:** Epic #3322 and issue #3324 (wiring kept in one place per program), and issue #3766 (no new wiring under the commands). PR #3725 and PR #3752 did the first two steps.

### 2. Let main draw the printed pages, not every change

- **Do:** Stop storing two printed copies in each delivery: the layer diagram and the module list in the module map. Let the loop's upkeep redraw them on main, as it already can for the diagram. A check on a pull request should test the rules, not whether a copy is fresh.
- **Evidence:** 167 of 1135 pull requests in the last week changed the page with the module list. For 146 of the 409 sharing pairs these two pages were the only shared file. The diagram was touched by only 12 pull requests, all on 25 December. Six pairs of them clashed, and 6 pull requests were sent back.
- **Gain:** The largest single drop in shared files. It also frees issues that wait only because both name the page.
- **Cost and risk:** Low. The pages are up to one upkeep round old. A reader who needs the present state runs `dev-org modules`. The rule from issue #2129, that a changed `module.toml` rewrites the list, must be withdrawn in the same change.
- **Touches:** Issue #4231 made a diagram clash repairable. PR #4216 (for issue #4211), still open, goes the other way: every delivery that changes imports would redraw the diagram. Settle this first.

### 3. Give each file's facts one home: the file

- **Do:** Drop the hand-kept list of files from each folder's `AGENTS.md`, since every file already opens with a sentence saying what it does. Print the list when an agent is briefed. In the same way, let a folder's `module.toml` name its layer, instead of the shared table in `src/dev_org/core/quality/profile.py`.
- **Evidence:** 188 of 1135 pull requests edited a folder guide in the last week. The guides were shared by 33 pairs and named in 9 of the 53 returned pull requests. The table of layers was edited by 42 pull requests in the same week.
- **Gain:** Two agents that add two files to one folder no longer meet. The guides also stay under their limit of 60 lines, which today blocks work of its own (issues #3913 and #4160).
- **Cost and risk:** Low to medium. A guide keeps its purpose, its order of events and its rules. Modules that are one file have no `module.toml`, so their layer stays in the table for now.
- **Touches:** PR #4306 (issue #4263) repairs such a clash after it happens; this removes the cause.

### 4. Make grooming one folder, with a written contract for its steps

- **Do:** First replace the hidden agreement. The work command hangs seven extra attributes on the function that proposes a groom, and the core looks them up by name with `getattr`. Make them fields of one typed object that the core defines. Then gather the grooming files, now flat in `core/`, in one folder.
- **Evidence:** `commands.work` and `core.idle_groom_round` changed together 5 times with no import between them and no module in between. The type checker is silenced on 6 lines there. The files formed one stable group with the loop's selection.
- **Gain:** A forgotten or misspelt step becomes a type error, not a step that silently never runs. In the test the folder saved 0.018 modules per change and crowded nobody.
- **Cost and risk:** Low. The contract has one real user and its tests, so it should be a plain data class and not a new port. Few changes stand behind the number.
- **Touches:** Issue #3858 gathers the engine side of the same feature in `agents`.

### 5. Finish the split of `agents`, and let the measure see it

- **Do:** Complete the planned folders for grooming, quality readers, ssh machines and Claude Code. Give each a `module.toml`, and count the folders inside `agents` as modules, as is done for `core`. Leave no file behind that only re-exports the old name.
- **Evidence:** Of 176 pull requests that touched `agents`, 97 % stayed within one of three parts: engines, quality readers or grooming. `agents` is the second busiest module.
- **Gain:** 20 fewer pairs met in one module in the last week.
- **Cost and risk:** Low. Two addresses for one thing would undo the gain. The plans keep the old names to spare the tests; set a date to remove them.
- **Touches:** Issues #3858, #3799, #4152 and #3722 already plan the moves. New here are the measure and the end of the old names.

### 6. Keep each architecture rule in its own test file

- **Do:** Split `tests/test_architecture.py` by rule. Remove lists that have become empty, such as the one of commands that import an adapter.
- **Evidence:** 49 issues in the last week named this file, and for 24 of them it was the only file another open issue also named. The separate list of commands was shared by 21 pairs, and clashed in 3.
- **Gain:** Two issues that add two rules can run at once.
- **Cost and risk:** Low. The helpers the rules share go in one file that seldom changes.
- **Touches:** Epic #3322, whose slices add most of the rules. The first rule moved out on 25 December.

### 7. Gather the files that watch main

- **Do:** Put `main_watch`, `main_watch_step`, `main_runs`, `main_mend` and `main_failures` from `core/` in one folder.
- **Evidence:** 5 of the 11 changes to `main_watch` or its step touched both. That is very few changes, but the files also tell one story.
- **Gain:** Small. An agent sees one job in one place.
- **Cost and risk:** Low. Do it when somebody next works there, not as a task of its own.
- **Touches:** No open issue found.

### 8. Describe each command once

- **Do:** Let each command file hold its own help line, options and handler. Build the tables of `cli`, `completion` and `commands/help.py` from them.
- **Evidence:** The strongest tie in the whole history, 49 changes. One new command needs five entries in two files besides its own. But only 3 of the 49 are from the last week.
- **Gain:** Small now. It was the largest before 18 December, and returns if commands are added again.
- **Cost and risk:** Medium. It touches every command, and starting the program must not get slower. Wait until several new commands are planned.
- **Touches:** No open issue found.

## What to leave alone

- **`core.merge` and `gateway`** change together 19 times because a contract has several adapters. That is what a contract is for. The boundary lets the tests and other boards stand in for GitHub.
- **`agents` and `core.delivery`** have the second highest count, 28, and a lift of 1.2. They meet by chance, since both are busy. The same holds for `core.delivery` and `gateway`.
- **`core.quality`, its command and its view.** A new measure must be counted, printed and drawn. Merging them would put the core and the screen in one module, and 17 more pairs would have met there.
- **The files for red and returned pull requests**, such as `core/ci_handback.py` and `core/review_retry.py`. One folder looks natural, but 49 more pairs would have met in it. The flat files let several agents work at once.
- **`service` and `attempts`.** The tie is code on its way out. It fades by itself.
- **The view and `core.delivery`.** Their changes already stay within one part 95 % and 93 % of the time. A split would tidy the map, not free the agents. `core.delivery` could later give up its local checks, a stable group of 9 files.
- **The idle spell**, spread over `core.flow` and `core.stall`. Nearly all of it was written in the last two days under epic #3611. There is no history to judge by yet. Look again when the epic closes.
- **Protected and low-traffic modules** such as `policy`. A small module that seldom changes costs nothing.
- **More front doors.** Of the 33 hidden ties, 17 only run through a module in between. A door that hands names on does not part two modules that change together. Issue #4060 found the same by another road.

## What to measure from now on

`dev-org quality` already has these:

| Measure | What it lacks |
|---|---|
| `change_coupling`: pairs in five or more of the same commits in 30 days | Counts commits, not pull requests; no lift; refactoring included |
| Groups by changes inside a module, in the count of extra jobs | Counts commits, as above |
| `modules_per_merged_delivery`: the median, this week and last | The median is 2 and hardly moves; it covers only deliveries in the trace |
| First red check run, and attempts per merged issue | Nothing for this purpose |
| Propagation cost: how far a change *could* spread by imports | Says nothing of how far changes *do* spread |

These would be new, in order of worth:

1. **Issues held by a file.** For each file, the issues and minutes that waited because a running delivery held it. The loop already records why it skips an issue. This is the real price of a bad boundary, and nobody sees it today.
2. **Conflicts sent back per 100 merges**, with the files named. It is about 4 now.
3. **Shared files among pull requests open at once**: the share of pairs, 6.3 % now, and the ten worst files. The groomer could draft a cleanup from the top one.
4. **Mean modules per merged pull request, and the share with four or more**: 2.18 and 15.9 % now. Both move when the median does not.
5. **Lift, a behaviour-only count, and counting by pull request** in `change_coupling`.

**Joining the grade.** Report the first four for two weeks before grading any
of them. Then grade the system on the second and the fourth, in the
`coupling` part beside propagation cost: one says how far a change could
spread, the other how far it did. Grade the system only, never one pull
request. A change that rightly crosses four modules must not be refused, or
agents will cut it in pieces to please the number. For the same reason none of
these should be a ratchet, a limit that may only improve.

## Appendix: the script to repeat the main numbers

The full analysis was a set of throwaway scripts. This short one repeats the
two that matter: modules per pull request, and shared files. It counts by
merge time, so its totals differ by about one percent from those above. It is
a proposal for measures 3 and 4, not product code. It needs a full clone, and
a JSON list of the repository's pull requests as GitHub's `pulls` endpoint
gives them, with every page joined.

```python
"""Modules per merged pull request, and the files that pull requests open at once share."""
import collections, datetime, itertools, json, statistics, subprocess, sys

def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout

def seconds(text):
    return datetime.datetime.fromisoformat(text).timestamp()

def module(path):
    parts = path.removeprefix("src/dev_org/").removesuffix(".py").split("/")
    return ".".join(parts[:2]) if parts[0] in ("core", "commands") and len(parts) > 1 else parts[0]

def product(path):
    return path.startswith("src/dev_org/") and path.endswith(".py") and "/tests/" not in path

pulls = {p["merge_commit_sha"]: p for p in json.load(open(sys.argv[1])) if p["merged_at"]}
since = seconds(sys.argv[2])
changes, files, started = [], set(), None
for block in git("log", "--reverse", "--name-only", "--format=@%H %at", "origin/main").split("@")[1:]:
    head, *names = block.split("\n")
    sha, at = head.split()
    files |= {name for name in names if name}
    started = min(started or int(at), int(at))
    if sha in pulls:  # the last commit of a pull request closes the group
        pull = pulls[sha]
        merged = seconds(pull["merged_at"])
        if merged >= since:
            changes.append((min(started, seconds(pull["created_at"])), merged, files))
        files, started = set(), None

touched = [len({module(f) for f in c[2] if product(f)}) for c in changes]
touched = [n for n in touched if n]
print("pull requests", len(changes), "with product code", len(touched))
print("modules each", round(statistics.mean(touched), 2), "four or more", sum(n > 3 for n in touched))
pairs = [a[2] & b[2] for a, b in itertools.combinations(changes, 2) if a[0] < b[1] and b[0] < a[1]]
print("open at once", len(pairs), "sharing a file", sum(bool(p) for p in pairs))
for path, count in collections.Counter(f for p in pairs for f in p).most_common(8):
    print(count, path)
```
