"""The log command and its follow loop stay small (issue #2530).

The follow loop was one function of complexity 30 with 12 arguments. It
now takes one settings object and runs one small method per step of a
poll; this test holds both modules to no function over complexity 10.
"""

from __future__ import annotations

import pathlib

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality

ROOT = pathlib.Path(__file__).parent.parent
LOG_MODULES = ("entries.commands.log", "entries.commands.log.log_follow")


def test_the_log_command_and_its_follow_have_no_function_over_ten() -> None:
    """``commands.log`` and ``commands.log_follow`` have over_10 0 and no noqa."""
    report = quality.measure(ROOT / "src/dev_org", adapter=PythonAdapter())
    modules = {entry["module"]: entry for entry in report["modules"]}
    for name in LOG_MODULES:
        assert modules[name]["over_10"] == 0, modules[name]["complex"]
        assert modules[name]["noqa"] == 0
