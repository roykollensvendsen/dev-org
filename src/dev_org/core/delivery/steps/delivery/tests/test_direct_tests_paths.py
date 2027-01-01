"""A guard that reads a module's folder by its path is chosen when that module changes (issue #6144).

On 30.12 a change to the board loop turned main red: the guard of its uses
list reads the folder as `SRC / "core" / "board_loop"` and imports nothing
from it, so the pull request's checks passed it over.
"""

from __future__ import annotations

import pathlib

from dev_org.core.delivery.checks import import_reach

ROOT = pathlib.Path(__file__).resolve().parents[7]
GUARD = "src/dev_org/core/board/loop/board_loop/tests/test_board_loop_module_uses.py"


def test_a_board_loop_change_picks_the_guard_that_reads_its_folder() -> None:
    chosen = import_reach.direct_tests(["src/dev_org/core/board/loop/board_loop/selection.py"], ROOT)
    assert GUARD in chosen


def test_an_unrelated_change_does_not_pick_that_guard() -> None:
    chosen = import_reach.direct_tests(["src/dev_org/core/board/issues/backlog_graph/__init__.py"], ROOT)
    assert GUARD not in chosen


def test_the_one_hop_choice_of_a_pull_request_picks_it_too(tmp_path: pathlib.Path) -> None:
    files = {
        "src/dev_org/core/board_loop/selection.py": "",
        "src/dev_org/core/other.py": "",
        "tests/test_guard.py": 'import dev_org.core.other\nFOLDER = SRC / "core" / "board_loop"\n',
        "tests/test_whole.py": 'import dev_org.core.other\nFOLDER = "src/dev_org/core/board_loop"\n',
        "tests/test_near.py": 'import dev_org.core.other\nFOLDER = SRC / "core" / "board"\n',
    }
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    chosen = import_reach.direct_choice(["src/dev_org/core/board_loop/selection.py"], tmp_path)
    assert chosen == ("tests/test_guard.py", "tests/test_whole.py")
