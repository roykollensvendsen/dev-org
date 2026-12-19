"""One test failing every delivery's local checks gets one issue (t-GH-1893)."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core import main_watch, shared_check_failure
from dev_org.core.shared_check_failure import SharedFailureWatch

if TYPE_CHECKING:
    from collections.abc import Sequence

TEST = "tests/test_tui_quality.py::test_top_key_timing"


class _Gateway:
    def __init__(self) -> None:
        self.filed: list[dict[str, object]] = []
        self.merges = [
            main_watch.Merge(
                1840, "a" * 40, dt.datetime(2026, 12, 19, 12, tzinfo=dt.UTC), "docs", ("README.md",)
            ),
            main_watch.Merge(
                1849,
                "b" * 40,
                dt.datetime(2026, 12, 19, 14, tzinfo=dt.UTC),
                "Quality tab",
                ("src/dev_org/tui/tui_quality.py",),
            ),
        ]

    def main_merges(self) -> list[main_watch.Merge]:
        return self.merges

    def open_issue_titled(self, mark: str) -> str | None:
        return next((str(f["number"]) for f in self.filed if str(f["title"]).startswith(mark)), None)

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        self.filed.append(
            {"number": 1900 + len(self.filed), "title": title, "body": body, "labels": tuple(labels)}
        )
        return str(self.filed[-1]["number"])


class _ChecksFailedError(Exception):
    def __init__(self, changed: tuple[str, ...]) -> None:
        super().__init__("local checks failed")
        self.failed_test = TEST
        self.changed_files = changed


def test_three_unrelated_failures_on_one_test_file_one_issue() -> None:
    gateway = _Gateway()
    events: list[tuple[str, dict[str, object]]] = []
    watch = SharedFailureWatch(gateway, lambda kind, payload: events.append((kind, payload)))
    deliveries = ["t-GH-1797", "t-GH-1798", "t-GH-1779", "t-GH-1824", "t-GH-1882", "t-GH-1885"]
    for issue in deliveries:
        error = _ChecksFailedError(("src/dev_org/core/other.py",))
        shared_check_failure.note(watch, issue, error, "local_checks_failed")

    shared = [payload for kind, payload in events if kind == "checks.shared_failure"]
    assert shared, "the third failure writes checks.shared_failure"
    first = shared[0]
    assert first["test"] == TEST
    assert first["commit"] == "b" * 40
    assert first["pr"] == 1849
    assert first["deliveries"] == deliveries[:3]
    assert len(gateway.filed) == 1, "no second issue while the first is open"
    assert gateway.filed[0]["labels"] == main_watch.ISSUE_LABELS
    assert "prio:1" in main_watch.ISSUE_LABELS
    assert all("filed" not in payload for payload in shared[1:])


def test_a_delivery_touching_the_test_does_not_count() -> None:
    gateway = _Gateway()
    watch = SharedFailureWatch(gateway, lambda *_: None)
    for issue in ["t-GH-1", "t-GH-2", "t-GH-3"]:
        shared_check_failure.note(
            watch, issue, _ChecksFailedError(("tests/test_tui_quality.py",)), "local_checks_failed"
        )
    assert gateway.filed == []


def test_a_success_breaks_the_run() -> None:
    gateway = _Gateway()
    watch = SharedFailureWatch(gateway, lambda *_: None)
    for issue in ["t-GH-1", "t-GH-2"]:
        shared_check_failure.note(watch, issue, _ChecksFailedError(()), "local_checks_failed")
    shared_check_failure.note(watch, "t-GH-3", None, None)
    shared_check_failure.note(watch, "t-GH-4", _ChecksFailedError(()), "local_checks_failed")
    assert gateway.filed == []
