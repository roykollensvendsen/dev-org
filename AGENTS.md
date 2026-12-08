# Agent work in the dev-org repo

These are short, repository-specific working rules. The requirements on architecture, mandates, and delivery are in the [system specification](dev-org-specification.md); the practical workflow is in the [work protocol](docs/development/work-protocol.md).

- Write all content in English: documentation, commit messages, code comments, and replies. English never needs the joined a-e, the slashed o, or the ringed a, and `tests/test_english_only.py` fails a commit that brings one of them into a tracked file. Do not leave a Norwegian phrase behind in a file you touch, even one you did not write.

- Name the thing you mean, always. A bare `#447` is ambiguous, so write `issue #447` or `PR #447` (or `GH-447` for the issue) on every reference in chat, commit messages, PR bodies, and reports. When a delivery connects the two, name both: `PR #449 (issue #450)`. States have fixed verbs too: an issue is `open`/`closed`, a pull request is `open`/`draft`/`merged`/`closed` — never say "merged" about an issue or "issue" about a pull request. If you are not sure whether something is an issue or a PR, check with `gh` before writing it, and say so when it matters to the reader (for example, "the PR's checks" vs "the issue's labels").

- Merge your own non-protected PRs as soon as their checks are green; never queue them for Roy or hold them for a "merge wave". The night watch merges green non-protected PRs mechanically; a day-time agent does the same with its own PRs. Only protected class (dev-org-specification.md, spec/**, suite/**, generations/**) waits for Roy's hand, and even then say it is waiting and give the exact command. A docs-only PR (no src/, tests/, pyproject.toml, uv.lock or workflow change) still needs its checks green and its English gate to pass, but nothing in the full suite that cannot be affected by a .md change is worth waiting for beyond that.

- A body opens with what the part is for, in plain words, first: what the change is for and where it stood before, in words somebody who has never seen this project could follow. No file name, setting, or abbreviation before that sentence is explained. No body says that checks passed. One commit is one change, and it passes the project's checks alone, because a rebase puts each commit on the main branch by itself. The type follows what changed, never who made it: a change to tests only is `test`, to documents only `docs`. The `write-commit` skill has the detail. The machine checks that refuse a message (`scripts/english.py` and `scripts/imperative.py`) run in the commit hook and in CI, and `scripts/readable.py` warns on a hard-to-read body in the hook; the rules no script measures are kept by the skill and the review.

- Never touch tmux: never `tmux kill-server`, `tmux kill-session`, `pkill`, or `kill -9` against anything that could be a tmux server, client, or its child processes. dev-org and the operator's workspace run inside the shared tmux server; killing the server destroys every session on it, including the operator's working flat and the delivery loop's views, and the server cannot always be told apart from a session by name or pattern (the Dec 2026 282-cleanup killed it this way). A stale delivery session is left alone and reported as an issue, never killed by pattern. When a test needs an isolated server, point `TMUX_TMPDIR` at throwaway state instead (issue #330).

- Anchor changes in a backlog issue with acceptance criteria. If the issue is not ready, clarify the criteria, dependencies, or contracts before implementation.
- Plan before building, every time: when a change crosses a layer, touches how the rig operates, or is more than one small delivery, the sequence is specification first (does this belong in dev-org-specification.md? if so, open the spec PR and let the operator merge it first), then epic and slices on the board (type:epic + `Part of epic #N` children with acceptance criteria, dependencies, and blocked_by in delivery order), then small runnable PRs. Never jump from "this needs fixing" straight to code; Roy has twice had to ask for the plan that the board and the spec already require.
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
- Use the [skill for documentation maintenance](skills/dev-org-doc-maintenance/SKILL.md) when you change the specification, acceptance requirements, work protocols, or architecture diagrams.
- Use the [skill for backlog and epic management](skills/dev-org-backlog/SKILL.md) when splitting an epic, closing an issue another issue names as its epic, or writing any plan that describes future issues. The board is authoritative; the plan is never restated as a parallel task list in Git.
- Use the [skill for architecture decisions](skills/dev-org-architecture/SKILL.md) when a change crosses a layer boundary, introduces an adapter/port/service, moves code between modules, or asks whether a design is well-placed.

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
  never `agents.acp_adapter` or `gateway.github`. Choosing which engine or
  adapter to run is the caller's job (the CLI, a config, a factory). The
  module graph has no import cycles.
- **A new abstraction needs a documented need and real consumers**
  (specification 3.3): do not create a port, service, or adapter for one
  hypothetical user.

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
