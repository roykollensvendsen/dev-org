"""A redelivery collects the suite itself before it pushes (issue #5528).

On 28.12 PR #5516 went red only on CI's ``groups`` job: one test file still
imported a name the change had moved, so pytest could not collect the suite
and no test ran. Its retry was never told, and a retry that runs only the
tests near its change can pass on the machine and push the same red again.
So a delivery that continues an open pull request first collects the whole
suite, running no test, and does not push while a file fails to collect.

Only a failure pytest itself names stops the push: a missing tool, a timeout
or a run that names no file says nothing about the change.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.merge.ci.ci_reason_lines import collection_failures
from dev_org.model.results.check_extras import UV_RUN

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

    from dev_org.core.delivery.steps.delivery.checks import CheckRunner

#: The collection CI's ``groups`` job runs, in the environment CI and the local checks use:
#: without the optional extras, a test that imports the store's driver fails to collect.
COLLECT_COMMAND = f"{UV_RUN} pytest --collect-only -q -p no:cacheprovider"

#: How long the collection may take; one that outruns it does not stop the push.
COLLECT_TIMEOUT_S = 300


def broken_files(run: CheckRunner, folder: pathlib.Path, env: Mapping[str, str]) -> list[str]:
    """One ``ERROR <file>: <error>`` line for each test file the suite in ``folder`` fails to collect."""
    try:
        done = run(COLLECT_COMMAND, cwd=folder, env=env, timeout=COLLECT_TIMEOUT_S)
    except FileNotFoundError, subprocess.TimeoutExpired:
        return []
    if done.returncode == 0:
        return []
    return collection_failures(f"{done.stdout}\n{done.stderr}")


def refuse_broken_collection(
    continued_pr: str | None, run: CheckRunner, folder: pathlib.Path, env: Mapping[str, str]
) -> None:
    """Stop a redelivery of ``continued_pr`` before its push while its suite fails to collect.

    A first delivery (``continued_pr`` None) is left to its own checks.
    """
    if not continued_pr:
        return
    broken = broken_files(run, folder, env)
    if broken:
        named = "; ".join(broken)
        message = f"the suite fails to collect, so PR #{continued_pr} is not pushed again: {named}"
        raise DeliveryError(message)
