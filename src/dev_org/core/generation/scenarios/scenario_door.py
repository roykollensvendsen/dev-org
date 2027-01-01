"""The core's front door to scenarios: reset, run, keep and compare them (issue #3595, epic #3322).

A scenario is a prepared backlog of known faults that dev-org runs through
to test itself. The commands that reset, run and compare scenarios import
this module and no other scenario module of the core, so a change inside
those stays behind the door as long as the names below keep their meaning.
The contracts a caller fulfils are here too: ``ScenarioBoard``,
``ScenarioLoop``, ``CaseWatch`` and ``CaseNotes``. The caller picks the adapters behind
them (ADR-DEV-012), and the door imports none.
"""

from __future__ import annotations

from dev_org.core.generation.scenarios.scenario import (
    ResetReport,
    Scenario,
    ScenarioBoard,
    ScenarioError,
    load_scenario,
    reset,
)
from dev_org.core.generation.scenarios.scenario_compare import (
    RunComparison,
    compare_newest,
    comparison_json,
    comparison_text,
)
from dev_org.core.generation.scenarios.scenario_history import (
    append_run,
    history_text,
    read_history,
    run_record,
)
from dev_org.core.generation.scenarios.scenario_run import (
    CaseNotes,
    CaseReading,
    CaseRow,
    CaseWatch,
    ScenarioLoop,
    deadline,
    report_json,
    report_text,
    run,
)

__all__ = [
    "CaseNotes",
    "CaseReading",
    "CaseRow",
    "CaseWatch",
    "ResetReport",
    "RunComparison",
    "Scenario",
    "ScenarioBoard",
    "ScenarioError",
    "ScenarioLoop",
    "append_run",
    "compare_newest",
    "comparison_json",
    "comparison_text",
    "deadline",
    "history_text",
    "load_scenario",
    "read_history",
    "report_json",
    "report_text",
    "reset",
    "run",
    "run_record",
]
