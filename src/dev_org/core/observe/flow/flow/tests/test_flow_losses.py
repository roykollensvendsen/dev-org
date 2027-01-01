"""The daily sum of what stopped work, by cause (issue #4500)."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import ready_on_ci
from dev_org.core.observe.flow.flow import losses, losses_daily, self_questions
from dev_org.entries.commands import losses as losses_command
from dev_org.service.loop.loop_wiring import flow_watch

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_org.model.board.board import BoardIssue

FIXTURE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "flow" / "losses.jsonl"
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
    rebase = next(cause for cause in summed.causes if cause.shape.startswith("the rebase onto main"))
    assert rebase.hours == 2.0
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
    monkeypatch.setattr("dev_org.service.loop.service.CONFIG_DIR", FIXTURE.parent)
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


#: The deliveries issue #4618 quotes, which all ended with "opened a draft pull request".
REPLAYED = {"3806", "4595", "4584", "1824", "4585"}
AFTER_REPLAY = datetime(2026, 12, 26, 12, tzinfo=UTC)


def _draft(pr: str, why: str, hour: int) -> dict[str, object]:
    payload = {"issue": f"GH-{pr}0", "pr": pr, "pr_opened": True, "draft": True, "draft_reason": why}
    payload["reason"] = "opened a draft pull request"
    at = f"2026-12-25T{hour:02}:00:00+00:00"
    return {"event_type": "delivery.ended", "occurred_at": at, "payload": payload}


def _red(pr: str, hour: int) -> dict[str, object]:
    payload = {"pr": pr, "failing": ["checks (3.14)", "checks (3.14, 1)", "secrets"]}
    at = f"2026-12-25T{hour:02}:00:00+00:00"
    return {"event_type": "delivery.ci_red", "occurred_at": at, "payload": payload}


def _counted(records: list[dict[str, object]]) -> list[tuple[str, str, str]]:
    return [(stop.kind, stop.message, stop.subject) for stop in losses.read_stops(records, NOW)]


def test_a_waiting_draft_stops_only_when_ci_fails_it_and_other_drafts_keep_their_own_reason() -> None:
    drafts = [_draft("1", "waiting on CI", 1), _draft("2", "waiting on CI", 1)]
    drafts += [_draft("3", "checks failed", 1), _draft("4", "partial", 1)]
    left = [("draft_left", "checks failed", "30"), ("draft_left", "partial", "40")]
    assert _counted(drafts) == left
    red = ("draft_failed_on_ci", "CI failed: checks, secrets", "20")
    assert _counted([*drafts, _red("2", 2)]) == [*left, red]


def test_ci_failing_a_draft_already_counted_adds_no_second_stop() -> None:
    assert len(_counted([_draft("1", "waiting on CI", 1), _red("1", 2), _red("1", 3)])) == 1
    assert len(_counted([_draft("1", "checks failed", 1), _red("1", 2)])) == 1
    assert len(_counted([_draft("1", "waiting on CI", 1), _draft("1", "failed", 2), _red("1", 3)])) == 1


def test_a_draft_ci_failed_stands_still_from_the_red_until_its_issue_is_picked_again() -> None:
    picked: dict[str, object] = {"event_type": "loop.picked", "payload": {"external_id": "10"}}
    picked["occurred_at"] = "2026-12-25T05:00:00+00:00"
    records = [_draft("1", "waiting on CI", 1), _red("1", 3), picked]
    assert [stop.still_h for stop in losses.read_stops(records, NOW)] == [2.0]


def test_the_trace_reader_keeps_ci_s_red_for_the_daily_sum(tmp_path: Path) -> None:
    trace = tmp_path / "trace.jsonl"
    records = [_draft("1", "waiting on CI", 1), _red("1", 2)]
    trace.write_text("".join(f"{json.dumps(record)}\n" for record in records), encoding="utf-8")
    summed = losses.losses(losses_daily.read_records(trace), NOW)
    assert [cause.kind for cause in summed.causes] == ["draft_failed_on_ci"]


def test_the_replayed_draft_endings_are_no_failed_attempts() -> None:
    replayed = [s for s in losses.read_stops(_records(), AFTER_REPLAY) if s.subject in REPLAYED]
    assert {(s.subject, s.kind, s.message) for s in replayed} == {
        ("4595", "draft_left", "partial"),
        ("4584", "draft_left", "failed"),
    }
    causes = losses.losses(_records(), AFTER_REPLAY).causes
    assert not any("draft pull request" in cause.shape for cause in causes)


def test_the_daily_session_is_shown_the_records_behind_a_draft_reason() -> None:
    loss = self_questions.Loss("draft_left", "partial", ("partial",), {})
    found = self_questions.example_records(_records(), loss, AFTER_REPLAY)
    assert [record.get("external_id") for record in found] == ["GH-4595"]


def test_the_sum_knows_a_waiting_draft_by_the_reason_the_delivery_writes() -> None:
    assert losses.WAITING_ON_CI == ready_on_ci.WAITING_ON_CI


REFUSED_AT = "2026-12-25T00:22:55+00:00"


def _refused(issue: str, engine: str, why: str) -> dict[str, object]:
    payload = {"external_id": issue, "engine": engine, "why": why}
    return {"event_type": "loop.engine_refused", "occurred_at": REFUSED_AT, "payload": payload}


def test_an_issue_one_engine_refused_waits_for_another_lane_without_a_stop_or_lost_hours() -> None:
    why = "claude-code's own attempt at this issue ended unfinished, and opencode has lanes"
    records = [_refused("GH-4001", "claude-code", why)]
    assert not losses.is_stop("loop.engine_refused")
    assert losses.read_stops(records, NOW) == []
    summed = losses.losses(records, NOW)
    assert summed.total == 0
    assert sum(cause.hours for cause in summed.causes) == 0.0


def test_the_replayed_engine_refusals_end_as_no_unknown_stop() -> None:
    whys = {"claude-code": "claude-code's own attempt ended unfinished", "opencode": "size over the limit"}
    records = [_refused(f"GH-{n}", engine, why) for n in range(4000, 4005) for engine, why in whys.items()]
    summed = losses.losses(_records() + records, NOW)
    assert not any("loop.engine_refused" in cause.examples for cause in summed.causes)
    assert summed.total == losses.losses(_records(), NOW).total


#: The hunk PR #1633 was returned on, every 2 minutes on one head, on 18.12 (issue #5317).
HUNK = "src/dev_org/core/merge.py:40-52"


def _returns() -> list[losses.Stop]:
    return [stop for stop in losses.read_stops(_records(), NOW) if stop.subject == "pr:1633"]


def test_repeated_returns_on_one_head_are_one_stop_that_ends_when_the_pr_is_closed() -> None:
    returns = _returns()
    assert len(returns) == 1
    assert returns[0].still_h == 2.0
    assert returns[0].message == HUNK
    assert (returns[0].engine, returns[0].model) == ("codex", "gpt-5")


def test_a_return_on_a_new_head_or_with_new_hunks_is_a_new_stop() -> None:
    def back(minute: int, head: str, hunk: str) -> dict[str, object]:
        payload = {"pr": "9", "head": head, "hunks": [hunk]}
        return {
            "event_type": "merge.conflict_returned",
            "occurred_at": f"2026-12-20T08:{minute:02}:00+00:00",
            "payload": payload,
        }

    records = [
        back(0, "a", "x.py:1-2"),
        back(2, "a", "x.py:1-2"),
        back(4, "b", "x.py:1-2"),
        back(6, "b", "y.py:3-4"),
    ]
    assert [stop.message for stop in losses.read_stops(records, NOW)] == ["x.py:1-2", "x.py:1-2", "y.py:3-4"]


def test_the_replayed_returns_no_longer_end_as_one_bare_conflict_cause() -> None:
    summed = losses.losses(_records(), NOW)
    conflicts = [cause for cause in summed.causes if cause.kind == "conflict"]
    assert all(cause.shape != "merge.conflict_returned" for cause in conflicts)
    burst = next(cause for cause in conflicts if HUNK in cause.examples)
    assert (burst.stops, burst.hours, dict(burst.engines)) == (1, 2.0, {"codex": 1})


#: PR #4166's red run, written failed again three times on 25.12, each handed back (issue #5607).
RUN = ("4166", "4f0c2d1", "51766201730")


def _again(minute: int, run: str = RUN[2]) -> dict[str, object]:
    pr, head, _ = RUN
    payload = {"pr": pr, "check": "checks (3.14)", "head_sha": head, "run_id": run, "attempt": "2"}
    return {
        "event_type": "ci.failed_again",
        "occurred_at": f"2026-12-25T{minute // 60:02}:{minute % 60:02}:00+00:00",
        "payload": payload,
    }


def _handback(minute: int, run: str = RUN[2]) -> dict[str, object]:
    pr, head, _ = RUN
    review = {"state": "CI_FAILED", "submitted_at": "", "author": "checks (3.14)", "id": f"ci-{head}-{run}"}
    payload = {"external_id": "GH-4150", "title": "t", "pr": pr, "review": review}
    at = f"2026-12-25T{minute // 60:02}:{minute % 60:02}:07+00:00"
    return {"event_type": "ci.handback", "occurred_at": at, "payload": payload}


def test_a_failed_again_note_answered_by_a_hand_back_on_its_run_is_no_stop() -> None:
    answered = [_again(620), _handback(620)]
    other_run = [_again(640, run="1"), _handback(640, run="2")]
    stops = losses.read_stops(answered + other_run, NOW)
    assert [(stop.kind, losses.message(stop.record)) for stop in stops] == [
        ("checks_failed_again", "checks (3.14)")
    ]
    assert stops[0].at == losses.read_stops(other_run, NOW)[0].at


def test_a_pull_requests_stop_ends_when_its_issue_is_picked_again() -> None:
    picked: dict[str, object] = {
        "event_type": "loop.picked",
        "occurred_at": "2026-12-25T13:00:00+00:00",
        "payload": {"external_id": "GH-4150"},
    }
    records = [_handback(600), _again(620, run="1"), picked]
    (stop,) = losses.read_stops(records, NOW)
    assert stop.subject == "pr:4166"
    assert round(stop.still_h, 2) == 2.67


def test_the_replayed_red_reruns_end_as_no_checks_failed_again_stop() -> None:
    replay = [record for minute in (620, 637, 697) for record in (_again(minute), _handback(minute))]
    summed = losses.losses(_records() + replay, NOW)
    again = [cause for cause in summed.causes if cause.kind == "checks_failed_again"]
    assert not any(stop.record in replay for stop in losses.read_stops(_records() + replay, NOW))
    assert sum(cause.stops for cause in again) == 2  # the fixture's own two, which no hand-back answered


def _trace(tmp_path: Path, records: list[dict[str, object]]) -> Path:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    return trace


def _failed_again_stops(records: list[dict[str, object]], now: datetime) -> int:
    summed = losses.losses(records, now)
    return sum(cause.stops for cause in summed.causes if cause.kind == "checks_failed_again")


def test_a_hand_back_read_from_the_trace_file_takes_back_its_failed_again_note(tmp_path: Path) -> None:
    read = losses_daily.read_records(_trace(tmp_path, [_again(620), _handback(620)]))
    assert [record["event_type"] for record in read] == ["ci.failed_again", "ci.handback"]
    assert _failed_again_stops(read, NOW) == 0


#: PR #6099's red run on 30.12, written failed again twice and handed back each time (issue #6187).
RUN_6099 = ("6099", "7616e624", "52806630089")


def _pair_6099(at: str, back: str) -> list[dict[str, object]]:
    pr, head, run = RUN_6099
    note = {"pr": pr, "check": "checks (3.14)", "head_sha": head, "run_id": run, "attempt": "2"}
    review = {"state": "CI_FAILED", "submitted_at": "", "author": "checks (3.14)", "id": f"ci-{head}-{run}"}
    handback = {"external_id": "GH-6098", "title": "t", "pr": pr, "review": review}
    return [
        {"event_type": "ci.failed_again", "occurred_at": f"2026-12-30T{at}+00:00", "payload": note},
        {"event_type": "ci.handback", "occurred_at": f"2026-12-30T{back}+00:00", "payload": handback},
    ]


def test_the_replayed_pr_6099_notes_end_as_no_checks_failed_again_stop(tmp_path: Path) -> None:
    replay = _pair_6099("18:22:12", "18:22:13") + _pair_6099("18:48:26", "18:48:29")
    read = losses_daily.read_records(_trace(tmp_path, replay))
    assert _failed_again_stops(read, datetime(2026, 12, 31, tzinfo=UTC)) == 0


#: The words the loop wrote while the machine stayed busy, from issue #5897.
HELD = (
    "load 15.0 is above 12 on 12 cores",
    "load 16.4 is above 12 on 12 cores",
    "load 16.9 is above 12 on 12 cores",
    "load 19.2 is above 12 on 12 cores",
    "load 17.9 is above 12 on 12 cores",
)


def _held(issue: str, minute: int, reason: str) -> dict[str, object]:
    payload = {"external_id": issue, "reason": reason, "load_1m": 25.0, "max_load": 24.0}
    return {
        "event_type": "loop.lane_held",
        "occurred_at": f"2026-12-25T00:{minute:02}:00+00:00",
        "payload": payload,
    }


def _picked(issue: str, minute: int) -> dict[str, object]:
    at = f"2026-12-25T00:{minute:02}:00+00:00"
    return {"event_type": "loop.picked", "occurred_at": at, "payload": {"external_id": issue}}


def test_an_issue_held_on_every_look_is_one_stop_from_its_first_hold_until_it_is_picked() -> None:
    records = [
        _held("GH-5771", minute, reason) for minute, reason in zip((0, 3, 7, 11, 15), HELD, strict=True)
    ]
    (stop,) = losses.read_stops([*records, _picked("GH-5771", 30)], NOW)
    assert (stop.kind, stop.message, stop.still_h) == ("hold", HELD[0], 0.5)


def test_a_hold_after_the_issue_was_picked_is_a_new_stop() -> None:
    records = [_held("GH-5883", 0, HELD[0]), _picked("GH-5883", 10), _held("GH-5883", 20, HELD[1])]
    assert [stop.message for stop in losses.read_stops(records, NOW)] == [HELD[0], HELD[1]]


def test_the_replayed_holds_end_as_no_hold_stop_beyond_each_issues_first() -> None:
    replay = [
        _held(issue, minute, reason) for issue in ("GH-5771", "GH-5883") for minute, reason in enumerate(HELD)
    ]
    stops = losses.read_stops(_records() + replay, NOW)
    held = [stop for stop in stops if stop.record in replay]
    assert [(stop.subject, stop.message) for stop in held] == [("5771", HELD[0]), ("5883", HELD[0])]
    assert not any(stop.record in replay[1:5] + replay[6:] for stop in stops)
