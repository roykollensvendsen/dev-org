"""The merge-rate module's rules live in its own folder (issue #5767, epic #5765)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import docs_owners
from dev_org.entries.commands import modules as _modules

if TYPE_CHECKING:
    from pathlib import Path

ROOT = maintainers.default_root()
FOLDER = ROOT / "src" / "dev_org" / "core" / "observe" / "flow" / "flow"
MODULE = "dev_org.core.observe.flow.flow"

_LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
_TEST_REFERENCE = re.compile(r"`(src/[\w/]+\.py)::(\w+)`")


def _broken_links(page: Path) -> list[str]:
    """Each relative link on ``page`` that names no file or folder in the checkout."""
    targets = _LINK.findall(page.read_text(encoding="utf-8"))
    local = [target for target in targets if "://" not in target]
    return [target for target in local if not (page.parent / target).exists()]


def _missing_tests(page: Path) -> list[str]:
    """Each ``path::name`` test reference on ``page`` whose file has no such test function."""
    references = _TEST_REFERENCE.findall(page.read_text(encoding="utf-8"))
    return [f"{path}::{name}" for path, name in references if not _defines(ROOT / path, name)]


def _defines(path: Path, name: str) -> bool:
    """Whether the Python file at ``path`` defines the function ``name``."""
    return path.is_file() and f"def {name}(" in path.read_text(encoding="utf-8")


def test_no_shared_heading_or_design_note_belongs_to_the_merge_rate_module() -> None:
    names = [module.name for module in _modules.read_modules(_modules.modules_root(ROOT))]
    grouped = docs_owners.owners_document(docs_owners.read_parts(ROOT), names)["modules"]

    assert MODULE in names
    assert isinstance(grouped, dict)
    assert grouped[MODULE] == {"headings": [], "notes": []}


def test_the_guide_points_to_the_module_spec_and_its_docs_folder() -> None:
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")

    assert "](SPEC.md)" in guide
    assert "`docs/`" in guide
    assert _broken_links(FOLDER / "AGENTS.md") == []


def test_every_link_and_test_the_module_spec_names_exists() -> None:
    spec = FOLDER / "SPEC.md"

    assert _broken_links(spec) == []
    assert _missing_tests(spec) == []
