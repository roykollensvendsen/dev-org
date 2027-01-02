"""The stall watch's facts are read again whenever they might have moved (issue #6716)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core.merge.steps.merge.tests.test_merge_pass_clock import FakeClock
from dev_org.service.loop.loop_wiring.stall_memory import MAX_AGE_S, StallFactsMemory

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dev_org.adapters.gateway.github import GitHubAdapter

_SETTLED = {"conflict": False, "unfinished_checks": [], "checks": "SUCCESS"}
_RUNNING = {"conflict": False, "unfinished_checks": ["test"]}


class _GitHub:
    def __init__(self, facts: dict[str, object]) -> None:
        self.main, self.facts, self.read = "m1", facts, list[str]()

    def main_head_sha(self) -> str:
        if not self.main:
            raise RuntimeError
        return self.main

    def stall_read(
        self, snapshots: Sequence[Mapping[str, object]], _adapter: object
    ) -> list[dict[str, object]]:
        self.read.extend(str(s["number"]) for s in snapshots)
        return [{**s, **self.facts} for s in snapshots]


def _pr(updated: str = "t1") -> dict[str, object]:
    return {"number": "7", "head_sha": "h1", "updated_at": updated, "title": "bump"}


def _two_passes(github: _GitHub, second: dict[str, object], clock: FakeClock | None = None) -> list[str]:
    """Whom the stall read reached on each of two passes, the second on ``second``."""
    memory = StallFactsMemory(clock=clock or FakeClock())
    adapter = cast("GitHubAdapter", github)
    memory.facts([_pr()], adapter, github.stall_read)
    if clock is not None:
        clock.now += MAX_AGE_S
    shaped = memory.facts([second], adapter, github.stall_read)
    assert shaped[0]["title"] == "bump"
    return github.read


def test_an_unchanged_settled_pull_request_keeps_its_facts() -> None:
    github = _GitHub(_SETTLED)
    memory = StallFactsMemory(clock=FakeClock())
    memory.facts([_pr()], cast("GitHubAdapter", github), github.stall_read)

    shaped = memory.facts([_pr()], cast("GitHubAdapter", github), github.stall_read)

    assert github.read == ["7"]
    assert shaped == [{**_pr(), **_SETTLED}]
    assert memory.reread == []


def test_a_pull_request_updated_since_is_read_again() -> None:
    assert _two_passes(_GitHub(_SETTLED), _pr(updated="t2")) == ["7", "7"]


def test_a_pull_request_whose_checks_still_run_is_read_again() -> None:
    assert _two_passes(_GitHub(_RUNNING), _pr()) == ["7", "7"]


def test_every_pull_request_is_read_again_once_main_moves() -> None:
    github = _GitHub(_SETTLED)
    memory = StallFactsMemory(clock=FakeClock())
    memory.facts([_pr()], cast("GitHubAdapter", github), github.stall_read)
    github.main = "m2"

    memory.facts([_pr()], cast("GitHubAdapter", github), github.stall_read)

    assert github.read == ["7", "7"]


def test_an_unreadable_main_keeps_nothing() -> None:
    github = _GitHub(_SETTLED)
    github.main = ""
    assert _two_passes(github, _pr()) == ["7", "7"]


def test_settled_facts_are_read_again_once_they_are_old() -> None:
    assert _two_passes(_GitHub(_SETTLED), _pr(), FakeClock()) == ["7", "7"]
