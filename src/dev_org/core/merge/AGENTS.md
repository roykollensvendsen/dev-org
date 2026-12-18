# The merge step

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

The merge step decides whether an open pull request may be armed for
GitHub's auto-merge, one at a time, behind deterministic gates. It never
implements a change itself. The module map
([docs/design/module-map.md](../../../../docs/design/module-map.md)) gave it
this folder (slice M1, issue #1637).

## What is here

- `__init__.py`: the package's public names; callers import from
  `dev_org.core.merge`, never from `dev_org.core`.
- `model.py`: the status, the pull request, the policy, the state and its store.
- `conflicts.py`: `classify_conflict` and `ConflictResolutionGateway`, how a
  conflicted pull request is sorted and repaired.
- `service.py`: the service that runs the gates and arms a merge.

## What it may use

The modules listed under `uses` in `module.toml`; GitHub only through the
gateway contract, never a concrete adapter (ADR-DEV-012).

## Rules

- No file here passes 800 lines; new code goes in a new small file.
- `core/__init__.py` never re-exports a merge name
  (`test_core_does_not_re_export_merge`).
- Behaviour changes need their own issue; a move changes no behaviour.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-conflicts-and-rescue](../../../../skills/dev-org-conflicts-and-rescue/SKILL.md)
