"""The delivery's housekeeping folder says what it may import and has a short guide (issue #5694)."""

from __future__ import annotations

import argparse
import re
from typing import TYPE_CHECKING

from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import modules as module_map
from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = maintainers.default_root()
FOLDER = ROOT / "src" / "dev_org" / "core" / "delivery" / "attempts" / "delivery_upkeep"
NAME = "dev_org.core.delivery.attempts.delivery_upkeep"


def _sections(guide: str) -> dict[str, str]:
    """The guide's text under each second-level heading."""
    parts = (part.partition("\n") for part in guide.split("\n## ")[1:])
    return {heading.strip(): body.strip() for heading, _, body in parts}


def _outside_targets() -> set[str]:
    """Every dev_org name the folder's code imports from outside the folder."""
    targets = {target for path in FOLDER.glob("*.py") for target in module_map.dev_org_targets(path)}
    return {target for target in targets if not module_map.within(target, NAME)}


def test_the_folder_lists_exactly_the_modules_its_code_imports() -> None:
    declared = module_map.read_module(FOLDER / "module.toml")
    uses = sorted(use.module for use in declared.uses or ())

    assert declared.name == NAME
    assert uses == ["dev_org.core.board.loop.keep", "dev_org.foundation.state.forms"]
    assert sorted(_outside_targets()) == uses
    known = module_map.read_modules(FOLDER.parents[1])
    assert module_map.undeclared(declared, _outside_targets(), known) == []


def test_the_guide_names_its_job_its_files_and_its_test_command() -> None:
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
    sections = _sections(guide)
    listed = set(re.findall(r"^- `([^`]+)`:", sections["What is here"], re.MULTILINE))

    assert len(guide.splitlines()) <= EXPERT_LIMIT
    assert sections["What it is for"]
    assert {path.name for path in FOLDER.glob("*.py")} | {"module.toml"} == listed
    assert "uv run pytest" in sections["Running its tests"]


def test_who_names_the_folder_and_its_guide(capsys: pytest.CaptureFixture[str]) -> None:
    target = "src/dev_org/core/delivery/attempts/delivery_upkeep/sweep.py"
    args = argparse.Namespace(target=target, repo="owner/repo", json=False)

    assert who.who(args, read_body=lambda _repo, _number: "", root=ROOT) == 0
    out = capsys.readouterr().out
    assert NAME in out
    assert "module expert: src/dev_org/core/delivery/attempts/delivery_upkeep/AGENTS.md" in out
