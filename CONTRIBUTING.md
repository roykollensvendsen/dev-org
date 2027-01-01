# Contributing

Every rule this repository states is enforced by something that can fail. If
you find a rule here with no mechanism behind it, that is a bug worth
reporting.

## Set up

<!-- not run: clones the repository the reader is already in -->
```
git clone https://github.com/roykollensvendsen/dev-org
cd dev-org
uv sync --locked --all-extras
```

The commit linter is a separate binary,
[committed](https://github.com/crate-ci/committed).

The repository is developed in `git worktree`s, not in the main checkout: a
`pre-commit` hook (installed when you set `core.hooksPath` below, or by
`dev-org check`) refuses a commit whose working tree is the main checkout, so
every commit belongs to an isolated worktree and reach `main` through a pull
request. `git worktree add` is a full working copy of the repository, so
nothing else in this guide changes.

## The gates

All of these run in CI on every pull request. Run them before you push,
because they are the same lines:

<!-- not run: these are the gates; running them from inside a gate would recurse -->
```
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run pytest -q --cov
committed --no-merge-commit origin/main..HEAD
```

Run them after the last edit, not before it. A file edited after the format
gate ran will fail in continuous integration, which is the cheapest possible
way to learn that the gates are not a ritual performed once.

## The secret scan

The repository is public and engines push on their own, so the `secrets`
workflow runs gitleaks over the whole history of every pull request and fails
when it finds a key, token or password. The log names the file, line and rule,
and hides the value. Every six hours the same workflow scans all other branches
and tags, so a finding there never fails an unrelated change. gitleaks is
pinned to one release by the SHA-256 of its archive; bump the version and the
checksum together.

A test that needs something shaped like a key must use a value that is plainly
fake, and add that exact value to the allow list in `.gitleaks.toml` with a
reason. Allow a value, never a file: a real key next to a placeholder must still
fail. A real secret that was pushed is rotated at once; deleting it in a later
commit does not take it out of the history.

The workflow first runs a dry run that proves the scan still bites: it seeds a
fake key in a fixture, expects the scan to fail, removes the key and expects it
to pass. With gitleaks on your path you can run the same checks yourself:

<!-- not run: needs gitleaks installed, which the test suite does not require -->
```
scripts/secret_scan_selftest.sh .gitleaks.toml
gitleaks git --no-banner --redact --verbose --config .gitleaks.toml "--log-opts=--full-history HEAD" .
```

## The split test suite

In CI the whole suite runs, split over one job per group of the tests. The
number of groups is not a fixed list: a planning job reads the same measured
durations the split balances on, works out how many groups keep each job near
a target time (three minutes) and caps the count (four) so one pull request
cannot take the account's job allowance, then passes the matrix on. Missing or
unreadable durations fall back to a single group, never zero. Grouping is by
each test's recorded duration, so the jobs take a like time and the merge gate
is the slowest of them. The per-test durations live in the committed
`.test_durations` file at the repository root.

A group is selected by pytest-split through two environment variables that
`dev-org check` reads (`DEVORG_TEST_SPLITS` and `DEVORG_TEST_GROUP`); the
workflow sets them per job, the split count coming from the same planning job.
A test with no entry in the durations file is assumed to take the average and
still runs, in some group — a new test is never left unrun.

Each group runs the suite shuffled and in parallel (`-p randomly` and `-n`),
and the check prints the seed and the group number, so a failure in one group
is reproducible locally. A failing log's last lines carry a ready command:

```
replay group 3 of 4: uv run pytest --splits 4 --group 3 -p randomly --randomly-seed=1234567
```

Each run of the gate shuffles with one seed and sees only a share of the
suite per group, so a test that passes only after another one has run is
found by chance. Once a day a side job, `shuffled-order`, runs the whole
suite unsplit in an order shuffled with a fresh seed (issue #5416). Its
summary names each failing test with the seed, and this replays that order:

<!-- not run: it runs the whole suite, and the seed is a placeholder -->
```
uv run pytest -p randomly --randomly-seed=<seed>
```

That job measures and gates nothing: it never starts for a pull request and
is not a required check. pytest-randomly comes with the dev extra but is off
by default (`addopts = ["-p", "no:randomly"]` in `pyproject.toml`), so a plain
`uv run pytest` keeps the fixed collection order; a run that shuffles turns it
on with `-p randomly` (issue #5548). `dev-org check --reverse` runs the whole
suite once in reverse order.

A test that starts a real engine carries the `real_engine` marker and is
skipped unless asked for (GEN-R52). Once a week a second side job,
`real-engines`, asks for them on main. Without the engine's key as a
repository secret it says so in its log and skips, green. When it is red, it
opens one issue naming the failing tests and the run's page, or comments on
the one an earlier red run opened (issue #5580). To run those tests locally:

<!-- not run: it starts a real engine and needs its key -->
```
uv run pytest -m real_engine --real-engines tests
```

To find a test that leans on another one locally, run the whole suite in a
shuffled order. The check prints the seed it drew before the suite starts:

<!-- not run: it runs the whole suite -->
```
dev-org check --shuffle
```

```
shuffle seed: 2830141772 (replay: dev-org check --shuffle 2830141772)
```

To replay a failure, give that seed back. The suite then runs in exactly the
same shuffled order:

<!-- not run: it runs the whole suite, and the seed is a placeholder -->
```
dev-org check --shuffle <seed>
```

The suite runs in parallel, and the workers take tests in that order but in
turns no seed fixes. If the replay passes, run the one process with
`uv run pytest -n 0 -p randomly --randomly-seed=<seed>`.

The aggregate job that gates the merge re-collects the whole suite and every
group under one fixed seed and fails unless the groups are a partition of it:
every serial test in exactly one group, none left unrun and none run twice.
That is the guard proving a split never silently drops a test.

Coverage stays a whole-suite figure despite the split. Each group collects
coverage over only its own share of the code, uploads its data file as an
artifact named for the group, and the aggregate job downloads them all,
combines the parts, and prints the total again. The aggregate knows how many
groups ran, so a group that uploaded no data file turns it red, and its
error names the group. There is no threshold on the figure; it is reported,
not enforced.

Each group also keeps a count of the changes to dev-org's own folders that
only the folder snapshot saw (DEL-R38). `scripts/folder_report.py` gathers the
group's session reports into `folder-report.json`, and CI keeps that file for
7 days under the name `folder-report-<group>`, on red runs too. A count above
0 puts one warning in the run's summary, naming each path and its suspect
tests; the group's verdict does not change. When no session report was found,
the summary says `folder report: not written` rather than a count of 0.

The split made the gate faster, as measured on GitHub. Over the successful
`checks` runs on pushes to main from 11 to 17 December 2026, from start to
finish of the whole workflow run: before the split (92 runs) the median was
9.5 minutes; after it (157 runs) the median was 6.1 minutes.

Refresh the durations after a change that materially shifts how long large
parts of the suite take (a new heavy module, a much faster fixture). Run once,
serially or in parallel, and commit the file it writes:

<!-- not run: it rewrites the tracked durations file, a side effect a test must not have -->
```
uv run pytest --store-durations --durations-path .test_durations
```

You need not remember to look. Once a fifth of the test files have no recorded
time, the night watch opens a pull request with the times main's newest green
run measured; it looks once an hour. `src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py` fails
when more than a quarter of the test files have no recorded time, and names
this command. A delivery that adds a few test files stays well inside that.

The refresh of 22 December 2026 was read from two runs of `checks` whose code
differs in that refresh alone. Each figure is the time of one group's job:

- Before (run 50941788648), groups 1 to 4 took 2m11s, 2m44s, 2m41s and 2m17s.
- After (run 50944413616), groups 1 to 4 took 2m52s, 2m59s, 2m37s and 2m07s.

This pair shows no gain: the slowest group took 15 seconds longer. Every run
shuffles the tests anew and gets other machines, so one pair cannot settle
whether the refresh helps; compare several runs before drawing that conclusion.

A stale file only imbalances the groups; it never drops a test. Keep the file
in the repository and update it in its own change, not inside a delivery that
edits code.

## How a change is made

1. **Decide before you build.** A choice that costs more to reverse than to
   take is written as a record under `decisions/` before the code, in the form
   [`decisions/README.md`](decisions/README.md) gives.
2. **Say it before you build it.** A rule, a flag or a field is written down
   before it is code. If the documentation does not say it, it is not decided.
3. **Write a test and watch it fail.** A test that passes on its first run
   proves nothing. Where the rule already exists and no test can precede it,
   turn the rule off with `uv run python scripts/mutate.py`, watch a named test
   go red, and keep the row in `scripts/mutations.toml`.

   A rule is a line marked `# RULE: what it says` in the source. Every one needs
   a row in `scripts/mutations.toml` and a test whose name is the rule's own
   words — `# RULE: a spoken reply is capped` wants
   `test_a_spoken_reply_is_capped`. `tests/test_rules_have_evidence.py` refuses
   a rule missing either. That naming is not decoration: the mutation script
   checks that the test named after a rule is one of the ones that went red, and
   fails the run when something else broke instead. A kill by an unrelated test
   is not evidence about the rule.

   Do not edit the tree while it runs. It refuses to restore a file that
   changed underneath it and says so, but the run it was in the middle of is
   then about a tree that no longer exists.
4. **Write the smallest code that turns it green**, then refactor with the
   suite green.
5. **Open one pull request per change**, with the template's checklist
   answered. The template is the mechanism for the rules no script can measure.

Pull requests are the intended integration path. GitHub does not enforce that
policy on this new private repository yet. After the first push and CI run, the
owner can run the `start-repo` forge setup to configure branch protection,
rebase-only merges, and secret scanning. GitHub may refuse branch protection on
a private repository unless the account plan supports it. Until the settings
are confirmed on GitHub, treat them as unenforced guidance, not a security
boundary. Do not make the repository public to enable them without an explicit
owner decision.

Once rebase-only merges are configured, each commit on a branch arrives on
`main` individually. Write commits so each one stands alone: green, lintable,
and readable from `git blame` without the others. Until then, GitHub's enabled
merge methods remain the actual behavior.

## Documents that restate a fact

Point rather than copy. Where a document has to copy anyway, two test files
keep the copy honest. Any block fenced as ` ```console ` is run by
`tests/test_documented_commands.py`, and its output has to match what the page
shows. Pages are found by walking rather than listed, so a new one is covered
the day it is written; a block that looks like commands and is not run must
carry `<!-- not run: why -->` above it, because choosing another fence would
otherwise be an opt-out nobody sees.

`tests/test_documentation.py` checks the facts that are not commands: the
gates above against the workflow that must run them, and every deferred item
against its trigger. Add a test there whenever you write a fact into prose
that also lives in code.

## Language

Everything in this repository is written in English: documentation, commit
messages, code comments, and replies. English never needs the joined a-e,
the slashed o, or the ringed a, so `tests/test_english_only.py` fails a
commit that brings any of them into a tracked file or filename, and
AGENTS.md tells the agents the same. A message being written is refused in
the commit-msg hook and again in CI by `scripts/english.py`, because a
commit message never enters a tracked file and the content scan cannot see
it. Keep a file all-English even when you only touch one line of it; a mixed
file is how a translation backslides.

## When something bites you

Write the lesson where the next person doing this task will read it, in the
same pull request as the fix. Where the mistake is checkable, make it a test or
a check rather than prose: prose gets skipped under the same pressure that
crowds out learning in the first place, and a failing test does not.

This is the one pattern with a measured effect behind it. A surgical checklist
run during the operation, rather than a lesson filed after it, halved the death
rate across eight hospitals. The incident-review literature diagnoses the
failure from the other side, naming the lesson nobody wired back to anything an
"orphan action item". The reasoning and its sources are in
[`references/learning-from-experience.md`](references/learning-from-experience.md).

Attach it to the step it belongs to, as a sentence in that step. Not a section
of its own, and never a "gotchas" heading: that is a drawer things are filed in
rather than read from. A lesson with no step to attach to does not belong in
that skill, and the absence is the signal that it belongs in another one. One
line in the skill, and the detail in `references/` if it needs more.

A lesson written into a skill keeps its provenance in `git blame`, not in the
text: point at the line, get the commit, get the story. Never write a commit
hash into a skill. It duplicates what blame already gives, it dates the
guidance, and the commit that records a lesson cannot cite itself.

What blame does not give is a corpus. It answers why one line says what it
says, and never which lessons have gone stale, which contradict each other, or
which step has none. That is what a knowledge base is for, and
[`decisions/deferred.md`](decisions/deferred.md) says what would make building
one worth it.

There is no retrospective ritual here on purpose. Every source measuring one
is about information flowing between people in a team, which has no referent
when the team is one person and their agents.

## Issues, commits and pull requests

People follow this project by reading what it writes, so every issue, commit
and pull request has one form, the same for a person's session and for
dev-org. The form lives in these places; read them rather than a copy here.

- [The pull request template](.github/pull_request_template.md): `## Intent`
  first, in plain words, then what changed, the criteria, what a reviewer
  should push on, how it was checked, and the details with a `Made by:` line.
- [The slice template](.github/ISSUE_TEMPLATE/slice.md): the sections dev-org
  reads. Only `## Depends on` orders issues.
- [The `write-commit` skill](.claude/skills/write-commit/SKILL.md) for commit
  messages, below for the machine rules.
- [The word list](spec/vocabulary.md): in a pull request or an issue, link a
  word with its full address,
  `https://github.com/roykollensvendsen/dev-org/blob/main/spec/vocabulary.md#<word>`,
  instead of explaining it again.
- The rules themselves: GIT-R3 to GIT-R16 and GIT-R30 in
  [commits and pull requests](spec/surfaces/commits-and-pull-requests.md), and
  BOARD-R4 on [the board page](spec/surfaces/board-and-issues.md).

Every commit ends with the same trailers, so the history says which engine and
model made each change and in which session:

<!-- not run: the trailers of a commit, not a command -->
```text
Issue: #647
Engine: claude-code
Model: claude-opus-5-5
Session: <the session's identity>
```

`Issue:` is left out when the change serves no issue; dev-org's own commits
add `Attempt:`. A tool's own signature, such as a "Generated with" line or a
co-author line naming a tool, is never added. CI checks the form of every
body and message, and only warns on the prose; it starts by warning only.

In a pull request or an issue, break a line only where a sentence or a list
item ends. GitHub shows every line break, so text wrapped at a fixed width,
as a commit message is, reads as ragged lines there.

The same checks run on your machine first. The `commit-msg` hook checks each
message as you write it, and the `pre-push` hook checks every commit a push
sends, as CI's `commits` job does. Check a pull request body before you open
the pull request:

<!-- not run: needs a body file -->
```
python scripts/check_pr_body.py --file body.md
```

A Claude Code session in this repository does that by itself: a hook in
`.claude/settings.json` refuses `gh pr create` or `gh pr edit` with a body of
the wrong form, and asks for `--body-file` when it cannot read the body.

## Commit messages

**Write them for somebody who has never seen this project.** They do not know
the file names, the settings, or what any abbreviation here stands for, and a
message that sends them into the code to find out has failed. Everyday words,
and a term explained in the sentence before it is leaned on. Anything
mechanical — file paths, settings, flags, record numbers — goes at the bottom,
under a heading of its own, so that everything above it can be read without
them. The [`write-commit`](.claude/skills/write-commit/SKILL.md) skill has a
worked example of the same change written both ways.

[Conventional Commits](https://www.conventionalcommits.org/), checked by
`committed.toml`: one line, `type: Subject`, at most 72 characters,
capitalised after the type, no full stop. Types are build, chore, ci, docs,
feat, fix, perf, refactor, revert, style and test. Keep body lines at or under
100 characters. Say why the change was made, not what the diff already shows.

Write the subject in the imperative: it completes "if applied, this commit
will ...". So "Add the check", never "Added", "Adds", "Adding", and never a
noun phrase like "A new check". The linter has a setting for this, and it fires only on a lowercase first
word while the same configuration requires a capital, so it can never fire;
`scripts/imperative.py` is what refuses it.

A `commit-msg` hook runs both while you are writing the message, rather than
in CI afterwards. A `pre-commit` hook refuses a commit made in the main
checkout, so the work stays in a worktree until it reaches `main` through a
pull request. It also refuses a module's `AGENTS.md` or an `experts/*.md` over
60 lines, which `tests/test_agent_files.py` would refuse later. Turn both on
once per worktree:

<!-- not run: it is already on in this clone -->
```
git config core.hooksPath .githooks
```

It is a convenience and not the gate: `--no-verify` skips it, and CI is what
actually blocks.

The hook also warns when a body is harder to read than it needs to be:
sentences over thirty words, an average over twenty, a body far past eighty
words. It only warns. How long a sentence needs to be is a judgement, and a
gate that refuses a message nobody can shorten teaches people to bypass it.

## Changelog

The list of changes in a version is not written by hand (GIT-R25, OD-GIT-6). A
pull request never edits `CHANGELOG.md` — CI refuses one that does, and says
so — because the list is made from the `feat` and `fix` commit subjects when
the version is tagged. Make that list for the current version from the last
tag:

<!-- not run: reads the live history, which changes with every merge -->
```text
$ python scripts/changelog.py --list
Changes since the last tag, from the `feat` and `fix` subjects:

- Carry a refused delivery's why and next to the trace and the views
- Pass the night watch's settings on to the loop it starts
```

Name a ref to list from a point other than the last tag —
`python scripts/changelog.py --list v1.2.0`. Only `feat` and `fix` subjects
appear, and the `type(scope):` prefix is stripped from each.

## Licence

AGPL-3.0-or-later, in `LICENSE`. Contributions accepted into this repository
are published under the same license. The license lets people keep a fork;
it requires source availability under its terms when a covered modified version
is conveyed or offered for remote network use. It does not require sending a
patch to this upstream repository.
