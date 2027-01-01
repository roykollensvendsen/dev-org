# The merge step

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

The merge step decides whether an open pull request may be armed for
GitHub's auto-merge, one at a time, behind deterministic gates. It never
implements a change itself. The module map
([docs/design/module-map.md](../../../../../../docs/design/module-map.md)) gave it
this folder (slice M1, issue #1637).

## What is here

- `__init__.py`: the public names; callers import `dev_org.core.merge.steps.merge`, never `dev_org.core`.
- `model.py`: the status, the pull request, the policy, the state and its store.
- `conflicts.py`: `classify_conflict` and `ConflictResolutionGateway`, sorting and repairing a conflict.
- `service.py`: `MergeService`, wiring the steps below; it holds the gateway, the policy and the state.
- `gates.py`: `Gates`, the checks that decide whether one pull request may
  be armed; they only decide, never act (slice M2, issue #2185).
- `protected_approval.py`: whether the operator's approval of a protected PR still holds after a push (issue #5976).
- `conflict_pass.py`: `ConflictPass`, repairing or closing one conflicted own pull request per pass.
- `arm_every.py`: `ArmEvery`, arming every gated pull request in one pass; it calls the conflict files below.
- `verdict_memory.py`: `VerdictMemory`, judging only new or changed pull requests, and those first (issue #6683).
- `partial_release.py`: `PartialRelease`, the service's step that releases a
  stale partial draft (a draft dev-org opened but did not finish): it tags the
  work, closes the draft and lets the issue be picked again (issue #2079).
- `conflict_give_up.py`: counting how often the merge pass sends a pull
  request back for the same conflict, and closing it after `RETURN_LIMIT`.
- `conflict_release.py`: releasing a conflicted PR holding files a ready issue needs.
- `conflict_resolve.py`: handing a pull request the merge pass cannot update
  on to the conflict step, or back to its engine with the hunks.
- `conflict_on_main.py`: closing a conflicted PR main already carries (issue #5074).
- `conflict_duplicate.py`: closing a conflicted diagnosis PR whose issue a merged PR delivered (issue #5277).
- `conflict_restart.py`: closing an own PR no step could take, issue restarted.
- `likeness_overdue.py`, `human_overdue.py`: naming a long wait for the likeness check, or for a person under needs:human, in Needs you (#3798, #5704).
- `move_recheck.py`: whether a PR was last checked before the layer-folder move, so it gets new checks first (issue #6686).
- `superseded.py`: closing an open PR another merged one delivered, branch kept (issue #3261).
- `auto_merged.py`: the `pr.merged` of a PR GitHub's auto-merge merged (issue #4380).
- `merged_record.py`: the one `pr.merged` and merged comment every merge leaves (issue #5544).
- `hand_merged.py`: the merge record of a PR the operator merged by hand (issue #5544).
- `front.py`: `MergeFront`, the merge commands' one door to GitHub (issue #3510).
- `review_ask.py`: asking for a review a PR needs, lifting that hold, asking again after a fix (#2679, #4965).

## What it may use

The modules listed under `uses` in `module.toml`; GitHub only through the
gateway contract, never a concrete adapter (ADR-DEV-012).

## Rules

- No file here passes 800 lines; new code goes in a new small file.
- `core/__init__.py` never re-exports a merge name
  (`test_core_does_not_re_export_merge`).
- Behaviour changes need their own issue; a move changes no behaviour.

## Skills it loads

- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-conflicts-and-rescue](../../../../../../skills/dev-org-conflicts-and-rescue/SKILL.md)
