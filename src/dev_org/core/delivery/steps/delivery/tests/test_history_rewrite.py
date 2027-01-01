"""The rewrites of a delivery branch stand apart from the message rules (issue #2892)."""

from __future__ import annotations

import ast
import importlib
import re
import tomllib
from pathlib import Path

from dev_org.core.delivery.steps.delivery import history_rewrite

FOLDER = Path(__file__).resolve().parents[7] / "src" / "dev_org" / "core" / "delivery" / "steps" / "delivery"


def _imported_modules(path: Path) -> set[str]:
    """Every module a file imports, at any depth of its code."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
    return found


def _promised_names(contract: str, module: str) -> list[str]:
    """The names a contract's text says ``module`` offers, read from its own paragraph."""
    paragraph = next(part for part in contract.split("\n\n") if f"`{module}`" in part)
    return re.findall(r"`([A-Za-z_]+)`", paragraph)


def test_the_message_rules_run_no_program() -> None:
    assert "subprocess" not in _imported_modules(FOLDER / "messages.py")
    assert "subprocess" in _imported_modules(FOLDER / "history_rewrite.py")
    assert history_rewrite.HistoryTools.__module__ == history_rewrite.__name__
    assert history_rewrite.Mending.__module__ == history_rewrite.__name__


def test_every_promised_message_name_is_still_offered() -> None:
    declared = tomllib.loads((FOLDER / "module.toml").read_text(encoding="utf-8"))["module"]["provides"]
    entry = next(item for item in declared if item["contract"] == "commit-message")
    assert entry["names"] == ["dev_org.core.delivery.steps.delivery.messages"]
    module = importlib.import_module(entry["names"][0])

    promised = _promised_names((FOLDER / entry["file"]).read_text(encoding="utf-8"), module.__name__)

    assert set(promised) == {
        "delivery_trailers",
        "apply_delivery_trailers",
        "message_faults",
        "TRAILER_KEYS",
    }
    assert [name for name in promised if not hasattr(module, name)] == []


def test_the_delivery_guide_names_the_rewrite_file() -> None:
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
    listed = guide.partition("\n## What is here\n")[2].partition("\n## ")[0]

    assert re.search(r"^- `history_rewrite\.py`: \S", listed, re.MULTILINE)
