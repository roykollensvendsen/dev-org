"""Judging a specification change happens in small steps, and decides as before (issue #2641)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.generation.build import slice_merge
from dev_org.core.generation.build.slice_merge import (
    LineChange,
    SliceMerge,
    SliceMergeKind,
    _replacement_kind,
    decide,
)

_LIMIT = 10
_PATH = "spec/delivery.md"
_TARGET, _BUILT = "**DEL-R1** `target` Text.", "**DEL-R1** `built` Text."
_OTHER_TARGET, _OTHER_BUILT = "**DEL-R2** `target` Text.", "**DEL-R2** `built` Text."
_MARKER, _NEW_MARKER = "<!-- not run: no hub -->", "<!-- not run: needs a phone -->"
_GONE, _RED, _GREEN = (f"tests/test_x.py::test_{name}" for name in ("gone", "red", "green"))


def test_no_function_that_judges_a_change_is_over_ten() -> None:
    path = Path(slice_merge.__file__)
    facts = PythonAdapter().read(path.parents[2], path)
    steps = {function.name: function.complexity or 0 for function in facts.functions or ()}
    assert {"decide", "_replacement_kind"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}


def _odd(old: str, new: str) -> str:
    return f"{_PATH}: a change to the specification that is not one of GEN-R15's four: '{old}' -> '{new}'"


def _unbuilt(ident: str) -> str:
    return f"`{ident}` target was removed without its built line (`target` to nothing)"


def _unpaired(ident: str) -> str:
    return f"`{ident}` built was added without removing its target line"


def _proof(*tests: str) -> LineChange:
    return LineChange(_PATH, new="Proof: " + ", ".join(f"`{test}`" for test in tests))


def _decide(*changes: LineChange) -> SliceMerge:
    return decide(list(changes), branch_tests=[_RED, _GREEN], passing_tests=[_GREEN])


@pytest.mark.parametrize(
    ("old", "new", "kind"),
    [
        (_TARGET, _BUILT, "target_to_built"),
        (_BUILT, _BUILT + " Proof: `x`.", "proof_added"),
        (_MARKER, _NEW_MARKER, "marker_rewritten"),
        (_BUILT, _TARGET, None),
        (_TARGET, _TARGET + " More.", None),
        (_TARGET, _OTHER_BUILT, None),
        (_BUILT, _OTHER_BUILT, None),
        (_TARGET, "Prose.", None),
        ("Prose.", _BUILT, None),
        ("Prose.", "Other prose.", None),
        (_MARKER, "Prose.", None),
        ("Prose.", _MARKER, None),
        (None, _BUILT, None),
        (_TARGET, None, None),
        (None, None, None),
    ],
)
def test_each_replaced_line_gets_its_kind(old: str | None, new: str | None, kind: str | None) -> None:
    assert _replacement_kind(old, new) == kind


_CONCERNS: dict[str, tuple[list[LineChange], list[str]]] = {
    "a changed line": ([LineChange(_PATH, "Old.", "New.")], [_odd("Old.", "New.")]),
    "a removed line": ([LineChange(_PATH, old="Old.")], [_odd("Old.", "")]),
    "an added line": ([LineChange(_PATH, new="New.")], [_odd("", "New.")]),
    "a target line removed alone": (
        [LineChange(_PATH, old=_TARGET)],
        [_odd(_TARGET, ""), _unbuilt("DEL-R1")],
    ),
    "a built line added alone": (
        [LineChange(_PATH, new=_BUILT)],
        [_odd("", _BUILT), _unpaired("DEL-R1")],
    ),
    "a rule turned into another": (
        [LineChange(_PATH, _TARGET, _OTHER_BUILT)],
        [_odd(_TARGET, _OTHER_BUILT), _unbuilt("DEL-R1"), _unpaired("DEL-R2")],
    ),
    "a test not on the branch": ([_proof(_GONE)], [f"`{_GONE}` is not on the branch"]),
    "a test that fails": ([_proof(_RED)], [f"`{_RED}` does not pass in the checks"]),
    "tests in the order named": (
        [_proof(_RED, _GREEN, _GONE)],
        [f"`{_RED}` does not pass in the checks", f"`{_GONE}` is not on the branch"],
    ),
    "the same fault twice": ([LineChange(_PATH, "Old.", "New.")] * 2, [_odd("Old.", "New.")]),
    "identifiers in sorted order": (
        [LineChange(_PATH, old=_OTHER_TARGET), LineChange(_PATH, old=_TARGET)],
        [_odd(_OTHER_TARGET, ""), _odd(_TARGET, ""), _unbuilt("DEL-R1"), _unbuilt("DEL-R2")],
    ),
    "every concern at once": (
        [_proof(_GONE, _RED), LineChange(_PATH, new=_OTHER_BUILT), LineChange(_PATH, old=_TARGET)],
        [
            _odd("", _OTHER_BUILT),
            _odd(_TARGET, ""),
            _unbuilt("DEL-R1"),
            _unpaired("DEL-R2"),
            f"`{_GONE}` is not on the branch",
            f"`{_RED}` does not pass in the checks",
        ],
    ),
}


@pytest.mark.parametrize("name", _CONCERNS)
def test_each_concern_keeps_its_text_and_order(name: str) -> None:
    changes, concerns = _CONCERNS[name]
    assert _decide(*changes) == SliceMerge(
        kind=SliceMergeKind.PROTECTED,
        status_only=False,
        reason="the change to the specification is not status_only; it waits for the owner",
        concerns=tuple(concerns),
        rules_built=(),
    )


def test_a_concern_still_names_the_rules_that_were_built() -> None:
    merge = _decide(LineChange(_PATH, _TARGET, _BUILT), _proof(_GONE))
    assert merge.kind is SliceMergeKind.PROTECTED
    assert merge.rules_built == ("DEL-R1",)


def test_a_change_without_concerns_may_merge() -> None:
    changes = [
        LineChange(_PATH, _OTHER_TARGET, _OTHER_BUILT),
        LineChange(_PATH, _TARGET, _BUILT),
        LineChange(_PATH, old="Today: nothing."),
        LineChange(_PATH, _MARKER, _NEW_MARKER),
        LineChange("src/other.py", "Old.", "New."),
        _proof(_GREEN),
    ]
    assert _decide(*changes) == SliceMerge(
        kind=SliceMergeKind.STATUS_ONLY,
        status_only=True,
        reason="checks green, complete; only statuses in the specification changed",
        concerns=(),
        rules_built=("DEL-R1", "DEL-R2"),
    )
