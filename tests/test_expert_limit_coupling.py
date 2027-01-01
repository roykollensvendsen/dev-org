"""The expert line limit costs less coupling with the board's file rules (issue #5696).

The limit and its refusal text once sat in a module of their own, which the
board and the guide trim imported, so every module that reached the board
reached it too. This test rebuilds that old module in a copy of the source
and checks that the propagation cost is higher there than in the real
checkout. It asks for no fixed size of gain: later decoupling shrinks every
single import's share, and a pinned 0.05 failed an unrelated slice on
29 December (issue #5716).
"""

from __future__ import annotations

import pathlib
import shutil

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality

ROOT = pathlib.Path(__file__).parent.parent
SCOPE = ROOT / "src" / "dev_org"
NEW_HOME = "from dev_org.model.board.board_files import EXPERT_LIMIT, full_expert_reasons\n"
OLD_HOME = "from dev_org.model.board.expert_room import EXPERT_LIMIT, full_expert_reasons\n"
#: The old module, which imported nothing of dev-org.
OLD_MODULE = '"""The old home."""\n\nEXPERT_LIMIT = 60\n\n\ndef full_expert_reasons(lines):\n    return []\n'


def _with_the_old_module(tree: pathlib.Path) -> pathlib.Path:
    """A copy of the source where the board and the guide trim import a separate limit module."""
    copy = tree / "dev_org"
    shutil.copytree(SCOPE, copy, ignore=shutil.ignore_patterns("__pycache__"))
    model = copy / "model" / "board"
    (model / "expert_room.py").write_text(OLD_MODULE, encoding="utf-8")
    board = model / "board.py"
    board.write_text(OLD_HOME + board.read_text(encoding="utf-8"), encoding="utf-8")
    trim = copy / "core" / "plan" / "groom" / "guide_trim.py"
    text = trim.read_text(encoding="utf-8")
    assert NEW_HOME in text
    trim.write_text(text.replace(NEW_HOME, OLD_HOME), encoding="utf-8")
    return copy


def _cost(scope: pathlib.Path) -> float:
    return float(quality.measure(scope, adapter=PythonAdapter())["system"]["propagation_cost"])


def test_a_separate_expert_limit_module_costs_more_coupling(tmp_path: pathlib.Path) -> None:
    now, old = _cost(SCOPE), _cost(_with_the_old_module(tmp_path))
    # The measure is given in hundredths, so the difference is compared in hundredths too.
    assert round((old - now) * 100) >= 1, f"propagation cost {now} now, {old} with the old module"
