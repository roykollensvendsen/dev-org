# The jobs of the gateway package

The gateway package (`src/dev_org/adapters/gateway/`) is the only path dev-org takes to
the outside world. The module map counts it among the modules that do more
than one job. Following the skill for splitting by responsibility, this note
names each job in one sentence, without "and", with the files that do it
(issue #4094, epic #1608). The folders `github/` and `board_read/` already
have their own folder and guide, so they are left out.

Each later pull request moves one job into its own folder, with no change in
behaviour.

| Job | Files |
| --- | --- |
| It states the contract every board adapter offers. | `protocol.py` |
| It asks the policy before an outside action. | `service.py` |
| It reads the state of the issues an issue depends on. | `dependency_reads.py`, `dependency_batch.py` |
| It tells the loop why a pull request was sent back. | `github_sent_back.py`, `github_ci_handback.py` |
| It takes a pull request out of draft. | `pr_ready.py` |
| It finds conflicting lines by a trial rebase. | `conflict_hunks.py` |
| It puts pictures of the view on a pull request. | `pr_shots/` |
| It drives the test project of the scenario run. | `scenario/` |
| It reaches another machine over SSH. | `ssh_host.py` |
| It claims one write for one pass, so two passes never file the same issue. | `once_claims.py` |
| It stands in for a hosted service with local files. | `board_dir.py`, `github_dir.py`, `engine_script.py`, `local.py` |
| It tells the time, which a setting may fix. | `clock.py` |
| It keeps a board on Redmine. | `redmine.py`, `redmine_http.py` |
| It moves issues from one board to another. | `migration.py` |
| It claims a write once, so two passes never file the same issue. | `once_claims.py` |
| It records messages to agents outside dev-org. | `outside_agents/a2a.py` (moved by issue #4094) |
| It names the package's public parts. | `__init__.py` |

## The first move

The adapter for outside agents (`a2a.py`, the agent-to-agent protocol) was
the smallest separate job: one file, one import from the state layer, and
two tests. It now sits in `outside_agents/`, with its own `module.toml`, so
the module list shows it as `dev_org.adapters.gateway.outside_agents`. The old address
`dev_org.adapters.gateway.a2a` is gone; every import names the new one.
