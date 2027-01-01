"""Every delivery start in the log has exactly one end that says how it went (issue #5705).

DEL-R2 asks that each ``delivery.started`` gets exactly one end, and LOG-R5
that the end says how the attempt went. One test runs an attempt to each way
an attempt can end and reads the test's own log: five through the runner's
own ``deliver`` on a real git copy, with the issue read from a board folder,
and the sixth through ``dev-org stop <issue>`` on a running attempt. A start
is written as the loop writes it, naming the attempt id the run then uses.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.test_stopped_note_posted import CHECKED, ISSUE, NOT_MET, _Board, _Rig

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.adapters.gateway.board_dir import BOARD_DIR_ENV, BoardDirAdapter
from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.observe.log.log import FileLogStore, make_record
from dev_org.entries.commands.stop import stop_issue
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, OUTCOME_FAILED, AttemptOutcome, CriterionEvidence
from dev_org.service.delivery.attempt_records import save_attempts, state_dir
from dev_org.service.hosts import workspace_wiring
from dev_org.service.journal.sinks.record_builders import RECORD_BUILDERS, FollowedEvent

if TYPE_CHECKING:
    import pathlib

NUMBER = int(ISSUE.removeprefix("GH-"))
START = "delivery.started"
#: The records that end an attempt: the runner's own end and the log's end (DEL-R2).
ENDS = ("delivery.ended", "delivery.finished", "pr.merged")

#: Each ending: the issue body the board folder holds, and its state there.
ENDINGS: dict[str, tuple[str, str]] = {
    "ready pull request": ("Improve the docs.", "OPEN"),
    "partial draft": ("Improve the docs.", "OPEN"),
    "no change": ("Improve the docs.\n\nScripted: fail-first\n", "OPEN"),
    "guard refusal": ("Improve the docs.", "CLOSED"),
    "engine error": ("Improve the docs.\n\nScripted: never\n", "OPEN"),
    "stopped by the operator": ("Improve the docs.", "OPEN"),
}


class _FolderBoard(_Board):
    """The gateway double, whose issue is read from the board folder (GEN-R44)."""

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__()
        self.folder = BoardDirAdapter(str(folder))

    def read_issue(self, external_id: str) -> dict[str, object]:
        issue = self.folder.read_issue(external_id.removeprefix("GH-"))
        return super().read_issue(external_id) | {
            "title": issue["title"],
            "body": issue["body"],
            "state": str(issue["state"]).lower(),
        }


def _board_folder(root: pathlib.Path, body: str, state: str) -> pathlib.Path:
    """A board folder holding the one issue, as ``gh issue view`` prints it."""
    folder = root / "board"
    (folder / "issues").mkdir(parents=True)
    issue = {"number": NUMBER, "title": "Improve the docs", "body": body, "labels": [{"name": "ready"}]}
    issue |= {"milestone": None, "state": state, "comments": []}
    (folder / "issues" / f"{NUMBER}.json").write_text(json.dumps(issue), encoding="utf-8")
    cards = {"project": "example/shop", "cards": [{"number": NUMBER, "column": "Ready", "now": "ready"}]}
    (folder / "project.json").write_text(json.dumps(cards), encoding="utf-8")
    return folder


def _attempt_id(ending: str) -> str:
    """The attempt id the start names and the run uses, in the log's own form."""
    return f"a-t-{ISSUE}-{list(ENDINGS).index(ending) + 1:012x}"


def _start(attempt_id: str) -> dict[str, object]:
    """The start record of one attempt, as the loop writes it before the engine runs."""
    return {"event_type": START, "attempt_id": attempt_id, "external_id": ISSUE, "payload": {"attempt": 1}}


class _Endings:
    """Run one attempt to each ending, all writing to one log the test keeps."""

    def __init__(self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path
        self.patch = monkeypatch
        self.log: list[dict[str, object]] = []
        self.named: dict[str, str] = {}

    def run(self, ending: str) -> None:
        """One attempt from its start to the ending named."""
        attempt_id = self.named[ending] = _attempt_id(ending)
        place = self.root / ending.replace(" ", "-")
        body, state = ENDINGS[ending]
        folder = _board_folder(place, body, state)
        if ending == "stopped by the operator":
            self.log.extend(_stopped(place, folder, attempt_id, self.patch))
            return
        self.log.append(_start(attempt_id))
        _deliver(_rig(place, folder, self.patch, self.log), ending, attempt_id)


def _rig(place: pathlib.Path, folder: pathlib.Path, monkeypatch: pytest.MonkeyPatch, log: list[Any]) -> _Rig:
    """A fresh working copy whose runner journals into the test's log."""
    place.mkdir(parents=True, exist_ok=True)
    rig = _Rig(place, monkeypatch)
    rig.board = rig.gateway = _FolderBoard(folder)
    rig.events = log
    return rig


def _judged(monkeypatch: pytest.MonkeyPatch, kind: str, evidence: str) -> None:
    """Judge the next attempt's pull request as ``kind`` with this evidence."""
    judged = AttemptOutcome(kind, (CriterionEvidence(1, "a criterion", evidence),))
    monkeypatch.setattr("dev_org.core.delivery.steps.delivery.attempt.attempt_outcome", lambda **_: judged)


def _deliver(rig: _Rig, ending: str, attempt_id: str) -> None:
    """Run the runner's own ``deliver`` once, to the ending named."""
    engine: object = rig.engine
    if ending == "ready pull request":
        _judged(rig.patch, OUTCOME_COMPLETE, CHECKED)
    elif ending == "partial draft":
        _judged(rig.patch, OUTCOME_FAILED, NOT_MET)
    else:
        engine = ScriptedEngine()
    runner = DeliveryRunner(
        workspace=rig.work,
        gateway=cast("Any", rig.gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=("false",),
        worktrees_root=rig.root / "trees",
        scratch_root=rig.root / "scratch",
        event_sink=rig.events.append,
    )
    runner.claims_root = rig.root / "claims"
    try:
        runner.deliver(external_id=ISSUE, attempt_id=attempt_id)
    except DeliveryError:
        assert ending in {"no change", "guard refusal", "engine error"}, f"{ending} raised"


def _stopped(
    place: pathlib.Path, folder: pathlib.Path, attempt_id: str, monkeypatch: pytest.MonkeyPatch
) -> list[dict[str, object]]:
    """A running attempt ended by ``dev-org stop <issue>``; the log store's records."""
    monkeypatch.setenv("XDG_STATE_HOME", str(place / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(place / "log"))
    monkeypatch.setenv(BOARD_DIR_ENV, str(folder))
    store = FileLogStore(place / "log", under_test=False)
    started = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
    payload: dict[str, object] = {
        "engine": "scripted",
        "model": None,
        "node": "local",
        "branch": "devorg/5705-docs",
    }
    payload |= {"of": 3, "failures": 0, "ends_by": None, "kept": None, "engine_session": None}
    store.append(
        make_record(START, "example/shop", payload, issue=NUMBER, attempt=1, ids={"attempt": attempt_id})
    )
    entry = {"phase": "engine", "attempt": 1, "attempt_id": attempt_id, "started_at": started.isoformat()}
    save_attempts(state_dir(), {str(NUMBER): entry | {"commits": 0}})
    clock = workspace_wiring.clock()
    seams = stop_issue.StopSeams(board=workspace_wiring.folder_cards(clock), clock=clock)
    assert stop_issue.stop_issue(argparse.Namespace(), number=NUMBER, seams=seams) == 0
    return [_from_store(record, attempt_id) for record in store.read_all()]


def _from_store(record: Any, attempt_id: str) -> dict[str, object]:
    """A log store record in the trace's shape; an end that names only its number gets its start's id."""
    named = record.ids.get("attempt") or (attempt_id if record.attempt == 1 else None)
    return {"event_type": record.event_type, "attempt_id": named, "payload": dict(record.payload)}


def _outcome(record: dict[str, object]) -> str:
    """How the end says the attempt went; the runner's end as the log page reads it."""
    payload = cast("dict[str, object]", record.get("payload") or {})
    if record["event_type"] == "delivery.ended":
        built = RECORD_BUILDERS["delivery.ended"](FollowedEvent(record, payload, NUMBER, None))
        payload = dict(built.payload) if built is not None else {}
    return str(payload.get("outcome") or "")


def unended(log: list[dict[str, object]], named: dict[str, str]) -> list[str]:
    """Each ending whose start lacks exactly one end with an outcome, in words."""
    ends: dict[object, list[str]] = {}
    for record in log:
        if record["event_type"] in ENDS:
            ends.setdefault(record.get("attempt_id"), []).append(_outcome(record))
    faults = []
    for ending, attempt_id in named.items():
        found = ends.get(attempt_id, [])
        if len(found) != 1 or not found[0]:
            faults.append(f"{ending}: {len(found)} end(s) with outcomes {found}")
    return faults


#: Words each ending's end gives as its reason, so a run that ended some other way is caught.
REASONS = {
    "ready pull request": "opened a pull request",
    "partial draft": "opened a draft pull request",
    "no change": "the engine changed nothing",
    "guard refusal": "the issue is closed",
    "engine error": "the engine could not deliver: Scripted: never",
    "stopped by the operator": "stopped_by_operator",
}


def reasons(log: list[dict[str, object]], named: dict[str, str]) -> dict[str, str]:
    """Each ending's name and the reason its end gave."""
    by_id = {r.get("attempt_id"): r for r in log if r["event_type"] in ENDS}
    found = {}
    for ending, attempt_id in named.items():
        payload = cast("dict[str, object]", by_id[attempt_id].get("payload") or {})
        found[ending] = str(payload.get("reason") or "")
    return found


@pytest.fixture
def endings(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Endings:
    """Every ending run once into one log; no attempt gets a second engine turn for a red check."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    runs = _Endings(tmp_path, monkeypatch)
    for ending in ENDINGS:
        runs.run(ending)
    return runs


def test_every_ending_gives_its_start_exactly_one_end_with_an_outcome(endings: _Endings) -> None:
    """AC1 and AC2: six endings, six starts, and each start has one end that says how it went."""
    starts = [str(record["attempt_id"]) for record in endings.log if record["event_type"] == START]
    assert sorted(starts) == sorted(endings.named.values())
    assert unended(endings.log, endings.named) == []
    for ending, reason in reasons(endings.log, endings.named).items():
        assert REASONS[ending] in reason, f"{ending} ended another way: {reason}"


def test_a_start_whose_end_is_left_out_is_named_by_its_ending(endings: _Endings) -> None:
    """AC3: remove one end on purpose, and the check names the ending that lost it."""
    for ending, attempt_id in endings.named.items():
        kept = [r for r in endings.log if not (r["event_type"] in ENDS and r.get("attempt_id") == attempt_id)]
        assert unended(kept, endings.named) == [f"{ending}: 0 end(s) with outcomes []"]
