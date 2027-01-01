"""A delivery takes the steps of the walk-through in that order (DEL-R1, issue #6610).

The delivery page tells one delivery step by step and lists the events its
steps write, in order. Many tests check one step against the next; this file
checks the whole order. It runs one complete delivery of the story's #11
through ``dev-org start --once``, on the seams of GEN-R44: a board kept as
files, pull requests in a folder, a scripted engine and a clock that stands
still, all in the test's own temporary folders. It then reads the records the
delivery wrote, in the order they were written, and compares them with the
order the page gives.

The page is read, not copied: a change to the walk-through changes what this
test expects, and a change to the program that swaps two steps fails it with
the name of the first step out of place.
"""

from __future__ import annotations

import os
import pathlib
import re
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.board_dir import BOARD_DIR_ENV
from dev_org.adapters.gateway.clock import Clock
from dev_org.adapters.gateway.engine_script import SCRIPT_ENV, ScriptedEngine
from dev_org.adapters.gateway.github_dir import GITHUB_DIR_ENV
from dev_org.adapters.gateway.tests.test_seams import cet, issue_records, look, seam, write_pr_checks
from dev_org.service.board import look_wiring

if TYPE_CHECKING:
    import types

__all__ = ["seam"]

#: The delivery page, whose walk-through names the events in order.
DELIVERY_PAGE = pathlib.Path(__file__).resolve().parents[7] / "spec" / "delivery.md"

#: The walk-through's events no delivery writes yet: DEL-R1 is a target, and the
#: local checks write no record of their own. When one is written, this set
#: shrinks and the order test places that step too.
NOT_WRITTEN_YET = {"checks.local"}

#: The sentence of the page that lists the walk-through's events, up to its full stop.
EVENTS_SENTENCE = re.compile(r"The events, in order:(.*?)\.\s", re.DOTALL)


def walkthrough_steps(page: str) -> list[tuple[str, ...]]:
    """The walk-through's steps, each as the events it writes, in the page's order.

    The sentence separates steps with commas; one step that writes two events
    names them with "and", as ``work.committed`` and ``work.edited`` do.
    """
    found = EVENTS_SENTENCE.search(page)
    assert found is not None, "the delivery page no longer lists the events in order"
    steps = [tuple(re.findall(r"`([a-z_.]+)`", item)) for item in found.group(1).split(",")]
    return [step for step in steps if step]


def step_ranks(steps: list[tuple[str, ...]]) -> dict[str, int]:
    """Each walk-through event with the place of its step."""
    return {event: place for place, step in enumerate(steps) for event in step}


def first_out_of_place(recorded: list[str], steps: list[tuple[str, ...]]) -> str | None:
    """A sentence naming the first recorded step that comes before one it should follow; None when in order.

    Records of events the walk-through does not name are left out: they are
    the runner's own bookkeeping, not steps of the walk-through.
    """
    ranks = step_ranks(steps)
    latest = ""
    for event in (event for event in recorded if event in ranks):
        if latest and ranks[event] < ranks[latest]:
            return f"step {event!r} is out of place: it was written after {latest!r}, which the walk-through puts later"
        latest = event if not latest or ranks[event] > ranks[latest] else latest
    return None


def deliver_story(seam: types.SimpleNamespace) -> list[str]:
    """One complete delivery of #11, from the pick to the clean-up; its records' events in written order."""
    assert look(seam, cet(9, 0, 5)) == 0  # picks #11 and starts attempt 1
    assert look(seam, cet(9, 12, 5)) == 0  # the engine's steps, its end, the push and the pull request
    write_pr_checks(seam, 21, 6)  # the pull request's checks pass
    assert look(seam, cet(9, 20, 2)) == 0  # the merge, the closed issue and the clean-up
    return [str(record["event_type"]) for record in issue_records(seam)]


def test_one_delivery_writes_the_walkthrough_steps_in_the_page_order(seam: types.SimpleNamespace) -> None:
    """AC1: a whole scripted delivery on a folder board writes its steps in the page's order."""
    steps = walkthrough_steps(DELIVERY_PAGE.read_text(encoding="utf-8"))
    recorded = deliver_story(seam)

    assert recorded[0] == steps[0][0]  # the delivery begins with the pick
    assert recorded[-1] == steps[-1][-1]  # and ends with the clean-up
    assert set(step_ranks(steps)) - set(recorded) == NOT_WRITTEN_YET
    assert first_out_of_place(recorded, steps) is None, first_out_of_place(recorded, steps)


def test_the_page_lists_the_walkthrough_events_the_check_reads() -> None:
    """AC2: the check reads the page's own sentence, so the page decides the order."""
    steps = walkthrough_steps(DELIVERY_PAGE.read_text(encoding="utf-8"))

    assert steps[0] == ("delivery.picked",)
    assert ("work.committed", "work.edited") in steps
    assert steps.index(("branch.pushed",)) < steps.index(("pr.opened",))
    assert steps[-1] == ("cleanup.done",)


def test_two_swapped_steps_fail_the_check_and_name_the_first_out_of_place(
    seam: types.SimpleNamespace,
) -> None:
    """AC2: the real records with the push and the pull request swapped are refused by name."""
    steps = walkthrough_steps(DELIVERY_PAGE.read_text(encoding="utf-8"))
    recorded = deliver_story(seam)
    pushed, opened = recorded.index("branch.pushed"), recorded.index("pr.opened")
    recorded[pushed], recorded[opened] = recorded[opened], recorded[pushed]

    message = first_out_of_place(recorded, steps)

    assert message is not None
    assert message.startswith("step 'branch.pushed' is out of place")
    assert "'pr.opened'" in message


def test_edits_and_commits_in_any_mix_stay_one_step() -> None:
    """AC2: edits and commits interleave freely; a commit after the engine's end does not."""
    steps = walkthrough_steps(DELIVERY_PAGE.read_text(encoding="utf-8"))
    mixed = ["delivery.picked", "delivery.started", "work.edited", "work.committed", "work.edited"]

    assert first_out_of_place([*mixed, "session.ended"], steps) is None
    late = first_out_of_place([*mixed, "session.ended", "work.committed"], steps)
    assert late is not None
    assert late.startswith("step 'work.committed' is out of place")


def test_the_delivery_runs_in_the_tests_own_folders_with_the_scripted_engine(
    seam: types.SimpleNamespace, tmp_path: pathlib.Path
) -> None:
    """AC3: the board, pull requests, engine script and log live in temporary folders; the engine is scripted."""
    for setting in (BOARD_DIR_ENV, GITHUB_DIR_ENV, SCRIPT_ENV, "XDG_STATE_HOME", "DEVORG_LOG_DIR", "HOME"):
        assert pathlib.Path(os.environ[setting]).is_relative_to(tmp_path), setting
    seams = look_wiring.look_seams(
        Clock(), os.environ[BOARD_DIR_ENV], os.environ[GITHUB_DIR_ENV], os.environ[SCRIPT_ENV]
    )
    assert isinstance(seams.engine, ScriptedEngine)

    deliver_story(seam)
    assert seam.log.read_all()  # the records went to the test's own log store
