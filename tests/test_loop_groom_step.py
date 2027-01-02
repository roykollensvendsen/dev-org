"""The work command builds one typed groom step and hands it to the loop (issue #4316)."""

from __future__ import annotations

from dataclasses import fields
from typing import TYPE_CHECKING

from dev_org.cli import GROOM_PARTS
from dev_org.core.plan.groom.groom_step import GroomStep, step_parts
from dev_org.entries.commands.work import work_groom
from dev_org.service.loop import service

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _no_board(_repo: str) -> work_groom.GroomedBoard:
    msg = "the board opens at the first use, not when the step is built"
    raise AssertionError(msg)


def test_the_built_step_carries_every_part_as_a_typed_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)

    def coupling(_issues: object, _emit: object) -> None:
        return None

    step = work_groom.idle_groom_step("owner/repo", _no_board, GROOM_PARTS, coupling)
    assert isinstance(step, GroomStep)
    assert [field.name for field in fields(step) if getattr(step, field.name) is None] == []
    assert step.coupling is coupling


def test_a_plain_proposer_has_no_parts() -> None:
    parts = step_parts(lambda _need: True)
    assert (parts.apply, parts.failures, parts.trim, parts.read_stopped) == (None, None, None, None)
