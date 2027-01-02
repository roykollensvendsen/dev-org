"""A check run on main is never cancelled by a newer push; a pull request's still is (issue #6955).

On 2 January merges landed faster than a run takes, the checks workflow
cancelled each run on main for the next, and main went forty minutes with no
finished run. These tests read the workflow's concurrency block and work out
its group and its cancel switch for a push to main and for pull requests.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()

#: One comparison of a context name with a quoted word: ``github.ref == 'refs/heads/main'``.
_COMPARE = re.compile(r"^(\S+) (==|!=) '([^']*)'$")


def _setting(key: str) -> str:
    """One setting of the workflow's top-level ``concurrency`` block."""
    block = re.search(r"^concurrency:\n((?:  .*\n)+)", WORKFLOW, re.MULTILINE)
    assert block, "no concurrency block in .github/workflows/checks.yml"
    line = re.search(rf"^  {key}: (.+)$", block.group(1), re.MULTILINE)
    assert line, f"no `{key}` in the concurrency block"
    return line.group(1)


def _operand(text: str, context: dict[str, str]) -> str | bool:
    """One operand: a comparison's truth, or a context name's value."""
    compare = _COMPARE.match(text.strip())
    if compare is None:
        return context[text.strip().removeprefix("github.")]
    name, sign, word = compare.groups()
    return (context[name.removeprefix("github.")] == word) == (sign == "==")


def _both(text: str, context: dict[str, str]) -> str | bool:
    """GitHub's ``a && b``: the first falsy operand, or the last."""
    value: str | bool = True
    for part in text.split("&&"):
        value = _operand(part, context)
        if not value:
            return value
    return value


def _either(text: str, context: dict[str, str]) -> str | bool:
    """GitHub's ``a || b``: the first truthy side, or the last."""
    value: str | bool = False
    for part in text.split("||"):
        value = _both(part, context)
        if value:
            return value
    return value


def _value(text: str, context: dict[str, str]) -> str:
    """The setting for one run: each ``${{ }}`` worked out with the run's context."""
    return re.sub(r"\$\{\{(.*?)\}\}", lambda match: str(_either(match.group(1), context)), text)


def _run(ref: str, run_id: str) -> dict[str, str]:
    """The context of one run of the checks workflow."""
    return {"workflow": "checks", "ref": ref, "run_id": run_id}


def test_a_run_on_main_is_never_cancelled_by_a_newer_push() -> None:
    """Two pushes to main share one group, and the newer never cancels the run in progress.

    One group keeps at most one main run going beside the pull requests; GitHub
    replaces only a waiting run, so main still gets a verdict each run length.
    """
    first, second = _run("refs/heads/main", "101"), _run("refs/heads/main", "102")
    assert _value(_setting("group"), first) == _value(_setting("group"), second)
    assert _value(_setting("cancel-in-progress"), first) == "False"


def test_a_pull_request_run_is_still_cancelled_by_its_next_push() -> None:
    """Two pushes to one pull request share a group, and the newer cancels the older."""
    first, second = _run("refs/pull/7/merge", "201"), _run("refs/pull/7/merge", "202")
    assert _value(_setting("group"), first) == _value(_setting("group"), second)
    assert _value(_setting("cancel-in-progress"), first) == "True"
