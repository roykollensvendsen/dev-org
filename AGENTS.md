# Agent work in the dev-org repo

These are short, repository-specific working rules. The requirements on architecture, mandates, and delivery are in the [system specification](dev-org-specification.md); the practical workflow is in the [work protocol](docs/development/work-protocol.md).

## The aim behind every change

Over time the code should get easier to read and easier to change. The owner set this as the overall aim on 25.12. Every delivery, review and cleanup is judged by it, and the quality grades only measure it.

- **Easy to change** means a change stays local: few modules can be reached from the one you edit, and code that changes often is not something many others lean on.
- **Easy to read** means short functions with few branches, files small enough to keep in your head, names that say what the code does, and diagrams that match the code.
- A change that improves a number but makes the code no easier to read or change is not an improvement. The doors of 24.12 were an example: they moved imports through pass-through modules, and the system got harder to follow. Leave such a change out, or say plainly in the PR what it costs.
- A change that makes code clearly easier to understand is worth making, even when no grade moves.

- Write all content in English: documentation, commit messages, code comments, and replies. English never needs the joined a-e, the slashed o, or the ringed a, and `tests/test_english_only.py` fails a commit that brings one of them into a tracked file. Do not leave a Norwegian phrase behind in a file you touch, even one you did not write.

- Name the thing you mean, always. A bare `#447` is ambiguous, so write `issue #447` or `PR #447` (or `GH-447` for the issue) on every reference in chat, commit messages, PR bodies, and reports. When a delivery connects the two, name both: `PR #449 (issue #450)`. States have fixed verbs too: an issue is `open`/`closed`, a pull request is `open`/`draft`/`merged`/`closed` — never say "merged" about an issue or "issue" about a pull request. If you are not sure whether something is an issue or a PR, check with `gh` before writing it, and say so when it matters to the reader (for example, "the PR's checks" vs "the issue's labels").

- Merge your own non-protected PRs as soon as their checks are green; never queue them for Roy or hold them for a "merge wave". The night watch merges green non-protected PRs mechanically; a day-time agent does the same with its own PRs. Only protected class (dev-org-specification.md, spec/**, suite/**, generations/**) waits for Roy's hand, and even then say it is waiting and give the exact command. A docs-only PR (no src/, tests/, pyproject.toml, uv.lock or workflow change) still needs its checks green and its English gate to pass, but nothing in the full suite that cannot be affected by a .md change is worth waiting for beyond that.

- State the intent first in every commit message and pull request, following the section "Issues, commits and pull requests" below: what the change is for and where it stood before, in words somebody who has never seen this project could follow. No file name, setting, or abbreviation before that sentence is explained. The `write-commit` skill has the detail; `scripts/readable.py` warns when the body gets hard to read. A body opens on that intent and never claims the checks passed (CI reports those on the same page). One commit is one change, and the type follows what changed, never who made it: a change to tests only is `test`, to documents only `docs` (GIT-R5, GIT-R6).

- Never touch tmux: never `tmux kill-server`, `tmux kill-session`, `pkill`, or `kill -9` against anything that could be a tmux server, client, or its child processes. dev-org and the operator's workspace run inside the shared tmux server; killing the server destroys every session on it, including the operator's working flat and the delivery loop's views, and the server cannot always be told apart from a session by name or pattern (the Dec 2026 282-cleanup killed it this way). A stale delivery session is left alone and reported as an issue, never killed by pattern. When a test needs an isolated server, point `TMUX_TMPDIR` at throwaway state instead (issue #330).

- Anchor changes in a backlog issue with acceptance criteria. If the issue is not ready, clarify the criteria, dependencies, or contracts before implementation.
- Plan before building, every time: when a change crosses a layer, touches how the rig operates, or is more than one small delivery, the sequence is specification first (does this belong in dev-org-specification.md? if so, open the spec PR and let the operator merge it first), then epic and slices on the board (type:epic + `Part of epic #N` children with acceptance criteria, and a `## Depends on` list in delivery order), then small runnable PRs. Never jump from "this needs fixing" straight to code; Roy has twice had to ask for the plan that the board and the spec already require.
- Learn from every failure class: when work stopped or was fixed by hand (a missing config, a dead watch, a hung tool, a blocked retry), make sure a guard or regression test on the next main carries the fix, and say so in the delivery report — the organization must self-heal, per the spec.
- Read the relevant parts of the specification and map the affected modules, data owners, interfaces, and verification before splitting up or starting parallel work.
- Prefer small, runnable end-to-end deliveries. The MVP is a modular monolith; do not create a new service or abstraction without a documented need and real consumers.
- Do not let concurrent workers edit the same files or change the same contract without coordination. Designate one temporary responsible for a shared contract, agree compatibility and test first, and let others work against the contract with test doubles.
- Use isolated working copies/branches for parallel deliveries. Integrate small changes often, and verify the combination to be merged with the project's documented checks.
- Delete a branch after its PR is merged: locally in the working copy, and on the remote if GitHub has not already removed it. A merged branch left behind is dead weight that the next worker has to tell apart from live work.
- Run `dev-org check` before opening or updating a pull request; it runs the same fast checks CI runs. Report which checks actually ran and their result, and do not claim something is verified without evidence. `dev-org check` also installs the repository's `pre-commit` hook, which refuses a commit made directly in the main checkout: do the work in an isolated `git worktree` and open a pull request from there, and only the shared `CHANGELOG.md` and specification converge on main.
- If a dependency, test resource, or interface blocks the work, record the concrete obstruction and propose the smallest clarification. Do not create a competing contract or hide a blockage with a stopgap.
- In the delivery report state the change, the affected contracts, the checks that actually ran, the result, and the remaining risk. Do not claim something is verified without evidence.
- Use the [skill for parallel dev-org work](skills/dev-org-parallel-work/SKILL.md) for tasks across modules or work done at the same time by several agents.
- Use the [skill for verifying a delivery](skills/dev-org-delivery-verification/SKILL.md) before opening or merging a delivery's PR — the checks that catch a broken or half-finished delivery that lint alone misses.
- Use the [skill for conflicts and rescue](skills/dev-org-conflicts-and-rescue/SKILL.md) when a pull request conflicts with main, or when a closed draft or leftover branch holds work that nearly made it: it sorts the conflicts that need no judgement from those that need a fresh delivery.
- Use the [skill for flow diagnosis](skills/dev-org-flow-diagnosis/SKILL.md) when the merge rate falls, drafts pile up, or one issue keeps failing: measure the trace and the transcripts before concluding, and turn each cause into a lesson issue.
- Use the [skill for dev-org's own questions](skills/dev-org-self-questions/SKILL.md) when a question from the owner has led to an issue: add the question there, in the pull request that closes the issue, so the daily session asks it from then on.
- Use the [skill for documentation maintenance](skills/dev-org-doc-maintenance/SKILL.md) when you change the specification, acceptance requirements, work protocols, or architecture diagrams.
- Use the [skill for backlog and epic management](skills/dev-org-backlog/SKILL.md) when splitting an epic, closing an issue another issue names as its epic, or writing any plan that describes future issues. The board is authoritative; the plan is never restated as a parallel task list in Git.
- Use the [skill for architecture decisions](skills/dev-org-architecture/SKILL.md) when a change crosses a layer boundary, introduces an adapter/port/service, moves code between modules, or asks whether a design is well-placed.
- Use the [skill for splitting by responsibility](skills/dev-org-responsibility-split/SKILL.md) when a module has more than one job (extra jobs in the Quality view, a file over 800 lines, a job sentence that needs "and"): it finds the jobs and moves one per pull request without changing behaviour.
- Use the [skill for moving tests and documents into a module](skills/dev-org-move-tests/SKILL.md) when moving files out of the shared `tests/` folder or specification, or changing how a pull request chooses its tests: measure first, keep the CI rule to the standard library, and move a layer at a time with a command.
- Use the [skill for breaking an import cycle](skills/dev-org-break-import-cycle/SKILL.md) when a module is in a cycle: move the shared part down, or invert the one import that closes it.
- Use the [skill for fixing an upward import](skills/dev-org-fix-upward-import/SKILL.md) when a lower layer imports a higher one: a protocol in the lower layer, with the caller choosing the adapter (ADR-DEV-012).
- Use the [skill for reducing complexity](skills/dev-org-reduce-complexity/SKILL.md) when a function has complexity over 10: extract a function, use guard clauses, or a table instead of a branch chain.
- Use the [skill for shortening arguments](skills/dev-org-shorten-arguments/SKILL.md) when a function takes too many arguments or a flag: a parameter object, or two functions instead of the flag.
- Use the [skill for design patterns and smells](skills/dev-org-patterns/SKILL.md) before introducing a pattern, port, factory or wiring module, or when a quality measure flags a smell: problem first, pattern second, and two real users before any new abstraction.
- Use the [skill for terminal view responsiveness](skills/dev-org-tui-responsiveness/SKILL.md) before changing `src/dev_org/entries/tui/` or setting `likeness:ok`: measure on the real trace, press Enter on every screen, and keep every key within 0.2 s.
- Use the [skill for running a hub on another machine](skills/dev-org-hub-deploy/SKILL.md) to set up, upgrade, restart or check a hub that runs somewhere other than your own machine, until `dev-org deploy` and `dev-org upgrade` do it.
- Use the [skill for starting a project](skills/dev-org-start-project/SKILL.md) when somebody has an idea for a new project, or a paused start must carry on: one question in each message, an early draft, a specification whose every requirement belongs to an epic, and a trial delivery before the loop starts.
- Use the [skill for walking through the terminal view](skills/dev-org-tui-walkthrough/SKILL.md) after a view change lands or when the view confuses its reader: use it in a real terminal, look at pictures of the screen, and file what misleads as `ux-walk` issues whose PRs wait for the owner.
- Use the [skill for pull request pictures](skills/dev-org-pr-pictures/SKILL.md) when a pull request changes what a screen, web page or program window shows: take before and after pictures of whole windows, mark what changed, and keep them where they outlive the branch.

## Issues, commits and pull requests

One way to write each, for people's sessions and for dev-org alike. The rules
are in the specification; this list points to them and copies nothing.

- **Pull request:** [the template](.github/pull_request_template.md), the layout of GIT-R13 in [the commits and pull requests page](spec/surfaces/commits-and-pull-requests.md). It opens with `## Intent` in plain words, and ends with `Closes #N`, `Part of #N, which stays open.` or `No issue: <reason>`.
- **Commit message:** the [`write-commit`](.claude/skills/write-commit/SKILL.md) skill, and the message table of GIT-R3. It ends with the trailers of GIT-R7: `Issue:` when there is one, `Engine:`, `Model:`, and one `Session:` per session.
- **Issue:** [the slice template](.github/ISSUE_TEMPLATE/slice.md), read by the grammar of BOARD-R4 on [the board page](spec/surfaces/board-and-issues.md). Only `## Depends on` orders issues, and it names issues, never pull requests.
- **Words:** a word a newcomer would not know is explained at first use, or linked to its entry in [the word list](spec/vocabulary.md), with its full address in a pull request or an issue, as `https://github.com/roykollensvendsen/dev-org/blob/main/spec/vocabulary.md#attempt`.
- **No tool's signature:** no "Generated with" line, no co-author line for a tool, no link to a tool's session page. Who made a change is said once, in the trailers and the `Made by:` lines. This repository's `.claude/settings.json` turns the signature off for Claude Code.
- **Checks:** the `commits` and `pr-body` jobs of CI check the form and only warn on the prose (GIT-R30), warning only while they are new; the `commit-msg` and `pre-push` hooks run the commit checks before anything leaves the machine, and `python scripts/check_pr_body.py --file body.md` checks a body before `gh pr create --body-file body.md`.

## Architecture: check before you build

The rules below are enforced mechanically by `tests/test_architecture.py` and
recorded in ADR-DEV-011 and ADR-DEV-012. They fail CI on every push, so a
violation is a red test, not a review comment.

- **Placement follows responsibility, never the issue or delivery group**
  (ADR-DEV-011): a concrete adapter belongs in `gateway/` or `agents/`,
  never in `core/`. `core/` holds lifecycle and policy services, and may
  define adapter *protocols*.
- **The core depends on contracts, never on concrete adapters**
  (ADR-DEV-012): `core/` may import `agents.protocol` or `gateway.protocol`,
  never `agents.acp` or `gateway.github`. Choosing which engine or
  adapter to run is the caller's job (the CLI, a config, a factory). The
  module graph has no import cycles.
- **An interface never imports an adapter** (epic #3322): an interface
  (`commands/`, `tui/`, `voice/`, `rest/`, `mcp/`) must not import an
  adapter (`agents/`, `gateway/`, `providers/`, `runtime/`); it reaches the
  adapter through a front door in the core instead.
  `tests/test_interfaces_import_no_adapter.py` fails CI when a non-test
  interface file imports one.
- **A new abstraction needs a documented need and real consumers**
  (specification 3.3): do not create a port, service, or adapter for one
  hypothetical user.
- **Every path dev-org keeps is defined once, in `dev_org.foundation.state.forms`**
  (GEN-R37): take a folder from `forms.state_dir()`/`forms.config_dir()`
  rather than working it out from `Path.home()` or an `XDG_*` folder.
  `tests/test_architecture_folders.py` fails a module that builds one itself.
- **A page printed from the code is redrawn on main, never by a delivery**
  (issue #4315, which withdraws the rule of issue #2129): the module list in
  `docs/design/module-map.md` and the layer diagram in
  `docs/architecture/layers-and-imports.md` are drawn by the loop's upkeep
  (`uv run python scripts/layer_diagram.py --upkeep`) in one pull request.
  A delivery that adds a module or changes an import leaves both pages
  alone; the checks still refuse a broken layer rule or a wrong `module.toml`.

Ask these questions before every change, and stop if any answer is unclear:

1. Does this change cross a layer boundary (core <-> agents <-> gateway
   <-> state)? Which layer owns the decision it makes?
2. Does the core now know *how* an engine or adapter works, or only *what*
   it must offer?
3. Is this coordination in the place that has the context for it — or did
   it land next to the code it touched, like the adapter that sat in core/
   because it shared an issue?
4. Is this a new abstraction with at least two real or simulated users, or
   a premature port?
