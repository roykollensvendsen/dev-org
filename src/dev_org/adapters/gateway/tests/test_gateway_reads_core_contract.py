"""The gateway's own files read its contract from the core (issue #3785)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

import dev_org.adapters.gateway as gateway_package
from dev_org.adapters.gateway import service
from dev_org.model.contracts.adapter_contracts import board, gateway

if TYPE_CHECKING:
    from collections.abc import Iterator

GATEWAY_DIR = Path(gateway_package.__file__).parent
FILES = ("__init__.py", "service.py", "board_dir.py", "migration.py")
CORE_ADDRESS = "dev_org.model.contracts.adapter_contracts"
OLD_ADDRESS = "dev_org.adapters.gateway.protocol"


def _imported_modules(name: str) -> Iterator[str]:
    tree = ast.parse((GATEWAY_DIR / name).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)


def test_the_gateway_files_import_no_old_protocol_address() -> None:
    """Criterion 1: none of the four files names the old address, and the package's names are the core's."""
    offenders = [name for name in FILES if OLD_ADDRESS in set(_imported_modules(name))]
    assert offenders == []
    assert gateway_package.Gateway is gateway.Gateway
    assert gateway_package.GitPrAdapter is gateway.GitPrAdapter
    assert gateway_package.MergeAdapter is gateway.MergeAdapter
    assert gateway_package.BoardAdapter is board.BoardAdapter
    assert vars(service)["PartialReleaseAdapter"] is gateway.PartialReleaseAdapter


def test_the_contract_pages_name_the_core_as_home() -> None:
    """Criterion 2: the gateway page, the GitHub adapter page and its agent file name the core's address."""
    pages = (
        GATEWAY_DIR / "contracts" / "gateway.md",
        GATEWAY_DIR / "github" / "contracts" / "github-adapter.md",
        GATEWAY_DIR / "github" / "AGENTS.md",
    )
    home = f"{CORE_ADDRESS}.gateway"
    missing = [page.name for page in pages if home not in page.read_text(encoding="utf-8")]
    assert missing == []


def test_the_gateway_page_places_no_name_at_the_old_address() -> None:
    """Criterion 2: no name on the gateway page is said to live in the old address."""
    page = (GATEWAY_DIR / "contracts" / "gateway.md").read_text(encoding="utf-8")
    flat = " ".join(page.split())
    assert f"` in `{OLD_ADDRESS}`" not in flat
