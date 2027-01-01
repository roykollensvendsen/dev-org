"""The layer warning's opening line for an interface to adapter import (issue #4691).

The warning once told every repair attempt that no check fails, even for a
command that imports an adapter; the interface test refuses that import on
CI. When the change adds such an import, the warning now says a check fails
and names the front door in the core the import must go through instead.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import paths
from dev_org.core.observe.quality.quality.profile import from_table

if TYPE_CHECKING:
    from pathlib import Path

# A command layer that may reach the service layer but not the gateway adapter.
RULES = {
    "layers": {"commands": 2, "service": 1, "gateway": 0},
    "members": {"commands": "commands", "service": "service", "gateway": "gateway"},
    "paths": {"commands": ["service"], "service": ["gateway"], "gateway": []},
}
#: The sample tree is flat and names its own three layers, so its imports name them too.
BASE = {
    "commands.py": "from dev_org import service\n",
    "service.py": "from dev_org import gateway\n",
    "gateway.py": "X = 1\n",
}
HEAD = BASE | {"commands.py": "from dev_org import service, gateway\n"}


def _measure(tmp_path: Path, name: str, files: dict[str, str]) -> dict:
    root = tmp_path / name / "dev_org"
    root.mkdir(parents=True)
    for file, text in files.items():
        (root / file).write_text(text)
    return quality.measure(root, adapter=PythonAdapter(), profile=from_table(RULES))


def test_an_interface_to_adapter_break_says_a_check_fails(tmp_path: Path) -> None:
    base = _measure(tmp_path, "base", BASE)
    head = _measure(tmp_path, "head", HEAD)
    text = paths.comment(base, head)
    assert text is not None
    assert "no check fails" not in text
    assert "a check fails" in text
    assert "front door in the core" in text


def test_a_plain_layer_break_stays_a_warning_without_a_check(tmp_path: Path) -> None:
    rules = {
        "layers": {"top": 2, "low": 0, "mid": 1},
        "members": {"top": "top", "low": "low", "mid": "mid"},
        "paths": {"top": ["mid"], "mid": ["low"], "low": []},
    }
    base_files = {
        "low.py": "X = 1\n",
        "mid.py": "from dev_org import low\n",
        "top.py": "from dev_org import mid\n",
    }
    head_files = base_files | {"top.py": "from dev_org import mid, low\n"}

    def measure(name: str, files: dict[str, str]) -> dict:
        root = tmp_path / name / "dev_org"
        root.mkdir(parents=True)
        for file, text in files.items():
            (root / file).write_text(text)
        return quality.measure(root, adapter=PythonAdapter(), profile=from_table(rules))

    base = measure("plain_base", base_files)
    head = measure("plain_head", head_files)
    text = paths.comment(base, head)
    assert text is not None
    assert "It is a warning; no check fails." in text
