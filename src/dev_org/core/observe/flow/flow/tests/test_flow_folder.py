"""The merge-rate diagnosis lives in a folder of its own (issue #2022).

The move into ``dev_org.core.observe.flow.flow`` changes no behaviour: the 18 December
merge stall, replayed through the moved diagnosis, gives exactly the
findings it gave from the old ``flow_diagnosis`` module.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from tests.test_architecture import DECLARED_USES, SRC, undeclared_imports
from tests.test_module_uses_declared import imported_names

from dev_org import cli
from dev_org.core.observe.flow.flow import FlowView, events
from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.entries.commands import diagnose as diagnose_command
from dev_org.entries.commands import modules as module_map
from dev_org.foundation.state.trace_records import trace as follow_trace

if TYPE_CHECKING:
    import pytest

CORE = Path(__file__).resolve().parents[7] / "src" / "dev_org" / "core"
TRACE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "trace_20261218_merge_stall.jsonl"

#: The findings the old ``dev_org.core.flow_diagnosis`` gave for this
#: replay, recorded before the move: kind, subjects, minutes, issues, attempts.
BEFORE_THE_MOVE = [
    ("merge-skipped-again", ("PR #1187", "PR #1597"), 108, (), ()),
    ("merge-conflict-at-head", ("PR #1187", "PR #1597"), 54, (), ()),
    ("engine-stops-early", (), 4, (1583,), ("a-t-GH-1583-1",)),
]


#: What ``dev-org diagnose flow`` printed for this replay from the old flat
#: ``flow_diagnosis`` module (issue #2060): every finding, then every step.
PRINTED_BEFORE_THE_MOVE = [
    "ends: 1 draft",
    (
        "merge-skipped-again: PR #1187 (54 min), PR #1597 (54 min) stalled on skipped again: "
        'PR #1187 "merge conflict with main"; '
        'PR #1597 "green, waits behind the queue head" (issues -; 0 attempts; 108 min lost)'
    ),
    (
        '  evidence: {"reasons": {"PR #1187": "merge conflict with main", '
        '"PR #1597": "green, waits behind the queue head"}, '
        '"rule": "skipped-again", "stalled_minutes": {"PR #1187": 54, "PR #1597": 54}}'
    ),
    (
        "merge-conflict-at-head: PR #1187 in conflict at the head of the merge queue; "
        "green PR #1597 waited behind it (issues -; 0 attempts; 54 min lost)"
    ),
    '  evidence: {"behind": ["PR #1597"], "head": "PR #1187", "since": "2026-12-18T11:30:00+00:00"}',
    (
        "engine-stops-early: 1 attempts ended unfinished well under the engine's 22 minutes "
        "(issues #1583; 1 attempts; 4 min lost)"
    ),
    '  evidence: {"budget_s": 1320, "count": 1, "durations_s": {"a-t-GH-1583-1": 240}, "last_words": {}}',
    "step 1 ends: found - 1 attempts ended",
    "step 2 durations: found - 1 unfinished attempts timed",
    "step 3 same test: missing - no end in the window names a failing test",
    (
        "step 4 transcripts: missing - read the last words of 0 of 1 attempts: "
        "issue #1583: no transcript at the engine's transcript folder"
    ),
    "step 5 re-picks: missing - no pick in the window",
    "step 6 guard: clear - no delivery ended on a refusal",
    "step 7 lanes: clear - no lane waited for a place or a restart",
    "step 8 merge: found - 0 stall records, 2 merge-side causes",
]


def test_the_flow_files_live_in_their_own_folder() -> None:
    parts = {path.name for path in (CORE / "observe" / "flow" / "flow").glob("*.py")}
    assert parts >= {"__init__.py", "events.py", "rate.py", "hourly.py", "diagnosis.py", "response.py"}
    assert sorted(path.name for path in CORE.glob("flow*.py")) == []
    assert not (CORE / "flow.py").exists()


#: Evidence keys added after the move (issue #2202): a merge stall's age and records.
ADDED_SINCE = ("age_minutes", "records")


def _as_before(line: str) -> str:
    """A printed line without the evidence keys added since the move."""
    head, sep, body = line.partition("evidence: ")
    if not sep:
        return line
    evidence = {k: v for k, v in json.loads(body).items() if k not in ADDED_SINCE}
    return head + sep + json.dumps(evidence, sort_keys=True)


def test_diagnosis_of_a_recorded_trace_is_unchanged_by_the_move() -> None:
    until = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
    result = diagnose(follow_trace.read_trace(TRACE), since=until - timedelta(hours=1), until=until)
    printed = [_as_before(line) for line in diagnose_command.lines(result)]
    assert printed == [_as_before(line) for line in PRINTED_BEFORE_THE_MOVE]


def test_the_replayed_merge_stall_shows_its_age_and_records() -> None:
    until = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
    result = diagnose(follow_trace.read_trace(TRACE), since=until - timedelta(hours=1), until=until)
    head = next(f for f in result.findings if f.kind == "merge-conflict-at-head")
    assert head.evidence["age_minutes"] == 54
    assert isinstance(head.evidence["records"], list)
    assert len(head.evidence["records"]) == 6


def test_the_event_log_view_stays_importable_from_the_folder() -> None:
    assert FlowView is events.FlowView


def test_the_replayed_merge_stall_gives_the_same_findings_as_before_the_move() -> None:
    until = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
    result = diagnose(follow_trace.read_trace(TRACE), since=until - timedelta(hours=1), until=until)
    found = [(f.kind, f.subjects, f.minutes, f.issues, f.attempts) for f in result.findings]
    assert found == BEFORE_THE_MOVE


#: The module's name in its ``module.toml`` (issue #2721, MOD-R2).
NAME = "dev_org.core.observe.flow.flow"


def test_the_merge_rate_module_lists_exactly_what_it_imports() -> None:
    modules = module_map.read_modules(SRC)
    flow = next(module for module in modules if module.name == NAME)
    assert flow.folder == CORE / "observe" / "flow" / "flow"
    assert flow.uses, "the merge-rate module's module.toml lists no uses"
    assert undeclared_imports(flow.folder, modules) == []
    imported = imported_names(NAME, modules)
    listed = {use.module for use in flow.uses}
    needed = {module for module in listed for name in imported if module_map.within(name, module)}
    assert listed == needed, "listed under uses, but no file of the merge-rate module imports it"


def test_an_unlisted_import_from_the_merge_rate_module_is_refused(tmp_path: Path) -> None:
    sample = tmp_path / "flow"
    sample.mkdir()
    shutil.copy(CORE / "observe" / "flow" / "flow" / DECLARED_USES, sample / DECLARED_USES)
    (sample / "fine.py").write_text("from dev_org.model.names.labels import READY_LABEL\n")
    (sample / "stray.py").write_text("from dev_org.service.settings import Setting\n")
    assert undeclared_imports(sample, module_map.read_modules(SRC)) == [
        f"{NAME} (stray.py) imports dev_org.service.settings.Setting, which it does not declare",
    ]


def test_the_printed_module_list_and_the_module_map_show_the_merge_rate_module(
    capsys: pytest.CaptureFixture[str],
) -> None:
    flow = next(module for module in module_map.read_modules(SRC) if module.name == NAME)
    assert flow.uses
    block = "\n".join([NAME, *(f"  -> {use.module} [module]" for use in flow.uses), ""])
    assert cli.main(["modules"]) == 0
    assert block in capsys.readouterr().out
    # Only the name is held on the page: main redraws the uses, never a delivery (issue #4315).
    assert NAME in (SRC.parents[1] / "docs" / "design" / "module-map.md").read_text().splitlines()
