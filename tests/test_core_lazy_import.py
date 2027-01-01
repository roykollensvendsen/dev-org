"""Reading one core file loads that file, not the whole core (issue #3385).

The core package imports each part the first time its name is asked for, as
the engine package does since issue #1391. These tests fail if the package
goes back to loading everything, or if a name it offers gets lost.
"""

from __future__ import annotations

import ast
import importlib
import pathlib
import subprocess
import sys

import pytest

from dev_org import core


def _offered_from() -> dict[str, str]:
    """The module each name comes from, read from the imports a type checker sees."""
    tree = ast.parse(pathlib.Path(core.__file__).read_text(encoding="utf-8"))
    return {
        alias.name: node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }


def test_reading_the_labels_loads_neither_delivery_nor_the_engine_contract() -> None:
    """A fresh process, since this one has already loaded much of the core."""
    script = "import sys, dev_org.model.names.labels; print(*sys.modules, sep='\\n')"
    run = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    loaded = set(run.stdout.split())
    assert "dev_org.model.names.labels" in loaded
    assert loaded.isdisjoint({"dev_org.core.delivery.steps.delivery", "dev_org.adapters.agents.protocol"})


def test_every_name_the_core_offers_is_still_the_same_object() -> None:
    """The names a type checker sees and the names a running program gets agree."""
    offered_from = _offered_from()
    assert set(core.__all__) <= set(offered_from)
    different = [
        name
        for name in core.__all__
        if core.__getattr__(name) is not getattr(importlib.import_module(offered_from[name]), name)
    ]
    assert different == []


def test_an_unknown_core_name_is_refused_by_name() -> None:
    with pytest.raises(AttributeError, match="no_such_part"):
        _ = core.no_such_part
