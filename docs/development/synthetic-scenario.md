# The synthetic scenario: a test project with known rig faults

To debug the rig quickly, a throwaway test project (today
`roykollensvendsen/dev-org-testprosjekt`) holds one issue per fault class the
rig met in December, each with the outcome a healthy rig reaches on it. After
a run, one command puts the project back to the start, so the next run begins
from the same backlog.

## The scenario file

[`example/scenario/scenario.toml`](../../example/scenario/scenario.toml) lists
the cases in the order they are filed. Each `[[case]]` has:

- `key`: a short name, unique in the file;
- `title`, `body` and `labels`: the issue as it is filed;
- `outcome`: `merged`, `split`, `refused`, `merged-after-retry` or `stopped`;
- `reason`: for a `refused` case, the fault the rig must name (in the words
  `issue-check` uses, for example `no list of files`).

A body may name an earlier case as `{issue:<key>}`; reset writes that case's
issue number there, so a `## Depends on` list points at the real issue.

## The prepared changes

The scripted engine is a stand-in for a real coding engine: it calls no model,
and delivers an issue in seconds by applying a change made beforehand. Each
prepared change is a branch in the test project itself, not in this
repository, named `solutions/<key>` and holding the finished work on top of
`main`. Reset leaves these branches alone.

Two lines in an issue's body steer the engine, each on a line of its own:

- `Solution: <key>` makes it apply the branch `solutions/<key>`. Every reset
  files the issues with new numbers, so the name must not depend on the
  number. The key holds small letters, digits and hyphens; anything else is
  refused. An issue without the line uses its number: issue 7 gets
  `solutions/7`.
- `Scripted: fail-first` makes it leave the first attempt undone and apply the
  change on the next one. `Scripted: error-first` makes the first attempt
  raise an engine error that reads as a rate limit and apply the change on the
  next one. `Scripted: never` makes every attempt fail with an engine error and
  changes nothing. `Scripted: red-first` makes the first attempt apply the
  branch `solutions/<key>-broken`, a change whose fault only a test run in CI
  finds, and a later attempt on the same branch leave the files exactly as
  `solutions/<key>` has them. `Scripted: uncommitted` makes every attempt
  leave the change of `solutions/<key>` in the working copy without a commit,
  as an engine that forgets to commit does; its report says it made no
  commit. dev-org's finishing step, the same one the OpenCode adapter uses,
  then commits the work under its fixed message (GIT-R8). Anything else on
  the line is refused, and the refusal names all five accepted modes.

Every case that expects `merged` or `merged-after-retry` names its own `key`
on a `Solution:` line, so the `plain` case needs the branch `solutions/plain`.
The `first-attempt-fails` case also carries `Scripted: fail-first`, and
`first-call-errors` carries `Scripted: error-first`. A new case that should merge
needs both the line and its branch in the test project; reset refuses to
start while such a branch is missing. The `never-succeeds` case carries
`Scripted: never` and no `Solution:` line: nothing is ever applied, so it needs no branch.
The `red-first` case carries `Scripted: red-first` and needs two branches,
`solutions/red-first` and `solutions/red-first-broken`; reset refuses to start
while either is missing.
The `uncommitted` case carries `Scripted: uncommitted` and needs the branch
`solutions/uncommitted`, made from
[`example/scenario/solutions/uncommitted.patch`](../../example/scenario/solutions/uncommitted.patch).
No delivery pushes it: whoever runs the scenario makes and pushes it once,
before the first reset that holds the case:

<!-- not run: it pushes a branch to the test project on GitHub -->
```
git switch -c solutions/uncommitted origin/main
git apply --index /path/to/dev-org/example/scenario/solutions/uncommitted.patch
git commit -m "Add a function that tells whether a number is even"
git push origin solutions/uncommitted
```

## The cases

| Case | Fault class | Expected outcome |
|------|-------------|------------------|
| `plain` | a plain slice | merged |
| `same-file-a`, `same-file-b` | two issues on one file | both merged |
| `chain-first`, `chain-second` | a dependency chain | merged, in order |
| `too-many-criteria` | six criteria in one slice | split |
| `missing-section` | no `## Expected files` | refused: no list of files |
| `missing-why` | no `## Why` | refused: does not say why |
| `missing-criteria` | no `## Acceptance criteria` | refused: no acceptance criteria |
| `missing-depends` | no `## Depends on` list | refused: no Depends on list |
| `section-twice` | one section stands twice | refused: a section stands twice |
| `long-title` | a 61-character title | merged (the long title is only a note) |
| `ci-only-test` | a test that only runs in CI | merged |
| `first-attempt-fails` | a first attempt that fails | merged after a retry |
| `first-call-errors` | a first engine call refused with a rate limit | merged after a retry |
| `red-first` | a first pull request that passes on the machine and fails in CI | merged after a retry |
| `uncommitted` | an engine that finishes the change but never commits it | merged |
| `never-succeeds` | an issue that can never be delivered | stopped |

## Resetting the test project

<!-- not run: it closes everything open in the test project on GitHub -->
```
dev-org scenario reset --repo roykollensvendsen/dev-org-testprosjekt \
  --file example/scenario/scenario.toml
```

Reset first checks that the test project holds the branch `solutions/<key>`
of every case that expects `merged` or `merged-after-retry`. If any is
missing it changes nothing, names every missing branch and exits with 1.
`dev-org scenario run` begins with a reset, so it stops the same way.

Then reset, in this order:

1. closes every open pull request, without merging;
2. closes every open issue, as not planned;
3. deletes every branch whose name starts with `devorg/`;
4. creates any label the scenario uses that the project lacks;
5. files the scenario's issues again, and prints each new number with the
   outcome to expect.

Before it deletes a `devorg/` branch, reset keeps the branch's head as a
`replaced/<branch>/<time>` tag on the remote, so no work is lost for good;
when that tag cannot be written, the branch stays.

Reset closes everything open in the repository it is given, so both
`--repo` and `--file` are required; it never falls back to the hub's own
project. Point it only at a throwaway test project. Without `--repo` it
refuses and changes nothing:

```console
$ dev-org scenario reset --file example/scenario/scenario.toml
dev-org scenario: name the test project and the scenario: reset --repo <owner/name> --file <file>
```

## How a run decides what became of a case

`dev-org scenario run` compares each case's expected outcome with the actual
one:

- `split`: the issue carries dev-org's split note, whatever happened later;
- `merged-after-retry`: the issue merged, and the hub's own trace shows more
  than one attempt on it that ended since the run began;
- `merged`: the issue merged after one attempt;
- `refused`: the issue is open with dev-org's note that it is not a slice, or
  it was closed as not planned. The case passes only when the note names
  exactly the case's `reason`; the report shows both reasons;
- `stopped`: the issue is open and carries dev-org's `stopped` note, the one that
  says every attempt failed and dev-org starts no more. The run reads the hidden
  last line of the note, `<!-- devorg:stopped -->`, so a person's comment that
  only uses the word does not count;
- `timed-out`: none of these before the time limit.

The delivery writes the `stopped` note itself, with the label `needs:human`,
when the third counted attempt on an issue fails and no pull request is open
(BOARD-R23).

The `never-succeeds` case reaches that note after three attempts.
`Scripted: never` fails each attempt with an engine error that says the issue
cannot be delivered. Its words name no provider trouble, such as a rate limit
or a timeout. The delivery counts each attempt as failed and leaves the issue
open.

## Comparing runs

Each finished run adds one line to `scenario-history.jsonl` in the state
folder. The line holds the scenario's name, the commit dev-org ran from, when
the run started, and each case's outcome with its three times. So a change
meant to make the rig faster can be compared with the run before it.

Before any run is kept, the history says so and exits 0:

```console
$ dev-org scenario run --history
dev-org scenario: no scenario run has been kept yet
```

Once runs are kept, it prints one line per run, oldest first: when it
started, the scenario, the commit, and each case's outcome with its pick to
pull request, pull request to green, and green to merge times.

<!-- not run: the line depends on runs this machine has kept -->
```text
$ dev-org scenario run --history
2026-12-23T10:00:00+00:00 synthetic at d17e747: easy merged 12s/40s/5s; too-big timed-out 30s/-/-
```

`--history --json` prints the same runs as one JSON list. A line that cannot
be read is skipped with a warning that names its line number.

To see whether the last change made the rig faster or broke a case, run
`dev-org scenario run --compare`. It only reads kept runs: it starts no run
and resets no project. It holds the newest run against the one before it of
the same scenario. Each case in both runs gets a line with the old and new outcome and
the change in its three times. A minus means faster, a plus slower, and
`not measured` that one of the runs lacks that time. Cases only one run holds
come last.

<!-- not run: the lines depend on runs this machine has kept -->
```text
$ dev-org scenario run --compare
dev-org scenario: synthetic from 2026-12-23T10:00:00+00:00 at d17e747 to 2026-12-24T10:00:00+00:00 at ed4bc2c
  easy: merged -> merged; pick to pull request -1.5s, pull request to green +15s, green to merge +0s
  too-big: merged -> timed-out; pick to pull request +1s, pull request to green not measured, green to merge not measured
  long-title: only in the newest run
  plain: only in the earlier run
```

With no kept run, or no earlier run of the same scenario, it says so and
exits 0. `--compare --json` prints the comparison as one JSON object; its
`missing` field holds that reason, and is empty otherwise. Adding
`--history` changes nothing.

## Where the code is

- `dev_org.core.generation.scenarios.scenario` reads and checks the file and runs the reset
  against the `ScenarioBoard` contract; it knows nothing of GitHub.
- `dev_org.adapters.gateway.scenario.board` is the adapter that offers that contract
  through the `gh` command.
- `dev_org.entries.commands.scenario` is the command that joins the two.
- `dev_org.core.generation.scenarios.scenario_door` is the one scenario module of the core the
  commands import; it hands on what they use from the others.
- `dev_org.core.generation.scenarios.scenario_history` writes and reads the kept runs.
- `dev_org.core.generation.scenarios.scenario_compare` tells what changed between the two newest
  kept runs of one scenario; `dev-org scenario run --compare` prints it.
- `tests/test_scenario_reset.py` runs the reset against an in-memory
  stand-in board, and `src/dev_org/adapters/agents/tests/test_scenario_solutions.py` proves that a
  refused reset writes nothing.
