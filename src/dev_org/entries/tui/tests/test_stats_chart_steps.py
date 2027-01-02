"""What the Time in each stage and Time in checks charts ask of the plot library (issue #2705).

A stand-in for the plot writes down every call a chart makes, so splitting the
functions that draw them cannot change a bar, a line or a label unnoticed.
"""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from dev_org.entries.tui import stats_charts
from dev_org.entries.tui.charts import checks
from dev_org.entries.tui.tests.complexity_door import complexity

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

    from textual_plotext import PlotextPlot

#: The highest complexity a function may have.
LIMIT = 10

Call = tuple[str, tuple[Any, ...], dict[str, Any]]

STAGES = {
    "block": 2,
    "engine_min": [10, 20],
    "local_min": [1, 2],
    "ci_min": [3, 4],
    "wait_min": [6, 14],
    "merged": [2, 0],
}
CHECKS = {"block": 4, "local_min": [8, 4], "ci_min": [5, 10], "ci_failed": [1, 0], "ci_runs": [3, 2]}
#: Each document by name: full data, no data in three forms, and series of the wrong length.
DOCS: dict[str, dict[str, object]] = {
    "full": {"stages": STAGES, "checks": CHECKS},
    "missing": {},
    "not a table": {"stages": None, "checks": None},
    "empty": {"stages": {"block": 2, "engine_min": []}, "checks": {"block": 2, "local_min": []}},
    "wrong length": {
        "stages": {**STAGES, "block": 0, "local_min": [1], "merged": [2, 0, 5]},
        "checks": {**CHECKS, "block": 0, "ci_min": [5], "ci_failed": [0], "ci_runs": [3, 2]},
    },
    "all zero": {
        "stages": {"engine_min": [0], "merged": [1]},
        "checks": {"local_min": [0], "ci_min": [0], "ci_runs": [0], "ci_failed": [0]},
    },
}

STAGE_LABELS = [
    "engine writes (picked → PR, less checks)",
    "local checks in the delivery",
    "CI on GitHub",
    "PR waits after CI (until merged)",
]
STAGE_TINTS = ["cyan", "magenta", "blue", "orange"]
CHECK_LABELS = ["local checks in a delivery (median)", "CI on GitHub (median)"]
CHECK_TINTS = ["magenta", "blue"]


class Recorder:
    """Stands in for plotext and keeps each call by name, in order."""

    def __init__(self) -> None:
        self.calls: list[Call] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        return lambda *args, **kwargs: self.calls.append((name, args, kwargs))


def _calls(draw: Callable[..., None], doc: dict[str, object], *, curve: bool) -> list[Call]:
    recorder = Recorder()
    draw(cast("PlotextPlot", SimpleNamespace(plt=recorder)), doc, curve=curve)
    return recorder.calls


def _lines(xs: list[float], series: list[list[float]], labels: list[str], tints: list[str]) -> list[Call]:
    return [
        ("plot", (xs, ys), {"marker": "braille", "label": label, "color": tint})
        for ys, label, tint in zip(series, labels, tints, strict=True)
    ]


def _count(text: str, x: float, y: float, color: str = "gray") -> Call:
    return ("text", (text, x, y), {"alignment": "center", "color": color})


def _piece(x: float, low: float, high: float, tint: str, label: str | None) -> Call:
    """One series' piece of a bar: a vertical line in one column, from ``low`` to ``high``."""
    return ("plot", ([x, x], [low, high]), {"marker": "sd", "color": tint, "label": label})


def _stages(
    xs: list[float], series: list[list[float]], top: float, count: Call, pieces: list[Call]
) -> dict[bool, list[Call]]:
    """The calls expected of the stage chart in blocks of 2 h, by whether it draws curves."""
    end: list[Call] = [
        count,
        ("ylim", (0, top * 1.8), {}),
        ("ylabel", ("median minutes per 2 h (number: PRs merged)",), {}),
    ]
    return {False: [*pieces, *end], True: [*_lines(xs, series, STAGE_LABELS, STAGE_TINTS), *end]}


def _checks_end(block: int, top: float, marks: list[tuple[str, float, str]]) -> list[Call]:
    """The marks of failed CI runs over the chart's top, its height and its label."""
    return [
        *[_count(text, x, top * 1.08, tint) for text, x, tint in marks],
        ("ylim", (0, top * 1.2), {}),
        ("ylabel", (f"median minutes per {block} h (red: CI runs failed/all)",), {}),
    ]


def _checks(
    block: int,
    xs: list[float],
    series: list[list[float]],
    marks: list[tuple[str, float, str]],
    pieces: list[Call],
) -> dict[bool, list[Call]]:
    """The calls expected of the checks chart: the marks stand over the tallest bar, or the highest line."""
    bar_top = max([*(a + b for a, b in zip(*series, strict=False)), *series[0], 1])
    line_top = max([*series[0], *series[1], 1])
    return {
        False: [*pieces, *_checks_end(block, bar_top, marks)],
        True: [*_lines(xs, series, CHECK_LABELS, CHECK_TINTS), *_checks_end(block, line_top, marks)],
    }


M, B = CHECK_TINTS
E, L, C, W = STAGE_TINTS
E0, L0, C0, W0 = STAGE_LABELS
LOCAL, CI = CHECK_LABELS

NOTHING: dict[bool, list[Call]] = {False: [], True: []}
NO_CHECKS: list[Call] = [("text", ("no checks were measured", 1, 0), {})]
UNMEASURED = {False: NO_CHECKS, True: NO_CHECKS}

# Each bar stacks its stages: every piece starts where the one below it ends.
EXPECTED_STAGES = {
    "full": _stages(
        [1, 3],
        [[10, 20], [1, 2], [3, 4], [6, 14]],
        40,
        _count("2", 1, 40 * 1.05),
        [
            *[_piece(1, 0, 10, E, E0), _piece(3, 0, 20, E, None)],
            *[_piece(1, 10, 11, L, L0), _piece(3, 20, 22, L, None)],
            *[_piece(1, 11, 14, C, C0), _piece(3, 22, 26, C, None)],
            *[_piece(1, 14, 20, W, W0), _piece(3, 26, 40, W, None)],
        ],
    ),
    "missing": NOTHING,
    "not a table": NOTHING,
    "empty": NOTHING,
    # A part of another length than the first counts as zeros, and zeros draw no piece;
    # a count past the last block is left out.
    "wrong length": _stages(
        [1, 3],
        [[10, 20], [0, 0], [3, 4], [6, 14]],
        38,
        _count("2", 1, 38 * 1.05),
        [
            *[_piece(1, 0, 10, E, E0), _piece(3, 0, 20, E, None)],
            *[_piece(1, 10, 13, C, C0), _piece(3, 20, 24, C, None)],
            *[_piece(1, 13, 19, W, W0), _piece(3, 24, 38, W, None)],
        ],
    ),
    "all zero": _stages([1], [[0], [0], [0], [0]], 1, _count("1", 1, 1.05), []),
}
EXPECTED_CHECKS = {
    "full": _checks(
        4,
        [2, 6],
        [[8, 4], [5, 10]],
        [("1/3", 2, "red"), ("0/2", 6, "gray")],
        [
            _piece(2, 0, 8, M, LOCAL),
            _piece(6, 0, 4, M, None),
            _piece(2, 8, 13, B, CI),
            _piece(6, 4, 14, B, None),
        ],
    ),
    "missing": UNMEASURED,
    "not a table": UNMEASURED,
    "empty": UNMEASURED,
    # A short series is handed over as it is: it draws nothing where it ends,
    # and only blocks with both numbers get a mark.
    "wrong length": _checks(
        2,
        [1, 3],
        [[8, 4], [5]],
        [("0/3", 1, "gray")],
        [_piece(1, 0, 8, M, LOCAL), _piece(3, 0, 4, M, None), _piece(1, 8, 13, B, CI)],
    ),
    "all zero": _checks(2, [1], [[0], [0]], [], []),
}


def _drawn(draw: Callable[..., None]) -> dict[str, dict[bool, list[Call]]]:
    return {
        name: {curve: _calls(draw, doc, curve=curve) for curve in (False, True)} for name, doc in DOCS.items()
    }


def test_stage_and_check_charts_make_the_same_plot_calls() -> None:
    assert _drawn(stats_charts.draw_stages) == EXPECTED_STAGES
    assert _drawn(checks.draw_checks) == EXPECTED_CHECKS


def _complexities(module: ModuleType) -> dict[str, int]:
    """Every function in the module's file, methods and nested ones too, with its complexity."""
    tree = ast.parse(inspect.getsource(module))
    return {
        f"{module.__name__}:{node.lineno} {node.name}": complexity(node)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_the_stage_and_check_charts_have_no_function_over_ten() -> None:
    measured = _complexities(stats_charts) | _complexities(checks)
    assert any(name.endswith(" draw_stages") for name in measured)
    assert any(name.endswith(" draw_checks") for name in measured)
    assert {name: n for name, n in measured.items() if n > LIMIT} == {}
