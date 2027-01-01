"""The stage table of ``dev-org flow --stages`` prints the same rows whatever the data looks like.

The table shows how long work spends in each stage on its way to a merge
(CLI-R50). These tests pin every printed row, padding included, for complete,
missing and malformed stage data, so checking the data and wording the rows
can be separate steps without the table changing (issue #2788, issue #2840).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import flow as flow_module
from dev_org.entries.commands.flow import _print_stages

_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
_YESTERDAY = _NOW - timedelta(days=1)
_LIMIT = 10

_COMPLETE = [
    {
        "key": "ready",
        "label": "Ready",
        "median_seconds": 4320,
        "count_now": 12,
        "oldest": {"external_id": "GH-7", "entered_at": _YESTERDAY, "seconds": 86400},
    },
    {
        "key": "review",
        "label": "Waiting for review",
        "median_seconds": 38.9,
        "count_now": 1,
        "oldest": {"external_id": "GH-8", "entered_at": _NOW - timedelta(minutes=24), "seconds": 1440},
    },
]
_MALFORMED = [
    "not a row",
    None,
    {"label": 7, "median_seconds": True, "count_now": True, "oldest": "GH-1"},
    {
        "label": "Odd",
        "median_seconds": "60",
        "count_now": "3",
        "oldest": {"external_id": "GH-2", "seconds": "9"},
    },
]


@pytest.mark.parametrize(
    ("stage_rows", "lines"),
    [
        pytest.param(
            _COMPLETE,
            [
                "stage               median  now  oldest",
                f"Ready               1h 12m  12   GH-7, since yesterday {cli_view.clock(_YESTERDAY)}",
                "Waiting for review  38s     1    GH-8, 24m 00s",
            ],
            id="complete",
        ),
        pytest.param(
            [{"key": "merge", "median_seconds": 4320, "count_now": 3}],
            [
                "stage  median  now  oldest",
                "merge  1h 12m  3    ",
            ],
            id="no label",
        ),
        pytest.param(
            [{"key": "ready", "label": "Ready", "median_seconds": None, "count_now": 3}],
            [
                "stage  median   now  oldest",
                "Ready  unknown  3    ",
            ],
            id="no median",
        ),
        pytest.param(
            [{}, {"key": "merge", "label": ""}, {"key": "ci", "count_now": 1234, "oldest": {}}],
            [
                "stage  median   now   oldest",
                "       unknown  0     ",
                "merge  unknown  0     ",
                "ci     unknown  1234  ",
            ],
            id="values missing",
        ),
        pytest.param([], ["stage  median  now  oldest"], id="no stages"),
        pytest.param(
            _MALFORMED,
            [
                "stage  median   now  oldest",
                "7      unknown  0    ",
                "Odd    unknown  0    GH-2",
            ],
            id="malformed rows",
        ),
        pytest.param(None, [], id="the stages are null"),
        pytest.param({"label": "Ready"}, [], id="the stages are not a list"),
    ],
)
def test_the_stage_table_keeps_every_printed_row(
    capsys: pytest.CaptureFixture[str], stage_rows: object, lines: list[str]
) -> None:
    """The table follows the two heading lines and a blank one, and nothing else is printed."""
    report = {"project": "acme/shop", "stages": {"merged": 2, "stages": stage_rows}}

    _print_stages(report, read_at=_NOW)

    printed = capsys.readouterr()
    assert printed.out.split("\n") == [
        "2 merged today, lead time unknown",
        cli_view.read_line("acme/shop", _NOW),
        "",
        *lines,
        "",
    ]
    assert printed.err == ""


def _too_complex(path: Path) -> dict[str, int]:
    """The functions in one file over the limit, counted the way the quality report counts them."""
    facts = PythonAdapter().read(path.parent, path)
    counts = {f.name: f.complexity or 0 for f in facts.functions or ()}
    return {name: count for name, count in counts.items() if count > _LIMIT}


def test_no_step_of_the_command_grows_past_complexity_ten(tmp_path: Path) -> None:
    """Every function of the command is within the limit, and one that is not would be named."""
    command = Path(flow_module.__file__)
    branches = "".join(f"    if x == {n}:\n        return {n}\n" for n in range(_LIMIT))
    grown = tmp_path / "grown.py"
    grown.write_text(f"{command.read_text(encoding='utf-8')}\n\ndef grown(x):\n{branches}", encoding="utf-8")

    assert _too_complex(command) == {}
    assert _too_complex(grown) == {"grown": _LIMIT + 1}
