"""A cleanup delivery must show the measure it named improved (issue #1691)."""

from __future__ import annotations

from typing import Any

from dev_org.core.delivery.steps.delivery.quality_proof import named_target, prove, table

ISSUE = """## Why

The groomer found too many jobs in one module.

- Module: dev_org.core.observe.report.report
- Measure: extra_jobs
- Today: 3
- Target: 1
"""


def _doc(**modules: dict[str, Any]) -> dict[str, Any]:
    return {"schema": "dev-org.quality.v1", "modules": [{"module": k, **v} for k, v in modules.items()]}


def test_an_issue_without_a_named_measure_needs_no_proof() -> None:
    assert named_target("## Why\n\nA feature.\n") is None


def test_the_groomer_issue_names_module_measure_and_target() -> None:
    target = named_target(ISSUE)
    assert target is not None
    assert (target.module, target.measure, target.target, target.today) == (
        "dev_org.core.observe.report.report",
        "extra_jobs",
        1,
        3,
    )


def test_a_cleanup_without_the_named_gain_is_stopped() -> None:
    target = named_target(ISSUE)
    assert target is not None
    base = _doc(
        **{
            "dev_org.core.observe.report.report": {"extra_jobs": 3, "lines": 900},
            "dev_org.core.totals": {"extra_jobs": 0, "lines": 10},
        }
    )
    # The branch moved code into a new module, but the report keeps its extra jobs.
    head = _doc(
        **{
            "dev_org.core.observe.report.report": {"extra_jobs": 3, "lines": 700},
            "dev_org.core.totals": {"extra_jobs": 0, "lines": 210},
        }
    )
    proof = prove(target, base, head)
    assert not proof.improved
    assert proof.stop_reason == "the cleanup did not improve extra_jobs in dev_org.core.observe.report.report"


def test_a_cleanup_that_reaches_its_target_is_proven() -> None:
    target = named_target(ISSUE)
    assert target is not None
    base = _doc(**{"dev_org.core.observe.report.report": {"extra_jobs": 3}})
    head = _doc(**{"dev_org.core.observe.report.report": {"extra_jobs": 1}})
    proof = prove(target, base, head)
    assert proof.improved
    assert proof.stop_reason is None


def test_a_gain_short_of_the_target_still_stops() -> None:
    target = named_target(ISSUE)
    assert target is not None
    proof = prove(
        target,
        _doc(**{"dev_org.core.observe.report.report": {"extra_jobs": 3}}),
        _doc(**{"dev_org.core.observe.report.report": {"extra_jobs": 2}}),
    )
    assert not proof.improved


def test_the_pr_body_table_shows_named_and_every_touched_measure() -> None:
    target = named_target(ISSUE)
    assert target is not None
    base = _doc(
        **{
            "dev_org.core.observe.report.report": {"extra_jobs": 3, "lines": 900, "coverage": 0.8},
            "dev_org.core.totals": {"extra_jobs": 0, "lines": 10},
            "dev_org.foundation.state": {"lines": 50},
        }
    )
    head = _doc(
        **{
            "dev_org.core.observe.report.report": {"extra_jobs": 1, "lines": 700, "coverage": None},
            "dev_org.core.totals": {"extra_jobs": 0, "lines": 210},
            "dev_org.foundation.state": {"lines": 50},
        }
    )
    text = table(prove(target, base, head), base, head)
    lines = text.splitlines()
    assert lines[4] == "| dev_org.core.observe.report.report | **extra_jobs** | 3 | 1 | 1 |"
    assert "| dev_org.core.observe.report.report | lines | 900 | 700 | |" in lines
    assert "| dev_org.core.observe.report.report | coverage | 0.80 | - | |" in lines
    assert "| dev_org.core.totals | lines | 10 | 210 | |" in lines
    assert not any("dev_org.foundation.state" in line for line in lines)
