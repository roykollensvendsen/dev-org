"""After a move, imports the source held only for type checking stay type-only (issue #3759)."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from dev_org.agents.move import python_typing as move_python_typing
from dev_org.agents.move.python import PythonMover

if TYPE_CHECKING:
    from pathlib import Path

_SOURCE = '''"""Source."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def helper(p: Path) -> int:
    return len(str(p))


def other() -> int:
    return 1
'''


def test_a_moved_function_keeps_its_type_only_import_type_only(tmp_path: Path) -> None:
    pytest.importorskip("rope")
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text(_SOURCE)
    (pkg / "b.py").write_text('"""Target."""\n\nfrom __future__ import annotations\n')
    PythonMover().move(tmp_path, "pkg/a.py", "helper", "pkg/b.py")
    target = (pkg / "b.py").read_text()
    assert "if TYPE_CHECKING:\n    from pathlib import Path\n" in target
    assert "from typing import TYPE_CHECKING" in target
    assert "pkg.a" not in target
    run = subprocess.run(
        [sys.executable, "-c", "import pkg.b"], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert run.returncode == 0, run.stderr


def test_restore_adds_to_an_existing_guard_and_leaves_held_names() -> None:
    text = (
        "from typing import TYPE_CHECKING\n\nfrom os import sep\nfrom pkg.a import Path, other\n\n"
        "if TYPE_CHECKING:\n    from json import JSONDecoder\n\n\nX = 1\n"
    )
    type_only = {"Path": "from pathlib import Path", "sep": "from os import sep"}
    out = move_python_typing.restore(text, type_only, held={"sep"})
    assert "from pkg.a import other\n" in out
    assert "    from json import JSONDecoder\n    from pathlib import Path\n" in out
    assert "from os import sep\n" in out
    assert out.count("if TYPE_CHECKING:") == 1


def test_restore_leaves_a_file_without_type_only_names_alone() -> None:
    text = "import os\n"
    assert move_python_typing.restore(text, {"Path": "from pathlib import Path"}, set()) == text
