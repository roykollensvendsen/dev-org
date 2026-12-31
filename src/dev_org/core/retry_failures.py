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
import re
from typing import TYPE_CHECKING

from dev_org.core import ready_on_ci_round
from dev_org.core.carry_over import MAX_FAILING_TESTS
from dev_org.core.ci_reason_lines import MOST_LINES
from dev_org.core.junit_results import JUNIT_FAILED
from dev_org.core.verdicts import SKIPPED_HERE

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.lifecycle import AttemptOutcome

#: A pytest summary line naming one failed test and its error.
_FAILED_TEST = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)(?:\s+-\s+(.*))?$")
#: A line that reads like an error, the first one wins.
_ERROR_LINE = re.compile(r"error|failed|assert|traceback|exception|timed out", re.IGNORECASE)
#: The most failures a prompt names, so a broken suite does not flood it.
MOST_NAMED = 12


def _first_error_line(tail: list[str]) -> str:
    """The first line of a check's output that reads like an error, else its first line."""
    lines = [line.strip() for line in tail if line.strip()]
    for line in lines:
        if _ERROR_LINE.search(line):
            return line
    return lines[0] if lines else "(no output)"


def _check_failures(result: object) -> list[dict[str, str]]:
    """One failed check followed by the tests its output names; nothing when it passed or is malformed."""
    if not isinstance(result, dict) or result.get("passed"):
        return []
    raw_tail = result.get("tail")
    tail = [str(line) for line in raw_tail] if isinstance(raw_tail, list) else []
    check = {"kind": "check", "name": str(result.get("command", "")), "error": _first_error_line(tail)}
    matches = [match for line in tail if (match := _FAILED_TEST.match(line.strip()))]
    return [
        check,
        *({"kind": "test", "name": m.group(1), "error": m.group(2) or "(no message)"} for m in matches),
    ]


def failures(verification: dict[str, object]) -> list[dict[str, str]]:
    """The failed checks and tests of one verification, each with its first error line."""
    raw = verification.get("results")
    results = raw if isinstance(raw, list) else []
    found = [item for result in results for item in _check_failures(result)]
    if found and not any(item["kind"] == "test" for item in found):  # a count-only summary (issue #1175)
        found += junit_failures(verification) or located_failures(results)
    return found[:MOST_NAMED]


#: pytest's closing count when it counted a failed or errored test, as ``1 failed`` (issue #5567).
#: A linter's ``Found 1 error.`` counts no test (issue #6329).
_PYTEST_COUNTED = re.compile(r"(?<!Found )\b[1-9]\d* (?:failed|errors?)\b")
#: A traceback's location line, as ``tests/test_x.py:310: AssertionError``.
_LOCATION = re.compile(r"^([\w./-]+\.py):\d+: \S.*$")


def counted_failures(results: list[object]) -> bool:
    """Whether a failed check's output holds pytest's count of a failed or errored test."""
    return any(_PYTEST_COUNTED.search(line) for line in _failed_tails(results))


def failed_on_tests(result: object) -> bool:
    """Whether one failed check's output names a failed test or holds pytest's count of one (DEL-R63)."""
    lines = [line.strip() for line in _failed_tails([result])]
    return any(_FAILED_TEST.match(line) or _PYTEST_COUNTED.search(line) for line in lines)


def located_failures(results: list[object]) -> list[dict[str, str]]:
    """The test files a counted failure's traceback names, each with its location line (issue #5567).

    PR #1270 printed only ``1 failed`` and ``tests/test_documented_commands.py:310:
    AssertionError``; that line still tells the retry where to look.
    """
    if not counted_failures(results):
        return []
    lines = dict.fromkeys(line.strip() for line in _failed_tails(results))
    found = [(match.group(1), line) for line in lines if (match := _LOCATION.match(line))]
    return [{"kind": "test", "name": name, "error": line} for name, line in found]


def _failed_tails(results: list[object]) -> list[str]:
    """Every output line of the checks that failed, in order."""
    failed = [result for result in results if isinstance(result, dict) and not result.get("passed")]
    tails = [result.get("tail") for result in failed]
    return [str(line) for tail in tails if isinstance(tail, list) for line in tail]


def results_of(verification: dict[str, object]) -> list[object]:
    """The verification's check results; anything but a list reads as none."""
    raw = verification.get("results")
    return raw if isinstance(raw, list) else []


def junit_failures(verification: dict[str, object]) -> list[dict[str, str]]:
    """The failed tests the checks' JUnit file named, as the delivery put them in ``verification``."""
    raw = verification.get(JUNIT_FAILED)
    cases = raw if isinstance(raw, list) else []
    return [
        {k: str(v) for k, v in case.items()} for case in cases if isinstance(case, dict) and "name" in case
    ]


def test_source(verification: dict[str, object]) -> str:
    """Where a verification's failing test names come from.

    That is ``output``, ``junit``, ``traceback`` (issue #5567) or ``unknown``.
    """
    results = results_of(verification)
    if any(_FAILED_TEST.match(line.strip()) for line in _failed_tails(results)):
        return "output"
    if junit_failures(verification):
        return "junit"
    return "traceback" if located_failures(results) else "unknown"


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
