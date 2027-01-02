# The board and pull request adapters

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

Everything dev-org does to the outside world, such as moving an issue or opening
a pull request, goes through this folder. The rest of dev-org asks through the
contracts in `protocol.py` and never learns which service answers.

## Files that reach a real service

- `github/`: the GitHub adapter; read [its own guide](github/AGENTS.md) first.
- `board_read/reads.py`, `board_read/kept_copy.py`, `board_read/closed_keep.py`, `board_read/read_backoff.py`: the loop's reads of open issues, the last good read it falls back to, the records it keeps of tasks that closed, and one live read a cycle with a wait after a rate limit.
- `board_read/expert_reads.py`, `board_read/inbox_keep.py`, `board_read/trust_reads.py`, `board_read/branch_reads.py`: the line counts of the guides an issue names, the store of each outside issue a read marked, who set `ready` or edited the text since, and the files each pushed `devorg/` branch without a pull request changed.
- `dependency_reads.py`, `dependency_batch.py`: the state of issues another issue depends on, all asked of GitHub in one query when it answers.
- `github_sent_back.py`: whether a reviewer or a conflict sent a pull request back.
- `github_ci_handback.py`: a pull request's failed checks, for the loop to act on.
- `pr_ready.py`: takes a pull request out of draft and confirms it.
- `pr_shots/__init__.py`: before and after pictures of the view on a pull request.
- `pr_shots/base.py`: the commit "before" is drawn from, where a pull request's head leaves main.
- `pr_shots/text.py`: the words of the description's "Before and after" section that shows those pictures, and its rewrite for each new head; `pr_shots/demos.py`: the approved demo's beside them; `pr_shots/screens.py`: a project's listed screens, their changed pairs placed under "Before and after" in the description; `pr_shots/textshot.py`: what a command prints, as a terminal picture.
- `pr_shots/compose.py`: one picture per changed screen, the whole window red before on the left and green after on the right, with boxes round the changes; `pr_shots/cells.py`: finds those changes in the screens' text, cell by cell.
- `conflict_hunks.py`: finds conflicting lines by a trial rebase in a scratch clone.
- `scenario/`: drives the scenario run's test project; `board.py` resets it, `watch.py` follows a case.
- `ssh_host.py`: runs a script on, or copies a file to, another machine.
- `redmine.py`, `redmine_http.py`: the Redmine adapter, and the client that reads and updates a real server's issues; its in-memory client is for tests.

## Files that stand in for one

- `board_dir.py`: a board kept as files, chosen by `DEVORG_BOARD_DIR`.
- `github_dir.py`: pull requests and a remote as files, by `DEVORG_GITHUB_DIR`.
- `engine_script.py`: a scripted engine, no model, by `DEVORG_ENGINE_SCRIPT`.
- `clock.py`: the time; real unless `DEVORG_CLOCK` sets it.
- `local.py`: a small board in local files, for work without a hosted board.
- `outside_agents/a2a.py`: outside agents; it records messages and opens no connection yet.

## Files both kinds share

- `protocol.py`: the contract, promised in `contracts/gateway.md`.
- `service.py`: `GatewayService`, which asks the policy before it acts.
- `migration.py`, `once_claims.py`: moving issues between boards, with a preview first, and a claim file per write, so two passes never file the same issue.
- `__init__.py`, `board_read/__init__.py`, `scenario/__init__.py`, `outside_agents/__init__.py`: the folders' public names, if any.

## Rules for a change

- Publishing, opening and merging go through `GatewayService`, which asks the
  policy first. Opening and arming a merge also check ownership and are journaled.
- A changed contract changes every adapter that offers it, stand-ins included.
- Take the `gh` runner as an argument (`GhRunner`); never import credentials.
- Keep a branch's head under a tag before deleting it (`src/dev_org/adapters/gateway/github/tests/test_nothing_lost.py`).

## What it may use

Only what `uses` in `module.toml` lists; `tests/test_architecture.py` checks it.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-fix-upward-import](../../../../skills/dev-org-fix-upward-import/SKILL.md)
