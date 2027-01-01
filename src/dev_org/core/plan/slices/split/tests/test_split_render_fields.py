"""The split's texts take one frozen object of facts, not a row of arguments.

Issue #4129: the three texts in ``core.split.render`` and the call that posts a
timed-out delivery's note once switched off the too-many-arguments lint rule.
Each now takes one frozen fields object, and these tests keep it that way.
"""

from __future__ import annotations

import dataclasses
import inspect
import pathlib

import pytest

from dev_org.core.plan.slices import split
from dev_org.core.plan.slices.split import render

SPLIT_DIR = pathlib.Path(split.__file__).parent
MAX_ARGUMENTS = 5


@pytest.mark.parametrize(
    "function",
    [
        render.render_slice_body,
        render.render_answered_comment,
        render.render_timeout_split_note,
        split.post_timeout_split_note,
    ],
)
def test_each_split_text_takes_at_most_five_arguments(function: object) -> None:
    assert callable(function)
    assert len(inspect.signature(function).parameters) <= MAX_ARGUMENTS


@pytest.mark.parametrize("name", ["render.py", "__init__.py"])
def test_the_split_texts_switch_off_no_argument_limit(name: str) -> None:
    assert "PLR0913" not in (SPLIT_DIR / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("fields", [render.SliceBodyFields, render.AnsweredFields, render.TimeoutNoteFields])
def test_each_fields_object_is_frozen(fields: type) -> None:
    assert dataclasses.is_dataclass(fields)
    assert fields.__dataclass_params__.frozen  # type: ignore[attr-defined]
