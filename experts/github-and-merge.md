# Domain expert: GitHub and merging

A domain expert works across modules (MOD-R8 in the
[specification](../dev-org-specification.md)). It is thin: it says what it
owns and which skills it loads, and the skills hold the steps.

## Covers

- Pull requests from open to merged: their form, their checks, their merge.
- Branches and rebases onto main, conflicts with main, and rescued work.
- Issues and epics on the board, and the links between issues and pull
  requests.
- Modules: `src/dev_org/adapters/gateway/` (the GitHub adapter) and the merge
  steps
  of `src/dev_org/core/`.

## Skills

- dev-org-delivery-verification: the gate before a pull request opens or merges.
- dev-org-delivery-repair: a red, blocked, half-finished or aborted delivery.
- dev-org-conflicts-and-rescue: a pull request that conflicts with main.
- dev-org-issue-splitting: epics, slices, and keeping an epic open.
- dev-org-backlog: the board as the one home of the plan.

## Does not cover

Continuous integration's own jobs belong to [ci-and-checks](ci-and-checks.md).
