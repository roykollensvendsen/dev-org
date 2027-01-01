# What exists today

This page says what dev-org really does today, so that a builder knows what
is real. It is a dated account of generation 1. The source was read at
commit `b87de61` on `main`, made on 3 December 2026 at 23:31 CET. The
operator's machine ran an older build that day: commit `49094c0`, 26 commits
behind. The page is true of those two commits only.
`git log --oneline b87de61..main` lists what has changed since.

The page is about generation 1 and nothing else. As the owner settled in
OD-GEN-1, the next generation is built in a new repository that starts with
the frozen specification (GEN-R14). There this page starts as an empty
account. It has the same headings, and under each one the words "Nothing is
built yet". It names none of generation 1's modules or paths, since the
builder does not read the old source (OD-GEN-2). In that repository, a sentence on another
page that starts "Today:" tells what generation 1 does. Read it as "In
generation 1:"; it binds nothing.

In short:

- One command takes an issue to an open pull request. A shell script outside
  the product keeps the loop alive and merges.
- About a third of the source is used by no command.
- Thirteen known faults make what the operator sees untrue.
- Six places where the old specification and the product disagree are
  listed last. The owner settled four of them on 4 December 2026, and two
  still wait.

The page is read against version 0.40 of the
[old specification](../dev-org-specification.md):
`git show b87de61:dev-org-specification.md` prints it. Version 0.41 changed
sections 7.2 and 10.2 for work on a rented machine. Version 0.42 adds only
its opening section, which points to these pages, says which text wins and
names the three parts they overtake.

Four status words say how far the most-built part of a section has come,
never that the section is met. What the evidence does not name is not built.

- **live**: a command the operator can run today makes some part happen.
- **library only**: real code, and no command makes any of it happen.
- **modelled**: only a stand-in that tests exercise.
- **planned**: text only. No code exists.

A section gets the first word that is true of it; none was left unchecked.
The words are used on this page only. They are not the marks `built` and
`target` of the other pages.

## The path that really runs

This is the whole course of one issue today, with today's command names.
The numbers section maps them to the new names.

1. A shell script outside the product, `scripts/night-watch.sh`, starts
   `dev-org work --loop` and starts it again when it dies. dev-org's own
   keeper can restart a lost loop within 60 seconds, but no command runs it
   yet (DEL-R17). The script also stops, with signal 9, a loop that has
   logged nothing for 20 minutes and has no live engine session (DEL-R18).
   On every new commit it restarts the loop, whatever changed; a loop that
   watches its own code restarts only when the change needs it (DEL-R58).
2. At start the loop cleans up what an earlier loop left. It stops engine
   processes (fault 6).
3. Every 60 seconds the loop reads the open issues and their labels, with
   the operator's own GitHub login.
4. It picks one issue. The issue must carry the label `ready` and list files
   under "Expected files" in its body. It must not carry `type:epic`,
   `needs:human` or a policy label, name an open issue in a "Blocked by"
   line, or have an open pull request. Its files must not overlap those of
   an issue this loop picked before. The lowest `prio:N` wins, and no such
   label counts as 9; then the lowest issue number.
5. It claims the issue, so that no second delivery of it starts. The claim
   is kept in PostgreSQL when that answers; otherwise only in memory, where
   no second loop can see it. GitHub never shows it.
6. It creates a tmux session for the delivery, `devorg-t-GH-<n>`, and
   removes the sessions of other deliveries. Nothing removes a session when
   its own delivery ends.
7. It makes a git worktree under `~/.local/state/dev-org/work/`, from
   one shared clone, with a new branch `devorg-t-GH-<n>-fix` cut from the
   newest `main`. A working copy a past generation left under
   `~/.local/share/dev-org/worktrees/` is named by `dev-org doctor` (DEL-R28).
8. It starts the one engine that delivers, OpenCode, as a plain process
   under the operator's user. It sends one prompt: the issue text and a time
   budget.
9. It looks at the worktree every 5 seconds for up to 30 minutes. Work the
   engine left uncommitted is committed by dev-org. Out of time means
   partial. So does work the engine left uncommitted beside its own commits.
10. It rebases the branch on `main` and pushes it with the operator's git
    login. Only then does it run the checks, for at most 10 minutes; the new
    part runs them first. The command, `uv run dev-org check`, is fixed in
    the code, for every project.
11. dev-org's GitHub App opens the pull request. A partial delivery or failed
    checks make it a draft labelled `partial`; out of time adds
    `needs:split`. Here the program's part ends.
12. The same shell script rebases open pull requests and merges every green
    one that is not a draft, under the operator's login. The line
    `Closes GH-<n>` in the pull request body then closes the issue.

The path ends early, with no pull request, in five cases:

- the engine does not start, dies, or changes nothing;
- the rebase conflicts, and dev-org aborts it and pushes nothing;
- the push is refused;
- the checks run past 10 minutes, with the branch already pushed;
- the pull request cannot be opened, with the branch already pushed.

Each time the claim is given back, one line is printed and the command exits
with code 1. The loop logs it as delivered (fault 1), and does not pick the
issue again until it is started anew.

A delivery writes its events to one file, `~/.config/dev-org/follow.jsonl`,
and to PostgreSQL when that answers. The loop's own events go only to the
file. Nothing in the program waits for checks on the pull request: only the
script of step 12 does. Nothing at all counts attempts, uses a container, or
touches the GitHub project board.

That day none of dev-org's own 50 open issues carried `ready`, so this
commit's loop would have picked nothing.

## The old specification, section by section

The rows follow the old document's order, also where its numbers are out of
order. "A delivery" means `dev-org deliver --issue`, and "the loop" means
`dev-org work --loop`. Paths that start with `core/`, `runtime/` or `state/`
are under `src/dev_org/`.

Of 38 rows: 24 live in some part, 10 library only, 3 modelled, 1 planned.

| Section of the old specification | Status | Evidence |
|---|---|---|
| 1 Purpose and delivery | live | The path above: an issue becomes an open pull request. A shell script waits for checks and merges. |
| 2 Responsibility and authority | live | The loop orders work by `prio:N` labels. Every delivery acts as one fixed role, `worker`; other roles are names in messages. |
| 3 Architecture and data ownership | live | The old text makes the store the authority. Today a delivery starts without PostgreSQL; GitHub, git and one file hold what happened. |
| 3 Human and agent interfaces | live | The command line is the only interface that starts: no service for agent tools (MCP) or web requests, no dashboard, no voice code. |
| 3 One program, three profiles | live | `deliver`, `work`, `reconstruct`, `steer` and `sessions` are guarded. A session token in the environment refuses all five, a node token two; no token refuses none. A token is tested for presence, never for validity. |
| 3.1 Module boundaries | live | `tests/test_architecture.py` is part of `dev-org check`, which every delivery runs. |
| 3.4 Extensions and modularity | library only | `core/generation/extensions/extensions.py` and `core/generation/extensions/manifest.py` are used by no command. |
| 3.2 Policy, mandates and enforcement | live | One rule is asked in a delivery: a worker may open a pull request. Identity is typed by the caller and marked verified by the code. |
| 3.3 Execution environment and sandbox | library only | `adapters/machines/runtime/podman.py` has no caller. The engine is a plain process under the operator's user. |
| 4 Startup and swappable integrations | library only | `dev-org init` prints "not implemented yet". The start-up mapping and the local and Redmine boards are used by no command. |
| 4.1 The agent adapter's contract | live | One of five engine adapters runs in a delivery. The delivery asks one thing of it, under a name the text does not use. |
| 4.2 Project requirements | live | The loop picks only an issue that lists its expected files. The parallel planner, `core/run/machines/parallel.py`, is used by no command. |
| 4.3 Messages between workers | live | `dev-org send`, `inbox`, `thread` and `message` keep messages in PostgreSQL. No delivery sends or reads one. |
| 5 Execution, waiting and resume | library only | No command uses the code that moves work between states. A delivery ends when its pull request opens; nothing waits or resumes. |
| 5.1 Moving work and sessions | library only | `core/board/loop/scheduler.py` and the three node modules are used by no command. |
| 6 Test cost, integration and conflicts | library only | `core/delivery/checks/test_planner.py` is used by no command. Every delivery runs the whole check suite. |
| 7.1 Control plane and worker nodes | library only | `dev-org node` prints a fixed list of three names. A delivery on another node needs `DEVORG_REMOTE_DISPATCH=on`, and is refused even then: the command sent to the node lacks its issue number. |
| 7.2 External platforms and organization instances | modelled | The providers are in-memory stand-ins that no command loads. None of the 12 commands in its table exists. |
| 8.1 Structured events | live | One file, and PostgreSQL when it answers; see the end of the path. |
| 8.2 Work view and diagnostics | live | `dev-org follow` reads PostgreSQL, or the file when PostgreSQL is down; its look-back reads PostgreSQL only. `dev-org tmux` is today's overview. Fault 2 is in `tmux`; faults 3 and 4 are in `follow`. |
| 8.3 Measurements and controlled improvements | live | `dev-org flow`, `workload` and `compare` read PostgreSQL; no delivery uses them. No command shows cost or tokens, though the engine's own records hold both. |
| 8.4 Operations and scoping of log data | library only | `foundation/state/log_exporter.py` and `foundation/state/backup.py` are used by no command. |
| 8.5 Self-insight and self-diagnostics | library only | The queue report is reached only through the MCP and web services, which no command starts. |
| 8.6 Experience memory | live | `dev-org knowledge` stores and finds records; no delivery uses it. Each record stored from the command line replaces the one before. |
| 8.7 Modular dashboard | planned | No dashboard code. No web framework is among the five dependencies. |
| 8.8 The operator journey | live | `dev-org work --dry-run` names the next issue, and each delivery gets a tmux session of its own. The new part uses one session with a window for each. The rest rests on 8.9. |
| 8.9 Three insight capabilities | live | One of three works: history, when PostgreSQL answers, without the loop's picks and outcomes. Transcript and steering fail for a real delivery: its engine session is never recorded. |
| 9 Bootstrap and self-development | live | dev-org delivers issues of its own repository. By 3 December its GitHub App had opened 37 pull requests there, counted by author; 34 were merged. The numbers section says how to re-check it. |
| 9.1, 9.2 Limits of self-improvement | live | Live part: the risk class in a pull request body. The candidate, activation and evaluation modules are used by no command. |
| 9.3 Generational bootstrapping | modelled | The generation gate is a class written inside its own test. It imports no product code. |
| 10.1 Technology stack | live | Python and the continuous loop are in use, and PostgreSQL when it answers. There is no API server and no web interface. |
| 10.2 Integrations and first delivery | live | GitHub issues, a GitHub App for pull requests, and OpenCode are in use. The project board is neither read nor written. |
| 10.2 Authentication for agent engines | live | OpenCode runs with the operator's own provider settings, as the text asks. Nothing pauses work when a provider refuses (fault 7). |
| 10.3 Identity, rights and approval | live | Live part: the GitHub App opens pull requests with short-lived tokens, and `dev-org sessions` registers and revokes client sessions. Nothing signs in through GitHub or approves anything; role and identity are typed by the caller. |
| 10.4 Operational targets for the pilot | live | Live part: one limit, 30 minutes of engine time for each attempt; the text says otherwise. No code counts attempts or measures the other targets. |
| 10.5 Security boundary | library only | It describes the limits of a container. `adapters/machines/runtime/podman.py` exists, and no delivery uses it. |
| 11 Delivery order | live | A delivery reaches part of step 1. The list that ties tests to rows cites tests for all five steps. |
| 12 Acceptance tests | modelled | 85 rows. That list accepts any entry whose test file exists, whether or not the test fits the row. |

## The new part against the product

Rules and examples on the other pages are marked `built` or `target`.
`python scripts/spec_pages.py` counts them. The number of `target` examples
is the measured gap between the specification and the product. This page
does not repeat the counts, so they cannot drift.

## Numbers a reader can re-check

Each number was counted at commit `b87de61` unless its line says otherwise.

| What | Number | How to re-check |
|---|---|---|
| Commits between the two builds | 26 | `git rev-list --count 49094c0..b87de61` prints it. |
| Commands that exist | 25 | Count the names in `COMMANDS` in `src/dev_org/cli.py`. |
| Commands the old specification writes as `dev-org <name>` | 13, and 1 exists | Search it for `dev-org` between backticks. Twelve are in section 7.2. The thirteenth is `init`, which prints "not implemented yet". |
| Existing commands the old specification never names | 18 of 25 | Search it for each name. Besides `init` it has six as bare words: `send`, `inbox`, `thread`, `roles`, `follow` and `knowledge`. |
| Engine adapters that deliver | 1 of 5 | The five serve four engines; OpenCode has two. Search `src/dev_org/service/loop/service.py` for the one a delivery uses. |
| Source that no command uses | 36 of 99 modules; 5,604 of 18,739 lines (29.9%) | Follow every name the command path refers to, from `src/dev_org/cli.py`. An import for type checking counts as use; without those it is 39 modules and 6,069 lines. Following imports alone finds only 10 modules. |
| The same, on the build the operator ran | 39 of 70 modules; 6,074 of 16,837 lines (36.1%) | The same method at `49094c0`; 42 modules and 6,539 lines without type-checking imports. One module for each command accounts for 25 of the 29 new modules. |
| Acceptance tests an operator could cause and see from outside | 23 of 85 | Read the 85 rows of section 12. 47 need a simulation or an injected failure, and 15 need a look inside. |
| Examples a test runs | 31, all in `README.md` | Count the commands in its `console` blocks. 24 show an empty, unreachable, refused or not-built case. |
| Facts the operator relies on that the old specification states | 2 of 95 | Counted on the older build, against version 0.39: 47 missing, 40 stated in part, 6 contradicted. |
| Pull requests dev-org opened in its own repository, counted on GitHub | 37 by 3 December: 34 merged, 3 closed | `gh pr list --state all --author app/dev-org-app --search "created:<=2026-12-03" --limit 500` lists them. Counted by author, the App. Counted by branch name, `devorg-t-GH-<n>-fix`, there are 49: 12 more came from sessions that reused such a branch. |
| Code blocks in the old specification | 0 | Search version 0.40 for a code fence. It never mentions tmux either; version 0.42 does once, in its opening section. |

A module is a `.py` file under `src/dev_org/` other than an `__init__.py`;
every line of it counts. Three counts cannot be repeated from the repository
alone: the unused source has no script there, and the lists behind the 85
tests and the 95 facts are not there. Numbers in the other sections were
counted the same day and have no row.

The 25 commands, with the name each has in the new part:

| Today | In the new part |
|---|---|
| `follow`, `session`, `interrupt`, `steer`, `sessions` | `log`, `transcript`, `stop`, `say`, `login` |
| `work --loop`, `work --dry-run`, `ready-check`, `message` | `start`, `next`, part of `show`, part of `send` |
| `tmux` | `status` and `attach` |
| `deliver`, `send`, `inbox`, `thread`, `init`, `check`, `completion` | the same name |
| `workload`, `compare`, `flow`, `knowledge`, `cooperate`, `reconstruct`, `node`, `model`, `roles` | the same name, outside the daily commands |

The [command-line page](surfaces/command-line.md) owns this map (CLI-R33,
CLI-R34).

## Known faults

Each fault breaks a rule of the new part; its line names the rule where one
exists. Fault 6 was read in the source at `b87de61`, where it is
new. The others were seen on the operator's machine on 3 December, most on
the older build. All are still in the source at `b87de61` except fault 11,
which it fixes. A fault keeps its number for good.

- **Fault 1.** A failed attempt was written to the log as delivered
  (DEL-R2).
- **Fault 2.** `dev-org tmux`, today's overview, listed 30 to 59 deliveries
  as running when one or none ran (CLI-R20).
- **Fault 3.** With PostgreSQL unreachable, the look-back of `dev-org follow`
  printed "durable log unreachable; nothing to show." and exit code 0. A
  program reads that as success (CLI-R18).
- **Fault 4.** A log line was at least 111 columns wide and showed UTC times
  without naming the zone (CLI-R14, CLI-R16).
- **Fault 5.** The test suite wrote into the operator's live log. Of the
  first 399 lines of the log file that evening, 124 came from tests
  (DEL-R38). Today: no leak is known, and a change only the folder snapshot
  saw is listed with the commands the suspect tests started.
- **Fault 6.** A clean-up at loop start stops every process whose command
  line holds `opencode acp` or `opencode serve`, also those dev-org never
  started. The loop's tests reach it too: 16 of those 124 lines report a
  process it stopped. Every delivery runs those tests through
  `dev-org check`. Do not run the test suite where other engine sessions
  matter (DEL-R10).
- **Fault 7.** Two model providers refused for lack of credit. By the
  engine's own records, 294 of 327 engine sessions that day used no tokens.
  Nothing showed it, and the loop kept picking issues (DEL-R20).
- **Fault 8.** Since deliveries moved to worktrees, the log names a model
  the engine does not use.
- **Fault 9.** `dev-org session` and `dev-org steer`, today's transcript and
  steering, could not find the session of any real delivery.
- **Fault 10.** One stray file in the shared clone blocked every issue that
  had no worktree yet, and the message blamed the wrong branch (DEL-R37).
- **Fault 11.** The supervising script stopped a healthy loop 12 times in
  one day (DEL-R18).
- **Fault 12.** Two copies of the supervising script started two loops at
  once (DEL-R9).
- **Fault 13.** A pull request marked complete listed five items as not
  done (DEL-R4).

## How this page is kept true

Today: this page is written by hand, and no test checks a number on it.

How it is kept true later waits for the owner. It belongs on the
generations page as an open decision, since that page owns the iteration
report. Recommended default: whoever writes the iteration report rewrites
this page in the same pull request, a program makes the counts, and the
owner approves. Alternative: the page stays written by hand, and is rewritten
only when the owner asks.

Until then three rules hold. A status word moves only with evidence that
names the command. A row of numbers says how to re-check it. A fault leaves
the list when a test proves its rule, and its number is never used again.

## Where the old specification and the product disagree

There are six places. Each is a decision for the owner, and
`spec/open-decisions.md` lists them. The owner settled four of them on 4
December 2026, and two are still open. The other pages are written to the
settled answers and to the defaults. This list says where the old
specification and the product stand today.

1. **How often the loop looks.** Old text: every 2 minutes. Today: every 60
   seconds. Default: 60 seconds (OD-DEL-10).
2. **Time budget.** Old text: 90 minutes on the clock, 60 minutes of model
   time, 3 attempts. Today: 30 minutes of engine time, and nothing counts
   attempts. Settled: 30 minutes for each attempt, 3 attempts, then
   `needs you` (OD-DEL-5).
3. **What steers selection.** Old text: status on the GitHub project board.
   Today: labels on issues. Settled: labels steer, and dev-org keeps the
   board true as a display (OD-BOARD-1).
4. **Board columns.** Old text: Ready, In progress, Blocked, In review,
   Done. Today: Todo, In Progress, Done, and nothing keeps them up to date.
   Default: columns that cover every state (OD-BOARD-9).
5. **Isolation of a delivery.** Old text: a container for each attempt.
   Today: a git worktree, with the engine as the operator's user. Settled:
   the worktree; the missing container is a written, accepted risk
   (OD-DEL-2).
6. **Who merges.** Old text: a person; no agent merges. Today: a shell
   script merges green pull requests under the operator's login. Settled:
   dev-org merges its own pull requests, complete, green and up to date,
   under its own identity. A pull request from the owner's own session
   waits for a merge by hand. Changes in a protected class, such as the
   specification, the merge rules or CI, need the operator (DEL-R22,
   OD-GIT-2).

Supervision goes with the last choice: keeping the loop alive, noticing
quiet work, pausing when a provider refuses, and merging. DEL-R16 makes it
part of the product. Who merges is settled above. What keeps the loop alive
(OD-DEL-7) and whether supervision actions are events (OD-LOG-3) are still
open. Today: the script of steps 1 and 12 keeps the loop
alive and merges. The loop itself notes quiet work once and shows it as
`quiet` (DEL-R18), yet the script still stops the whole loop after a long
silence. Nothing pauses the loop.
