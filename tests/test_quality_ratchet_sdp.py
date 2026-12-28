"""The system ratchet holds only the SDP breaks the grade counts (issue #5488).

An SDP break, an import of a less stable module, counts in the coupling
grade only when its instability gap is at least ``CLEAR_SDP``. The ratchet
of ``tests/test_quality_ratchet.py`` holds the same breaks, so a hairline
break the grade ignores does not block a change that lowers coupling, as
it blocked PR #5484 (issue #5480).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.test_quality_ratchet import (
    CHAIN,
    ROOT,
    SCOPE,
    SIMPLE,
    _commit,
    _git,
    _system,
    _system_refusal,
    check_system,
    measure_at,
    repo,
)

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure as quality

if TYPE_CHECKING:
    import pathlib

__all__ = ["repo"]  # the fixture, shared with the ratchet's own tests

#: The chain again, but ``core.b`` also imports ``core.f`` and ``core.g``: its instability is 0.75.
WIDE_CHAIN = {
    **CHAIN,
    "core/f.py": SIMPLE,
    "core/g.py": SIMPLE,
    "core/b.py": "from dev_org.core import e, f, g\n",
}


def test_a_new_clear_sdp_break_is_refused_naming_both_modules_and_their_instability(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _commit(repo, WIDE_CHAIN, "main holds the chain, with no break")
    _git(repo, "checkout", "-q", "-b", "sdp")
    _commit(repo, {"core/a.py": "from dev_org.core import b\n"}, "a, at 0.33, imports b, at 0.75")
    message = _system_refusal(repo, tmp_path)
    assert "system: clear sdp_breaks (gap at least 0.25) rose from 0 to 1" in message
    assert "new break: core.a (instability 0.33) imports core.b (instability 0.75)" in message


def test_a_break_at_exactly_the_clear_gap_is_refused(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """``core.a`` at 0.5 (two users, two imports) imports ``core.b`` at 0.75: a gap of exactly 0.25."""
    _commit(repo, {**WIDE_CHAIN, "core/h.py": SIMPLE, "core/a.py": "from dev_org.core import h\n"}, "main")
    _git(repo, "checkout", "-q", "-b", "edge")
    _commit(repo, {"core/a.py": "from dev_org.core import b, h\n"}, "a, at 0.5, imports b, at 0.75")
    message = _system_refusal(repo, tmp_path)
    assert "new break: core.a (instability 0.5) imports core.b (instability 0.75)" in message


def test_a_new_hairline_sdp_break_the_grade_ignores_passes(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """``core.a`` at 0.33 imports ``core.b`` at 0.5: a gap of 0.17, below the grade's 0.25."""
    _commit(repo, CHAIN, "main holds the chain, with no break")
    _git(repo, "checkout", "-q", "-b", "hairline")
    _commit(repo, {"core/a.py": "from dev_org.core import b\n"}, "a, at 0.33, imports b, at 0.5")
    head: dict[str, Any] = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    assert head["system"]["sdp_breaks"] == 1  # the break is there, only too narrow to count
    _system(repo, tmp_path)


#: PR #5484 (issue #5480): its base and the head whose two hairline breaks the old ratchet refused.
GH_RUNNER_MOVE = ("35be11c0f", "00737ad7af9609cdd185467c766dd7baa7e0f6a4")


def test_the_move_of_the_gh_runner_out_of_the_gateway_passes_the_system_ratchet(
    tmp_path: pathlib.Path,
) -> None:
    """Two new breaks into the gateway, gap 0.04, no longer block issue #5480."""
    if any(_git(ROOT, "cat-file", "-e", f"{c}^{{commit}}").returncode for c in GH_RUNNER_MOVE):
        pytest.skip("the commits of PR #5484 are not in this clone")
    docs: list[dict[str, Any]] = [measure_at(ROOT, c, tmp_path / c) for c in GH_RUNNER_MOVE]
    base, head = docs
    assert head["system"]["sdp_breaks"] > base["system"]["sdp_breaks"]  # the hairline breaks are still there
    check_system(base, head)
