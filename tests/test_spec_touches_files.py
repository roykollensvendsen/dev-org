"""The epics a changed requirement touches, read from files (issue #4478)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.model.backlog import spec_coverage

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

SPEC = "# Spec\n\n**R1** Lend a tool.\n\n**R7** Return a tool.\n"


def _files(tmp_path: Path) -> list[str]:
    (tmp_path / "spec.md").write_text(SPEC, encoding="utf-8")
    bodies = {"a.md": "Covers R7 and R1.", "b.md": "Covers R1 only.", "c.md": "Covers R7."}
    for name, body in bodies.items():
        (tmp_path / name).write_text(body, encoding="utf-8")
    return [str(tmp_path / name) for name in ("spec.md", "a.md", "b.md", "c.md")]


def test_touches_lists_each_epic_naming_the_requirement() -> None:
    bodies = ["Covers R7.", "Covers R70 and DEL-R7.", "Also R7 here."]
    assert spec_coverage.touches("R7", bodies) == ("Covers R7.", "Also R7 here.")


def test_spec_check_touches_prints_the_epics(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec, *epics = _files(tmp_path)
    epic_args = [arg for epic in epics for arg in ("--epic", epic)]
    assert cli.main(["spec-check", "--file", spec, *epic_args, "--touches", "R7"]) == 0
    assert capsys.readouterr().out == f"R7: {epics[0]}, {epics[2]}\n"
    assert cli.main(["spec-check", "--file", spec, *epic_args, "--touches", "R7", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [epics[0], epics[2]]


def test_touches_refuses_an_unknown_requirement(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec, epic, *_ = _files(tmp_path)
    assert cli.main(["spec-check", "--file", spec, "--epic", epic, "--touches", "R9"]) == 1
    assert "the specification does not hold R9" in capsys.readouterr().err
