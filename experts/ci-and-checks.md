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

## Skills

- dev-org-delivery-verification: the gate that catches what lint misses.
- dev-org-delivery-repair: when continuous integration is red.
- dev-org-command-wiring: a command or hook that is not wired in.
- dev-org-flow-diagnosis: when one issue keeps failing its checks.

## Does not cover

Merging and the board belong to [github-and-merge](github-and-merge.md).
