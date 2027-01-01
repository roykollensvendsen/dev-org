# The GitHub adapter

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

One job: talk to GitHub as the dev-org-app installation. It implements the
board, pull request and merge contracts the core defines in
`dev_org.model.contracts.adapter_contracts.gateway` and `dev_org.model.contracts.adapter_contracts.board` against
GitHub's REST and GraphQL APIs, `git` and `gh`. The core never imports it
(ADR-DEV-012); the command line and `dev_org.service.loop.service` choose it.

## What is here

- `client.py`: `GitHubClient`, how dev-org reaches GitHub and nothing more.
- `cut_short.py`: whether an answer GitHub cut short may be read again
  (a read, never a write), and the error text when it stays short.
- `backlog_copy.py`: reads every issue and pull request, open and closed, as backlog backup entries.
- `issue_history.py`: reads all issues by page or those changed since a time, one issue's comments,
  and the calls left, for `dev_org.core.board.store.backlog_import` and the epics' progress lists.
  The app's JWT and short-lived installation token, REST and GraphQL calls,
  and the `git` and `gh` commands. `rebase_taking_main` lives here too.
  The token stays in the gateway; it never reaches the agent process.
- `__init__.py`: `GitHubAdapter`, built on the client and the mixins below:
  issues, labels and the project board. It re-exports every name callers
  import, so `from dev_org.adapters.gateway.github import ...` is stable.
- `pulls.py`: the pull request actions: publish a branch, open, find and
  list pull requests, reviews, merge status, merging, branch deletes and the
  release of a partial pull request.
- `conflicts.py`: a pull request's conflict with main, regenerating the
  generated files on it, and closing one whose code main removed.
- `mend_side.py`: during the conflict rebase, keeping main's side of a
  hand-written hunk that only a mend ("Main is red" fix) changed on main.
- `import_join.py`: joining a Python file whose only clash is both sides' new imports.
- `already_on_main.py`: GitHub's side of stopping an issue whose work is
  already on main.
- `rework_comments.py`: the comments and reviews a rework reads on its pull
  request and issue, and when the head commit was made.
- `module.toml` and `contracts/github-adapter.md`: what the folder provides.
- `ci.py`: a pull request's failed CI jobs and their rerun, with the helpers
  only it imports: `ci_checks.py` (CI's checks on a commit), `pr_diff.py`
  (a pull request's own per-file changes), `main_watch.py` (main's runs,
  merges and the watch's revert), `milestone.py` (one milestone's issues)
  and `plan_change.py` (main's changes to how a draft's checks are chosen).

The sent-back mixin, and the `pr_ready` and `pr_shots` helpers `ci.py` reads,
still live beside this folder in `dev_org.adapters.gateway`; until they move in,
`module.toml` cannot list a checked `uses`.

## Rules for a change here

- A new GitHub call goes through the client's `_api`, `_api_list`,
  `_graphql`, `_run_git` or `_run_gh`; never open a second HTTP or
  subprocess path.
- A branch delete, pull request close or force-push stays in `pulls.py` or
  `conflicts.py`, behind its keep tag (`src/dev_org/adapters/gateway/github/tests/test_nothing_lost.py` guards
  those files).
- No file here passes 800 lines (`tests/test_complexity_ratchet.py`).
- Tests: `src/dev_org/adapters/gateway/github/tests/test_github_adapter.py`, `src/dev_org/core/merge/steps/merge/tests/test_merge_conflicts.py`
  and the tests that import `GitHubAdapter`.
