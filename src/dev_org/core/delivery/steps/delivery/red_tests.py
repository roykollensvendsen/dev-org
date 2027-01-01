"""The tests a delivery's open pull request is red on in CI, run again locally (issue #5501).

On 28.12 PR #5472 failed CI four times on one test. Each redelivery chose its
local tests from the files it changed, which never named that test, so each
attempt passed on the machine, pushed, and waited fifteen minutes for the same
red. The loop's trace already names the failed tests: ``ci.rerun`` and
``ci.failed_again`` in their ``tests`` field, ``delivery.ci_red`` in the
``FAILED`` lines of its ``reasons``. The newest of these for the pull request
says what it is red on now; a delivery runs those tests' files too.
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from dev_org.core.merge.ci.ci_handback import FAILED_AGAIN_EVENT, RERUN_EVENT
from dev_org.model.results.job_log import failing_tests

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable

#: The event the loop writes when a draft's CI run turned red (``dev_org.core.ready_on_ci``).
CI_RED_EVENT = "delivery.ci_red"

#: The events that name the tests a pull request's CI run failed on.
RED_EVENTS = (RERUN_EVENT, FAILED_AGAIN_EVENT, CI_RED_EVENT)


def none_named(pr: str) -> tuple[str, ...]:
    """No red test for any pull request: the reader of a runner whose caller has no trace."""
    del pr
    return ()


def red_tests_from(lines: Iterable[str], pr: str) -> tuple[str, ...]:
    """The tests the newest red-CI event for ``pr`` names, in its order; none when no event names any."""
    found: tuple[str, ...] = ()
    for line in lines:
        if not any(name in line for name in RED_EVENTS):
            continue
        named = _named_tests(line, pr)
        found = found if named is None else named
    return found


def red_test_files(tests: Iterable[str], root: pathlib.Path) -> tuple[str, ...]:
    """The test files of these test ids that exist under ``root``, each once.

    A whole file runs, not the one id: the loop cuts a parametrised id at its
    first space, and a cut id would select nothing.
    """
    files = {name.partition("::")[0] for name in tests}
    return tuple(sorted(path for path in files if _is_test_file(path, root)))


def _is_test_file(path: str, root: pathlib.Path) -> bool:
    pure = PurePosixPath(path)
    return pure.parts[:1] == ("tests",) and pure.suffix == ".py" and (root / path).is_file()


def _named_tests(line: str, pr: str) -> tuple[str, ...] | None:
    """The tests one trace line's red-CI event names for ``pr``; None when the line is no such event."""
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("event_type") not in RED_EVENTS:
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict) or str(payload.get("pr") or "") != pr:
        return None
    if record["event_type"] == CI_RED_EVENT:
        return _tests_in_reasons(payload.get("reasons"))
    tests = payload.get("tests")
    return tuple(str(name) for name in tests) if isinstance(tests, list) else ()


def _tests_in_reasons(reasons: object) -> tuple[str, ...]:
    """The failed tests the ``FAILED`` lines of a ``delivery.ci_red`` record's reasons name."""
    if not isinstance(reasons, dict):
        return ()
    lines = [str(line) for found in reasons.values() if isinstance(found, list) for line in found]
    return failing_tests("\n".join(lines))
