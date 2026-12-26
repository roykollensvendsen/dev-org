"""The daily sum of what stopped work, by cause (issue #4500)."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.commands import losses as losses_command
from dev_org.core.flow import losses, losses_daily
from dev_org.loop_wiring import flow_watch

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_org.core.board import BoardIssue

FIXTURE = Path(__file__).parent / "fixtures" / "flow" / "losses.jsonl"
NOW = datetime(2026, 12, 26, tzinfo=UTC)
SPLIT_SHAPE = "the split proposal does not cover the issue"


def _records() -> list[dict[str, object]]:
    return losses_daily.read_records(FIXTURE)


def _split(summed: losses.Losses) -> losses.Cause:
    return next(cause for cause in summed.causes if cause.shape.startswith(SPLIT_SHAPE))


def test_the_sum_gives_each_cause_its_count_hours_change_engine_and_examples() -> None:
    summed = losses.losses(_records(), NOW)
    split = _split(summed)
    assert split.kind == "split_failed"
    assert split.stops == 46
    assert split.before == 1
    assert split.as_dict()["change"] == 45
    assert split.engines["claude-code"] == 1
    assert split.models["opus"] == 1
    assert len(split.examples) <= losses.EXAMPLES
    assert split.examples[0].startswith(SPLIT_SHAPE)
    assert split.hours > 46
    kinds = {cause.kind for cause in summed.causes}
    assert {"attempt_failed", "checks_failed_again", "conflict", "lane_idle", "unknown"} <= kinds


def test_a_stop_stands_still_until_its_pull_request_merges_and_an_idle_lane_for_its_spell() -> None:
    summed = losses.losses(_records(), NOW)
    by_kind = {cause.kind: cause for cause in summed.causes}
    assert by_kind["conflict"].hours == 2.0
    assert by_kind["lane_idle"].hours == 0.5


def test_a_closed_issue_stands_still_no_longer_than_its_stop() -> None:
    summed = losses.losses(_records(), NOW, open_issues=set())
    assert _split(summed).hours == 3.0


def test_messages_that_differ_only_in_numbers_and_names_are_one_cause() -> None:
    one = losses.shape("the proposal has 1 parts, not between 2 and 6 for `tests/test_a.py::x` in #4101")
    other = losses.shape("the proposal has 0 parts, not between 3 and 7 for `tests/test_b.py::y` in #77")
    assert one == other
    assert losses.shape("checks (3.14)") == losses.shape("checks (3.13)")


def test_a_stop_of_no_known_kind_is_shown_as_unknown_with_its_share() -> None:
    summed = losses.losses(_records(), NOW)
    unknown = [cause for cause in summed.causes if cause.kind == losses.UNKNOWN]
    assert [cause.stops for cause in unknown] == [1]
    assert summed.unknown_share == 1 / summed.total
    assert summed.as_dict()["unknown_share"] == round(1 / summed.total, 3)


def test_the_replayed_46_split_answers_are_one_cause_among_the_largest() -> None:
    summed = losses.losses(_records(), NOW)
    assert summed.causes[0].shape.startswith(SPLIT_SHAPE)
    assert summed.causes[0].stops == 46
    assert sum(1 for cause in summed.causes if cause.kind == "split_failed") == 1


def test_the_loop_records_the_sum_once_a_day_as_flow_losses() -> None:
    emitted: list[tuple[str, dict[str, object]]] = []
    clock = [NOW]
    watch = losses_daily.DailyLosses(
        read=_records, emit=lambda kind, data: emitted.append((kind, data)), now=lambda: clock[0]
    )
    assert watch.step() is True
    clock[0] = NOW + timedelta(hours=2)
    assert watch.step() is False
    clock[0] = NOW + timedelta(days=1, hours=1)
    assert watch.step() is True
    assert [kind for kind, _ in emitted] == [losses_daily.RECORDED, losses_daily.RECORDED]
    assert emitted[0][1]["day"] == "2026-12-26"
    assert json.loads(json.dumps(emitted[0][1]))["stops"] == emitted[0][1]["stops"]


def test_a_day_the_trace_already_holds_is_not_recorded_again() -> None:
    held: dict[str, object] = {"event_type": losses_daily.RECORDED, "payload": {"day": "2026-12-26"}}
    emitted: list[str] = []
    watch = losses_daily.DailyLosses(
        read=lambda: [*_records(), held], emit=lambda kind, _: emitted.append(kind), now=lambda: NOW
    )
    assert watch.step() is False
    assert emitted == []


def test_dev_org_losses_json_gives_the_sum(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dev_org.service.CONFIG_DIR", FIXTURE.parent)
    monkeypatch.setattr(losses_command, "_TRACE", FIXTURE.name)
    assert losses_command.losses(argparse.Namespace(json=True, now=NOW)) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["causes"][0]["kind"] == "split_failed"


def test_the_loop_watch_writes_flow_losses_from_the_trace() -> None:
    emitted: list[str] = []
    watch = flow_watch.daily_losses_watch(FIXTURE, lambda kind, _: emitted.append(kind), now=lambda: NOW)
    watch.step()
    assert emitted == [losses_daily.RECORDED]


def _split_hours_written(issues: Callable[[], list[BoardIssue]]) -> float:
    written: list[dict[str, object]] = []
    watch = flow_watch.daily_losses_watch(
        FIXTURE, lambda _, data: written.append(data), issues=issues, now=lambda: NOW
    )
    watch.step()
    causes = written[0]["causes"]
    assert isinstance(causes, list)
    return float(next(c["hours"] for c in causes if str(c["cause"]).startswith(SPLIT_SHAPE)))


def test_the_loop_watch_reads_the_boards_open_issues_and_survives_a_failed_read() -> None:
    def broken() -> list[BoardIssue]:
        failed = "gh failed"
        raise RuntimeError(failed)

    assert _split_hours_written(list) == 3.0
    assert _split_hours_written(broken) > 46


def test_an_unreadable_trace_reads_as_empty(tmp_path: Path) -> None:
    assert losses_daily.read_records(tmp_path / "missing.jsonl") == []
