"""A retry is told which checks failed last time (issue #944).

An attempt that continued a failed draft (issue #942) knew nothing of why the
draft failed, so the engine could spend its time elsewhere and fail the same
way. Now the failed attempt records its failed checks and tests, each with its
first error line, and the retry's prompt names them and asks for them first.

The record lives beside the repository's own git data, keyed by branch, so it
outlives the attempt's worktree and local branch. It is never committed.
This module is pure policy over the runner's git call and its check results.
"""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.carry_over import MAX_FAILING_TESTS
from dev_org.core.merge.ci.ci_reason_lines import MOST_LINES
from dev_org.core.merge.drafts import ready_on_ci_round
from dev_org.model.results.junit_results import failures
from dev_org.model.results.verdicts import SKIPPED_HERE

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.board.lifecycle import AttemptOutcome


def _record_path(git: Callable[..., str], branch: str) -> pathlib.Path:
    """Where the failures of ``branch``'s last attempt are kept."""
    common = pathlib.Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    return common / "dev-org-retry" / f"{branch.replace('/', '__')}.json"


def skipped_criteria(outcome: AttemptOutcome | None) -> list[dict[str, str]]:
    """Each criterion whose named test this machine skipped, with its evidence line (issue #1647).

    The retry is told the test was skipped, not missing, so it does not
    hunt for a test that exists.
    """
    evidence = outcome.evidence if outcome is not None else ()
    return [
        {"kind": "skipped", "name": str(item.n), "error": item.evidence}
        for item in evidence
        if item.evidence.startswith(SKIPPED_HERE)
    ]


def save(
    git: Callable[..., str],
    branch: str,
    verification: dict[str, object],
    outcome: AttemptOutcome | None = None,
) -> None:
    """Keep this attempt's failures, and its skipped criteria, for the retry that continues ``branch``."""
    path = _record_path(git, branch)
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = failures(verification) + skipped_criteria(outcome)
    path.write_text(json.dumps(kept, indent=2) + "\n")


def load(git: Callable[..., str], branch: str) -> list[dict[str, str]]:
    """The failures the last attempt on ``branch`` kept, or none."""
    try:
        data = json.loads(_record_path(git, branch).read_text())
    except OSError, ValueError:
        return []
    if not isinstance(data, list):
        return []
    return [{k: str(v) for k, v in item.items()} for item in data if isinstance(item, dict)]


def clear(git: Callable[..., str], branch: str) -> None:
    """Forget ``branch``'s failures once a retry has passed its checks."""
    _record_path(git, branch).unlink(missing_ok=True)


def _shown_and_skipped(found: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """The failures the retry's text shows, checks before the first few tests, and the skipped criteria."""
    named = [item for item in found if "name" in item]
    checks = [item for item in named if item.get("kind") not in {"test", "skipped"}]
    tests = [item for item in named if item.get("kind") == "test"]
    skipped = [item for item in named if item.get("kind") == "skipped"]
    return checks + tests[:MAX_FAILING_TESTS], skipped


def prompt(found: list[dict[str, str]]) -> str:
    """The paragraph a retry's prompt gains: what failed last time, to fix first."""
    if not found:
        return ""
    lines = [
        "",
        "",
        "## What failed last time",
        "",
        (
            "This attempt continues earlier work whose checks failed. Fix these first, "
            "before any other work, and run them again to show they pass:"
        ),
        "",
    ]
    shown, skipped = _shown_and_skipped(found)
    lines += [f"- {item['kind']} `{item['name']}`: {item['error']}" for item in shown]
    if skipped:
        lines += ["", "These criteria's tests exist; this machine skipped them, and CI decides them:", ""]
        lines += [f"- criterion {item['name']}: {item.get('error', '')}" for item in skipped]
    return "\n".join(lines) + "\n"


def note(git: Callable[..., str], branch: str, continued_pr: str | None) -> str:
    """The retry paragraph for ``branch``: what its last attempt kept, and its open draft's red CI.

    A red draft the loop closed still leaves its branch, and the next attempt
    continues that work, so it is told what failed even with no open draft
    (PR #5288, issue #5214: the retry changed nothing and went red again).
    """
    ci = ci_failures(continued_pr) if continued_pr else []
    return prompt(load(git, branch) + ci)


def ci_failures(pr: str) -> list[dict[str, str]]:
    """The CI checks that failed on the draft ``pr`` while it waited on CI (issue #1322).

    Each names the lines of its job log that say what failed (issue #5151);
    a check whose log could not be read is only "failed on CI".
    """
    reasons = ready_on_ci_round.WAITING.red_reasons(pr)
    return [
        {"kind": "check", "name": name, "error": _ci_error(reasons.get(name, []))}
        for name in ready_on_ci_round.WAITING.red(pr)
    ]


def _ci_error(lines: list[str]) -> str:
    """The words "failed on CI", then at most :data:`MOST_LINES` of the log's failure lines, one per row."""
    shown = "".join(f"\n  - `{line}`" for line in lines[:MOST_LINES])
    return f"failed on CI:{shown}" if shown else "failed on CI"
