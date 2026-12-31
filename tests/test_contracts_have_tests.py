"""Each contract a module offers has a test on the module's own side (RUN-R5, issue #6215).

A module writes each contract it offers under its ``contracts/`` folder
(MOD-R9). The providing side's test names the contract the way a consumer's
does, with ``pytest.mark.contract("dev_org.agents:engine@1")``, in a test file
inside the module's own folder. The consumer side is checked in a later slice.

Contracts main already had without such a test are listed in
``KNOWN_UNTESTED`` and only warn; a new contract without one fails. The check
reads files with the standard library alone.
"""

from __future__ import annotations

import time
import warnings
from pathlib import Path

from dev_org.core.contracts import find_contract_tests

SOURCE = Path(__file__).resolve().parents[1] / "src"

#: Contracts main had on 31.12 with no test on the providing side. Shrink only.
KNOWN_UNTESTED = frozenset(
    {
        "dev_org.agents:refill-engine",
        "dev_org.agents:remote-engine",
        "dev_org.agents:sandbox-engine",
        "dev_org.agents:session-steer",
        "dev_org.core.delivery:commit-message",
        "dev_org.core.delivery:delivery-claim",
        "dev_org.core.report:iteration-report",
        "dev_org.core.views:views",
        "dev_org.gateway:folder-seams",
        "dev_org.gateway:merge-step",
        "dev_org.gateway.github:github-adapter",
        "dev_org.graph:graph",
        "dev_org.tui:view",
        "dev_org.voice:voice-plugin",
    }
)


def _named_in(folder: Path) -> set[str]:
    """Every contract, as ``module:contract``, that a test file in ``folder`` names."""
    files = {str(path): path.read_text(encoding="utf-8") for path in folder.rglob("test_*.py")}
    return {f"{test.provider}:{test.contract}" for test in find_contract_tests(files)}


def untested_contracts(source: Path) -> list[str]:
    """Each contract under ``source`` whose module has no test that names it, as ``module:contract``."""
    found = []
    for page in sorted(source.rglob("contracts/*.md")):
        folder = page.parent.parent
        name = ".".join(folder.relative_to(source).parts) + ":" + page.stem
        if name not in _named_in(folder):
            found.append(name)
    return found


def new_untested(untested: list[str], known: frozenset[str]) -> list[str]:
    """The untested contracts that are not on the known list: these fail."""
    return [name for name in untested if name not in known]


def _contract(source: Path, module: str, contract: str) -> Path:
    """Write a module folder with one contract page, and return the folder."""
    folder = source.joinpath(*module.split("."))
    (folder / "contracts").mkdir(parents=True, exist_ok=True)
    (folder / "contracts" / f"{contract}.md").write_text(f"# Contract `{contract}`\n", encoding="utf-8")
    return folder


def _provider_test(folder: Path, mark: str) -> None:
    """Write a test file in ``folder``'s tests that carries the contract mark ``mark``."""
    (folder / "tests").mkdir()
    text = f'import pytest\n\npytestmark = pytest.mark.contract("{mark}")\n'
    (folder / "tests" / "test_side.py").write_text(text, encoding="utf-8")


def test_a_contract_without_a_provider_test_is_named(tmp_path: Path) -> None:
    """A test elsewhere, or one naming another contract, does not count for the module."""
    engine = _contract(tmp_path, "dev_org.agents", "engine")
    _provider_test(engine, "dev_org.agents:engine@1")
    _contract(tmp_path, "dev_org.agents", "remote")
    board = _contract(tmp_path, "dev_org.gateway", "board")
    _provider_test(board, "dev_org.agents:remote@1")
    assert untested_contracts(tmp_path) == ["dev_org.agents:remote", "dev_org.gateway:board"]


def test_a_new_untested_contract_fails(tmp_path: Path) -> None:
    _contract(tmp_path, "dev_org.agents", "engine")
    _contract(tmp_path, "dev_org.gateway", "board")
    untested = untested_contracts(tmp_path)
    assert new_untested(untested, frozenset({"dev_org.agents:engine"})) == ["dev_org.gateway:board"]
    assert new_untested(untested, frozenset(untested)) == []


def test_every_contract_on_main_has_a_provider_test_or_is_known() -> None:
    """Known gaps warn by name; a new gap fails, and so does a known one that is now closed."""
    started = time.monotonic()
    untested = untested_contracts(SOURCE)
    seconds = time.monotonic() - started
    for name in sorted(KNOWN_UNTESTED.intersection(untested)):
        warnings.warn(f"{name} has no test on its providing side", stacklevel=1)
    assert new_untested(untested, KNOWN_UNTESTED) == []
    assert sorted(KNOWN_UNTESTED.difference(untested)) == [], "remove these from KNOWN_UNTESTED"
    assert seconds < 1
