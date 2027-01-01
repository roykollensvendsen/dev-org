"""The system's delivery effect: modules touched, first CI red and attempts per merged issue (issue #3742)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import delivery_effect
from dev_org.core.observe.quality.quality.deliveries import source_module
from dev_org.entries.commands import quality

if TYPE_CHECKING:
    import pytest

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC).timestamp()
DAY = 86400.0
QUALITY = "src/dev_org/core/observe/quality/quality/measure.py"


@dataclass
class Delivery:
    """A made-up delivery: its task, pull request, merge day, files, attempts and first CI verdict.

    ``progress_files`` are the files its ``task.progress`` records named (which
    can be only tests); ``changed_files`` are the whole branch's changes, read
    from the ``delivery.ended`` record, and what the module count uses.
    """

    task: str
    pr: str
    days_ago: float
    progress_files: list[str] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    attempts: int = 1
    red: bool = False


def _event(kind: str, days_ago: float, task: str = "", **payload: Any) -> dict[str, Any]:
    at = datetime.fromtimestamp(NOW - days_ago * DAY, tz=UTC).isoformat()
    return {"event_type": kind, "task_id": task, "occurred_at": at, "payload": payload}


def _trace(d: Delivery) -> list[dict[str, Any]]:
    first = "delivery.ci_red" if d.red else "delivery.ready_on_ci"
    events = [_event("task.progress", d.days_ago + 1, d.task, files=d.progress_files)]
    events += [
        _event(
            "delivery.ended", d.days_ago + 0.5, d.task, pr=d.pr, pr_opened=True, changed_files=d.changed_files
        )
    ] * d.attempts
    events.append(_event(first, d.days_ago + 0.2, pr=d.pr))
    events.append(_event("delivery.ready_on_ci", d.days_ago + 0.1, pr=d.pr))
    events.append(_event("pr.merged", d.days_ago, pr=d.pr))
    return events


def _two_modules() -> list[str]:
    return [QUALITY, "src/dev_org/entries/tui/app.py"]


TRACE = [
    # t-1's progress records name only a test; its branch changed two modules.
    *_trace(Delivery("t-1", "11", 1, progress_files=["tests/test_x.py"], changed_files=_two_modules())),
    *_trace(
        Delivery(
            "t-2",
            "12",
            2,
            progress_files=[QUALITY],
            changed_files=[QUALITY, "src/dev_org/cli.py"],
            attempts=3,
            red=True,
        )
    ),
    *_trace(
        Delivery(
            "t-3",
            "13",
            3,
            progress_files=[
                "src/dev_org/cli.py",
                "src/dev_org/core/merge/steps/merge/s.py",
                "src/dev_org/entries/tui/a.py",
            ],
            changed_files=[
                "src/dev_org/cli.py",
                "src/dev_org/core/merge/steps/merge/s.py",
                "src/dev_org/entries/tui/a.py",
            ],
            attempts=2,
        )
    ),
]


def test_this_week_shows_the_three_numbers_with_how_many_deliveries_they_come_from() -> None:
    week = delivery_effect.delivery_effect(TRACE, source_module, NOW)["last_7_days"]

    assert week["modules_per_merged_delivery"] == {"value": 2, "deliveries": 3}
    assert week["first_ci_red_share"] == {"value": 0.333, "deliveries": 3}
    assert week["attempts_per_merged_issue"] == {"value": 2, "deliveries": 3}


def test_an_empty_week_reads_as_no_data_not_as_zero() -> None:
    before = delivery_effect.delivery_effect(TRACE, source_module, NOW)["7_days_before"]

    for name in ("modules_per_merged_delivery", "first_ci_red_share", "attempts_per_merged_issue"):
        assert before[name] == {"value": None, "deliveries": 0}


def test_a_delivery_merged_eight_days_ago_counts_in_the_week_before() -> None:
    trace = _trace(
        Delivery(
            "t-9",
            "19",
            8,
            progress_files=["src/dev_org/cli.py"],
            changed_files=["src/dev_org/cli.py"],
            attempts=4,
            red=True,
        )
    )

    effect = delivery_effect.delivery_effect(trace, source_module, NOW)

    assert effect["7_days_before"]["attempts_per_merged_issue"] == {"value": 4, "deliveries": 1}
    assert effect["7_days_before"]["first_ci_red_share"] == {"value": 1.0, "deliveries": 1}
    assert effect["last_7_days"]["attempts_per_merged_issue"]["value"] is None


def test_a_delivery_counts_the_modules_of_its_changed_files_not_its_progress() -> None:
    trace = _trace(
        Delivery(
            "t-21",
            "21",
            1,
            progress_files=["tests/test_only.py"],
            changed_files=["src/dev_org/cli.py", "src/dev_org/entries/tui/app.py"],
        )
    )

    week = delivery_effect.delivery_effect(trace, source_module, NOW)["last_7_days"]

    assert week["modules_per_merged_delivery"] == {"value": 2, "deliveries": 1}


def test_a_merged_delivery_without_changed_files_is_left_out_of_the_median() -> None:
    trace = [
        *_trace(Delivery("t-31", "31", 1, progress_files=[QUALITY], changed_files=["src/dev_org/cli.py"])),
        *_trace(Delivery("t-32", "32", 2, progress_files=["tests/test_only.py"])),
    ]

    week = delivery_effect.delivery_effect(trace, source_module, NOW)["last_7_days"]

    assert week["modules_per_merged_delivery"] == {"value": 1, "deliveries": 1}


def test_a_week_with_only_deliveries_without_changed_files_reads_as_null() -> None:
    trace = _trace(Delivery("t-41", "41", 1, progress_files=["tests/test_only.py"]))

    week = delivery_effect.delivery_effect(trace, source_module, NOW)["last_7_days"]

    assert week["modules_per_merged_delivery"] == {"value": None, "deliveries": 0}


def test_quality_json_carries_the_delivery_effect_from_the_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "follow.jsonl").write_text("\n".join(json.dumps(e) for e in TRACE) + "\n", encoding="utf-8")
    monkeypatch.setattr(quality, "kept_or_measured", lambda _checkout: {"modules": []})
    monkeypatch.setattr("dev_org.core.observe.quality.quality.deliveries.recent", dict)
    monkeypatch.setattr("dev_org.foundation.state.forms.config_dir", lambda: tmp_path)
    monkeypatch.setattr("time.time", lambda: NOW)

    doc = quality.as_the_tab_sees_it(tmp_path)

    assert doc["delivery_effect"]["last_7_days"]["modules_per_merged_delivery"]["deliveries"] == 3


def test_the_module_map_explains_the_three_numbers() -> None:
    note = (Path(__file__).resolve().parents[7] / "docs/design/module-map.md").read_text(encoding="utf-8")

    for name in ("modules_per_merged_delivery", "first_ci_red_share", "attempts_per_merged_issue"):
        assert f"`{name}`" in note
    assert "changed_files" in note
    assert "the whole branch's changes" in note
