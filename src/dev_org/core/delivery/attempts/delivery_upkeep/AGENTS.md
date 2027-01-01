# The delivery's housekeeping

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

This folder cleans up what deliveries and their test runs leave behind, and
checks the working copy and its scratch space. It sits apart from the runner
in `core/delivery/steps/delivery/` (issue #5306), so the loop's door can reach the sweeps
without reaching everything the runner reaches.

## What is here

- `__init__.py`: says why the housekeeping lives apart from the runner.
- `checkout.py`: where the shared delivery checkout lives (ADR-DEV-020).
- `generators.py`: the scripts that print a generated block into a page, and those redrawn on main.
- `pytest_slots.py`: which test run folders are finished, and how full /tmp's file slots are.
- `pytest_sweep.py`: removes the test runner's old run folders from the temporary disk.
- `scratch.py`: measures the scratch disk and /tmp, warns or pauses, and cleans dead scratch.
- `sweep.py`: removes the worktrees of closed issues, keeping loose work under a tag first.
- `module.toml`: the module's name and the modules its code may import.

## What it may use

Only the modules listed under `uses` in `module.toml`: `core/board/loop/keep.py`, which
keeps loose work before a worktree goes, and `foundation/state/forms.py`, which names
every folder dev-org keeps. `tests/test_architecture.py` refuses any other
import. Callers pass in git runners and board questions (ADR-DEV-012).

## Running its tests

`uv run pytest src/dev_org/core/delivery/attempts/delivery_upkeep/tests/test_workspace_sweep.py src/dev_org/core/delivery/attempts/delivery_upkeep/tests/test_pytest_sweep.py src/dev_org/core/delivery/attempts/delivery_upkeep/tests/test_delivery_scratch.py tests/test_delivery_generators.py tests/test_delivery_upkeep_guide.py`

## Rules

- No file here passes 800 lines; new code goes in a new small file.
- Nothing here imports `dev_org.core.delivery.steps.delivery`; the runner imports this folder.
- Removal never loses work: loose work is kept under a tag before a worktree goes.

## Skills it loads

- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../../../skills/dev-org-delivery-verification/SKILL.md)
