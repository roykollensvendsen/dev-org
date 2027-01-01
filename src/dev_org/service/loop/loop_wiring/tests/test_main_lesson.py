"""Once a mend has landed and main is green, dev-org files why main turned red (issue #4423)."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_lesson import (
    LIMIT_CREPT,
    MERGES_TOGETHER,
    ONE_MERGE,
    PREVENTION,
    causes,
)
from dev_org.core.merge.main_watch.main_mend import LESSON_EVENT, MainMend
from dev_org.core.merge.main_watch.main_watch import MainRun, Merge
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.service.loop.loop_wiring.main_mend import LESSON_LABELS, main_mend

if TYPE_CHECKING:
    from collections.abc import Sequence

#: 25.12 at 20.00 Oslo time, 19.00 UTC: main was green.
T0 = dt.datetime(2026, 12, 25, 19, 0, tzinfo=dt.UTC)
HELP_TEST = "tests/test_modules.py::test_the_module_map_page_carries_the_modules_help"
LIMIT_TEST = "tests/test_test_durations.py::test_the_share_of_untimed_test_files_stays_under_the_limit"
LIMIT_MESSAGE = "AssertionError: 25.1 % of test files have no measured time, over the limit of 25 %"

#: The merge that put a copy of the modules help on the module-map page, at 20.05 Oslo time.
COPY = Merge(
    4332,
    "c" * 40,
    T0 + dt.timedelta(minutes=5),
    "Show the modules help on the module-map page",
    ("docs/design/module-map.md", "tests/test_modules.py"),
)
#: The merge one minute later that gave the modules command a folder argument.
FOLDER = Merge(
    4334,
    "f" * 40,
    T0 + dt.timedelta(minutes=6),
    "Let the modules command take a folder",
    ("src/dev_org/entries/commands/modules.py",),
)
GREEN = MainRun("g" * 40, T0, green=True)
RED = MainRun(
    "r" * 40,
    T0 + dt.timedelta(minutes=6, seconds=30),
    green=False,
    failing_tests=(HELP_TEST, LIMIT_TEST),
    failure_messages=((LIMIT_TEST, LIMIT_MESSAGE),),
)
MENDED = MainRun("m" * 40, T0 + dt.timedelta(minutes=40), green=True)


class Main:
    """Main from 25.12 at 20.00 Oslo time: green, red after two merges, green once mended."""

    def __init__(self) -> None:
        self.runs = [GREEN, RED]
        self.filed: dict[str, tuple[str, str, tuple[str, ...]]] = {}

    def main_runs(self) -> list[MainRun]:
        return self.runs

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def main_merges(self) -> list[Merge]:
        return [COPY, FOLDER]

    def open_issue_titled(self, mark: str) -> str | None:
        return next((n for n, (title, _, _) in self.filed.items() if title.startswith(mark)), None)

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        number = str(900 + len(self.filed))
        self.filed[number] = (title, body, tuple(labels))
        return number

    def open_revert_pr(self, *, merge: Merge, reason: str) -> str:
        del merge, reason
        return "999"

    def close_main_issue(self, number: str, *, comment: str) -> None:
        del number, comment

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        return [
            {"number": n, "title": title} for n, (title, _, labels) in self.filed.items() if label in labels
        ]


def _lessons(main: Main) -> list[tuple[str, str, tuple[str, ...]]]:
    return [filed for filed in main.filed.values() if "lesson" in filed[2]]


def _replay(main: Main, events: list[tuple[str, dict[str, object]]]) -> MainWatchStep:
    """Run the watch through the red stretch, the landed mend, and two green looks."""
    clock = [T0 + dt.timedelta(minutes=15)]
    step = MainWatchStep(
        main, lambda name, payload: events.append((name, payload)), now=lambda: clock[0], mend=main_mend(main)
    )
    step.mend.now = lambda: clock[0]  # type: ignore[union-attr]
    step.look()
    step.look()
    main.runs = [GREEN, RED, MENDED]
    step.look()
    step.look()
    return step


def test_the_25_12_20_06_red_stretch_gets_one_lesson_naming_both_kinds() -> None:
    main = Main()
    events: list[tuple[str, dict[str, object]]] = []
    _replay(main, events)
    lessons = _lessons(main)
    assert len(lessons) == 1
    title, body, labels = lessons[0]
    assert title == f"Why main turned red at {'r' * 12}"
    assert f"`{HELP_TEST}`: `{MERGES_TOGETHER}`, tied to PR #4332" in body
    assert "PR #4334 (Let the modules command take a folder)" in body
    assert f"`{LIMIT_TEST}`: `{LIMIT_CREPT}`, tied to no merge." in body
    assert PREVENTION[MERGES_TOGETHER] in body
    assert PREVENTION[LIMIT_CREPT] in body
    assert labels == LESSON_LABELS
    assert [name for name, _ in events].count(LESSON_EVENT) == 1


def test_the_lesson_is_filed_ready_once_for_one_red_stretch() -> None:
    main = Main()
    step = _replay(main, [])
    assert step.mend is not None
    step.mend.running = "901"
    step.mend.look([RED], lambda *_: None, [COPY, FOLDER])
    step.mend.green()
    assert len(_lessons(main)) == 1
    assert "ready" in _lessons(main)[0][2]


def test_one_merge_tied_to_the_test_is_the_one_merge_kind() -> None:
    found = causes([RED], [COPY])
    assert [(cause.test, cause.kind) for cause in found] == [
        (HELP_TEST, ONE_MERGE),
        (LIMIT_TEST, LIMIT_CREPT),
    ]
    assert found[0].merges == (COPY,)


def test_no_lesson_without_a_landed_mend() -> None:
    main = Main()
    mend = MainMend(
        lambda *_: "1",
        list,
        now=lambda: RED.finished,
        file_lesson=lambda t, b: main.file_main_issue(title=t, body=b, labels=()),
    )
    mend.look([RED], lambda *_: None, [COPY])
    mend.green()
    assert main.filed == {}
