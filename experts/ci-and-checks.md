# Domain expert: continuous integration and checks

A domain expert works across modules (MOD-R8 in the
[specification](../dev-org-specification.md)). It is thin: it says what it
owns and which skills it loads, and the skills hold the steps.

## Covers

- The jobs continuous integration runs on every push, and `dev-org check`,
  which runs the same fast checks locally.
- Reading a failed run, telling a real failure from a passing hiccup, and
  the checks a delivery runs before its pull request opens.
- Areas: `.github/workflows/`, `.githooks/`, `scripts/` and the guard tests
  under `tests/`.

## Which script decides what a pull request runs

- `scripts/ci_changes.py` (the `changes` job) picks a pull request's tests.
  The rule it loads by path is `src/dev_org/core/delivery/checks/module_tests.py`.
  `scripts/ci_groups.py` only chooses how many groups the full suite splits
  into. Issues keep naming `ci_groups.py` for a change to the test choice
  (issue #6883 did). Open `ci_changes.py` first.
- A test that reads the whole tree belongs to no module, so a narrow pull
  request skips it unless `ci_changes.py` adds it. Today the script adds
  such tests only when a source module is added or removed. It uses
  `LAYER_MAP_TEST` and the patterns in `STRUCTURE_TESTS`. When you add,
  rename or move a whole-tree test, update those names in the same pull
  request, or main can turn red after a merge that was green.
- The workflow pipes `git diff --name-status` into the script. A test that
  checks the workflow's text (`tests/test_ci_module_tests.py`) has to change
  whenever that command changes.

## Skills

- dev-org-delivery-verification: the gate that catches what lint misses.
- dev-org-delivery-repair: when continuous integration is red.
- dev-org-command-wiring: a command or hook that is not wired in.
- dev-org-flow-diagnosis: when one issue keeps failing its checks.

## Does not cover

Merging and the board belong to [github-and-merge](github-and-merge.md).
