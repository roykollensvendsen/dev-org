"""A red CI run whose suite could not be collected names the file that broke it (issue #5528).

On 28.12 PR #5516 failed only CI's ``groups`` job: ``tests/test_quiet_shown.py``
still imported ``trace`` from ``dev_org.service.journal.follow``, so collection stopped and no
test ran. ``delivery.ci_red`` recorded ``"reasons": {}``.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

from dev_org.core.merge.ci.ci_reason_lines import reason_lines
from dev_org.core.merge.drafts import ready_on_ci

if TYPE_CHECKING:
    from collections.abc import Mapping

_STAMP = "2026-12-28T18:14:02.1Z "
_ROOT = "/home/runner/work/dev-org"

#: The ``groups`` job's log of 28.12, cut to the lines pytest printed on the failed collection.
_GROUPS_LOG = "".join(
    f"{_STAMP}{line}\n"
    for line in (
        "==================================== ERRORS ====================================",
        "___________________ ERROR collecting tests/test_quiet_shown.py ___________________",
        f"ImportError while importing test module '{_ROOT}/tests/test_quiet_shown.py'.",
        "Hint: make sure your test modules/packages have valid Python names.",
        "Traceback:",
        "tests/test_quiet_shown.py:12: in <module>",
        "    from dev_org.service.journal.follow import trace",
        f"E   ImportError: cannot import name 'trace' from 'dev_org.service.journal.follow' ({_ROOT}/src/dev_org/follow.py)",
        "=========================== short test summary info ============================",
        "ERROR tests/test_quiet_shown.py",
        "!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!",
        "##[error]Process completed with exit code 2.",
    )
)

#: What pytest printed for the same suite on the machine, where no job adds its own lines.
LOCAL_COLLECTION = "\n".join(line.removeprefix(_STAMP) for line in _GROUPS_LOG.splitlines()[:-1])

_EXPECTED = "ERROR tests/test_quiet_shown.py: ImportError: cannot import name 'trace' from 'dev_org.service.journal.follow'"


class RedGroups:
    """A gateway on which only the ``groups`` job failed, with the log of 28.12."""

    def check_conclusions(self, *, sha: str) -> Mapping[str, str]:
        del sha
        return {"groups": "failure", "lint": "success"}

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "groups", "log": _GROUPS_LOG}]


def test_a_red_collection_records_the_broken_file_and_its_error() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    draft = ready_on_ci.WaitingDraft(pr="5516", head="9f1c2ab", criteria={}, closing_line="Closes #5510")

    outcome = ready_on_ci.look(RedGroups(), draft, lambda name, payload: events.append((name, payload)))

    assert outcome == ready_on_ci.KEPT_DRAFT
    red = dict(events)["delivery.ci_red"]
    assert red["reasons"] == {"groups": [_EXPECTED]}


def test_the_groups_job_prints_a_failed_collection_into_its_log() -> None:
    checks_yml = pathlib.Path(__file__).parents[1] / ".github/workflows/checks.yml"
    workflow = checks_yml.read_text(encoding="utf-8")
    plan = workflow.partition("\n  groups:\n")[2].partition("\n  checks:\n")[0]

    assert 'if ! uv run pytest --collect-only -q -p no:cacheprovider > "$CI_COLLECTED_PATH"; then' in plan
    assert 'cat "$CI_COLLECTED_PATH"' in plan


def test_each_broken_file_is_named_once_with_its_own_error() -> None:
    log = (
        "____ ERROR collecting tests/test_a.py ____\n"
        "E   ModuleNotFoundError: No module named 'gone'\n"
        "____ ERROR collecting tests/test_b.py ____\n"
        "E   SyntaxError: invalid syntax\n"
        "ERROR tests/test_a.py - ModuleNotFoundError: No module named 'gone'\n"
        "ERROR tests/test_b.py\n"
    )

    assert reason_lines(log) == [
        "ERROR tests/test_a.py: ModuleNotFoundError: No module named 'gone'",
        "ERROR tests/test_b.py: SyntaxError: invalid syntax",
    ]
