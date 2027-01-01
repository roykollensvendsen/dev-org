"""The comment writers and the splitter never take the whole store (issue #3511).

These checks read across modules: the quality reader of the agents and the
store itself, which a core folder's own tests may not import. So they stay in
the shared folder while the rest of the comment tests live with the module
(issue #6065).
"""

from __future__ import annotations

import ast
import pathlib

import dev_org
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.merge.gate import comments
from dev_org.core.merge.gate.comments import post_done
from dev_org.core.merge.gate.comments.tests.test_issue_comments import (
    DONE_BODY,
    FakeBoard,
    _done_verdicts,
    at,
)
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.core.plan.slices import split
from dev_org.foundation.state import Store


def _part_files() -> list[pathlib.Path]:
    """Every Python file of the comment writers and of the splitter."""
    folders = (pathlib.Path(str(comments.__file__)).parent, pathlib.Path(str(split.__file__)).parent)
    return sorted(path for folder in folders for path in folder.glob("*.py"))


def test_no_file_of_the_comments_or_the_split_names_the_whole_store() -> None:
    """Both parts take only their board contract, never ``Store`` (issue #3511)."""
    files = _part_files()
    assert {"done.py", "guidance.py", "carry_out.py", "carry_steps.py"} <= {path.name for path in files}
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "Store" not in [alias.name for alias in node.names], path.name
            assert "Store" not in (getattr(node, "id", None), getattr(node, "attr", None)), path.name


def test_the_quality_report_lists_no_comments_or_split_file_as_taking_the_whole_store(
    tmp_path: pathlib.Path,
) -> None:
    """The ``whole_store`` list of ``dev-org quality --json``, over both parts (issue #3511)."""
    root = pathlib.Path(str(dev_org.__file__)).parent
    adapter = PythonAdapter()
    facts = [adapter.read(root, path) for path in _part_files()]
    assert {str(fact.path).rsplit("/", 2)[-2] for fact in facts} == {"comments", "split"}
    assert quality_history.whole_store(facts) == []
    wide = tmp_path / "dev_org" / "core" / "plan" / "slices" / "split"
    wide.mkdir(parents=True)
    (wide / "wide.py").write_text("from dev_org.foundation.state import Store\n", encoding="utf-8")
    assert quality_history.whole_store([adapter.read(tmp_path / "dev_org", wide / "wide.py")]) == [
        "core/plan/slices/split/wide.py"
    ]


def test_the_done_note_needs_only_a_comment_board_double() -> None:
    """The board double offers no record operation, and ``done`` still posts (issue #3511)."""
    assert not {name for name in dir(Store) if not name.startswith("_")} & set(dir(FakeBoard))
    board = FakeBoard()
    board.seed(11, body=DONE_BODY)
    assert post_done(board, 11, pr=21, merged_at=at(9, 20), verdicts=_done_verdicts()).posted
    assert board.comments[11][-1].rstrip().endswith("<!-- devorg:done -->")
