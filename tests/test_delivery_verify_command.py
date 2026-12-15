"""A delivery's local check installs what continuous integration installs (DEL-R62).

Before a delivery opens a pull request it runs the project's own checks in a
fresh directory. Those checks must start with the same optional parts the
checks on GitHub have, or good work fails locally on a machine where it would
pass there. Continuous integration installs every optional extra from the
lock file; the test keeps the delivery's check in step and fails when one of
the two stops naming an extra.
"""

from __future__ import annotations

import re
from pathlib import Path

from dev_org.service import DELIVERY_VERIFY_COMMAND

ROOT = Path(__file__).resolve().parents[1]


def test_the_delivery_check_installs_every_extra_as_ci_does() -> None:
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    # Continuous integration installs every optional extra from the lock file.
    ci_install = re.search(r"- run: uv sync --locked --all-extras", workflow)
    assert ci_install, "continuous integration must install every extra"
    # The delivery's own check installs every extra too, so a fresh local
    # directory starts with the same optional parts. The night of 13 to 14
    # December left one out, the database driver, and every local check
    # failed to start while the same work passed on GitHub.
    assert "--all-extras" in DELIVERY_VERIFY_COMMAND.split()
    assert DELIVERY_VERIFY_COMMAND.endswith("dev-org check")
