"""A test's result in the checks' JUnit names, across a parametrized test's runs (t-GH-976).

The delivery ties each acceptance criterion to the test the engine named. A
parametrized test runs once per value and is stored as ``name[value]``, so an
exact lookup of the bare name missed every run and a passing criterion was
read as unmet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


def junit_result_for(name: str, results: Mapping[str, str] | None) -> str | None:
    """One test's aggregate result from the checks' JUnit names, or None.

    A parametrized test runs once per value and its runs are stored under
    the bare name plus the value in brackets (``name[0]``, ``name[1]``),
    while the engine's report names only the bare test, so an exact lookup
    misses every run. When the bare name is not itself a key, the matching
    runs are read and combined: every run passing is ``passed``, any run
    failing is ``failed``, and a name matching no run is None (the checks
    name no run of it).
    """
    if results is None or not name:
        return None
    exact = results.get(name)
    if exact is not None:
        return exact
    runs = [result for key, result in results.items() if key.startswith(f"{name}[")]
    if not runs:
        return None
    return "failed" if "failed" in runs else "passed"
