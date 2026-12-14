"""A delivery's local check installs what continuous integration installs."""

from __future__ import annotations

import re
from pathlib import Path

from dev_org.service import DELIVERY_VERIFY_COMMAND

ROOT = Path(__file__).resolve().parents[1]


def test_the_delivery_check_installs_every_extra_as_ci_does() -> None:
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert re.search(r"uv sync .*--all-extras", workflow)
    assert "--all-extras" in DELIVERY_VERIFY_COMMAND.split()
    assert DELIVERY_VERIFY_COMMAND.endswith("dev-org check")
