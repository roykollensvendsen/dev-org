"""The README's status, rewritten from the report's counts (GEN-R55, issue #6858)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.report.report import Count, Deliveries, Period, Report
from dev_org.core.observe.report.report.iteration_close import (
    IterationCloser,
    IterationSources,
    SliceStatus,
)
from dev_org.core.observe.report.report.readme_status import (
    MARKS_MISSING,
    STATUS_END,
    STATUS_START,
    rewrite_readme,
    status_block,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

WRITTEN = datetime(2027, 2, 2, 8, 30, tzinfo=UTC)
BEFORE = "# dev-org\n\nThe opening.\n\n"
AFTER = "\n\n## Development\n\nThe rest stays.\n"
README = f"{BEFORE}{STATUS_START}\nwritten by hand\n{STATUS_END}{AFTER}"


def test_a_count_the_report_cannot_read_is_unknown_never_zero() -> None:
    """A known count is printed, a missing one is ``unknown`` (GEN-R6)."""
    report = Report(
        iteration=3,
        generation=1,
        written_at=WRITTEN,
        deliveries=Deliveries(merged=Count(value=0), attempts=Count(value=7)),
    )
    block = status_block(report)
    assert block.startswith(STATUS_START)
    assert block.endswith(STATUS_END)
    assert "iteration 3 (generation 1), written 2027-02-02" in block
    assert "- Pull requests merged: 0" in block
    assert "- Delivery attempts: 7" in block
    assert "- Pull requests opened: unknown" in block
    assert "- Open decisions: unknown" in block
    assert ": None" not in block


def test_rewriting_changes_only_the_text_between_the_marks() -> None:
    """Everything before the opening mark and after the closing one stays."""
    report = Report(iteration=3)
    rewritten = rewrite_readme(README, report)
    assert rewritten is not None
    assert rewritten.startswith(BEFORE + STATUS_START)
    assert rewritten.endswith(STATUS_END + AFTER)
    assert "written by hand" not in rewritten
    assert rewritten == BEFORE + status_block(report) + AFTER


def test_a_readme_without_the_marks_once_each_is_not_rewritten() -> None:
    """No marks, a mark twice, or the marks reversed: no block, no error."""
    report = Report(iteration=3)
    assert rewrite_readme(BEFORE + AFTER, report) is None
    assert rewrite_readme(README + STATUS_START, report) is None
    assert rewrite_readme(f"{STATUS_END}\n{STATUS_START}\n", report) is None


def test_the_repositorys_readme_holds_the_marks_once_each() -> None:
    """The real README can be rewritten, and keeps everything outside its marks."""
    readme = (Path(__file__).parents[7] / "README.md").read_text(encoding="utf-8")
    assert readme.count(STATUS_START) == 1
    assert readme.count(STATUS_END) == 1
    rewritten = rewrite_readme(readme, Report(iteration=1))
    assert rewritten is not None
    assert rewritten.split(STATUS_START)[0] == readme.split(STATUS_START)[0]
    assert rewritten.split(STATUS_END)[1] == readme.split(STATUS_END)[1]


class StandInPublisher:
    """Records the one report pull request and merges nothing."""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.body = ""

    def open_report_pull_request(self, *, iteration: int, files: Mapping[str, str], body: str) -> int:
        """Keep the pull request's files and body."""
        del iteration
        self.files = dict(files)
        self.body = body
        return 77

    def merge_report_pull_request(self, number: int) -> bool:
        """Leave PR #77 open, which is enough for these tests."""
        del number
        return False

    def main_checks_pass(self) -> bool:
        """Never reached: nothing is merged."""
        return False

    def tag_main(self, tag: str) -> str | None:
        """Never reached: nothing is merged."""
        del tag
        return None


def _sources() -> IterationSources:
    return IterationSources(
        iteration=1,
        generation=1,
        written_at=WRITTEN,
        period=Period(date(2027, 1, 25), date(2027, 2, 2)),
        slices=(SliceStatus(issue=11, state="done"),),
        records=(),
        previous=Report(iteration=0),
    )


def test_closing_puts_the_rewritten_readme_in_the_report_pull_request(tmp_path: Path) -> None:
    """One pull request holds both report files and the README, changed only inside the marks."""
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    publisher = StandInPublisher()
    IterationCloser(publisher=publisher, root=tmp_path).close(_sources())

    assert set(publisher.files) == {"iterations/1/report.json", "iterations/1/report.txt", "README.md"}
    readme = publisher.files["README.md"]
    assert readme.startswith(BEFORE + STATUS_START)
    assert readme.endswith(STATUS_END + AFTER)
    assert "- Slices done: 1" in readme
    assert MARKS_MISSING not in publisher.body


def test_closing_with_a_readme_without_marks_says_so_in_the_body(tmp_path: Path) -> None:
    """No marks: the README stays out of the pull request, and its body says why."""
    (tmp_path / "README.md").write_text(BEFORE + AFTER, encoding="utf-8")
    publisher = StandInPublisher()
    IterationCloser(publisher=publisher, root=tmp_path).close(_sources())

    assert set(publisher.files) == {"iterations/1/report.json", "iterations/1/report.txt"}
    assert publisher.body.startswith("ITERATION 1:")
    assert publisher.body.rstrip().endswith(MARKS_MISSING)
