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
- `service.py`: `MergeService`, which wires the steps below together and
  holds the gateway, the policy and the durable state.
- `gates.py`: `Gates`, the checks that decide whether one pull request may
  be armed; they only decide, never act (slice M2, issue #2185).
- `conflict_pass.py`: `ConflictPass`, the step that repairs one conflicted
  own pull request per pass, by regenerating machine-written files or
  closing one whose conflict touches code main removed.
- `arm_every.py`: `ArmEvery`, the service's step that arms every gated pull
  request in one pass; it calls the conflict files below.
- `partial_release.py`: `PartialRelease`, the service's step that releases a
  stale partial draft (a draft dev-org opened but did not finish): it tags the
  work, closes the draft and lets the issue be picked again (issue #2079).
- `conflict_give_up.py`: closing a pull request sent back `RETURN_LIMIT` times for one conflict.
- `conflict_release.py`: releasing a conflicted pull request that holds files
  a ready issue needs.
- `conflict_resolve.py`: handing a pull request the merge pass cannot update
  on to the conflict step, or back to its engine with the hunks.
- `likeness_hold.py`: naming a long likeness-check wait once in the needs view (issue #3798).
- `superseded.py`: closing an open pull request whose issue another merged
  pull request already delivered, with a comment naming it, its branch kept
  (issue #3261).
- `front.py`: `MergeFront`, the merge commands' one door to GitHub (issue #3510).
- `review_ask.py`: telling the owner that a pull request waits for a review its
  risk class needs, and taking that hold off once the review is there (issue #2679).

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
