# The GitHub adapter

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

One job: talk to GitHub as the dev-org-app installation. It implements the
board, pull request and merge contracts of `dev_org.gateway.protocol` against
GitHub's REST and GraphQL APIs, `git` and `gh`. The core never imports it
(ADR-DEV-012); the command line and `dev_org.service` choose it.

## What is here

- `client.py`: `GitHubClient`, how dev-org reaches GitHub and nothing more.
  The app's JWT and short-lived installation token, REST and GraphQL calls,
  and the `git` and `gh` commands. `rebase_taking_main` lives here too.
  The token stays in the gateway; it never reaches the agent process.
- `__init__.py`: `GitHubAdapter`, built on the client: issues, the project
  board, pull requests, merging and conflict repair. It re-exports every
  name callers import, so `from dev_org.gateway.github import ...` is stable.
- `module.toml` and `contracts/github-adapter.md`: what the folder provides.

The module map (`docs/design/module-map.md`) splits `__init__.py` further,
one responsibility at a time: `board.py`, `pulls.py`, `conflicts.py`.

## Rules for a change here

- A new GitHub call goes through the client's `_api`, `_api_list`,
  `_graphql`, `_run_git` or `_run_gh`; never open a second HTTP or
  subprocess path.
- A branch delete, pull request close or force-push stays in `__init__.py`,
  behind its keep tag (`tests/test_nothing_lost.py` guards that file only).
- No file here passes 800 lines; `__init__.py` is already past it and may
  only shrink (`tests/test_complexity_ratchet.py`).
- Tests: `tests/test_github_adapter.py`, `tests/test_merge_conflicts.py`
  and the tests that import `GitHubAdapter`.
