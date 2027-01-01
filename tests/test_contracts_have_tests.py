"""Each contract a module offers has a test on the module's own side (RUN-R5, issue #6215).

A module writes each contract it offers under its ``contracts/`` folder
(MOD-R9). The providing side's test names the contract the way a consumer's
does, with ``pytest.mark.contract("dev_org.adapters.agents:engine@1")``, in a test file
inside the module's own folder.

The consumer side (issue #6599): each ``uses`` entry in a ``module.toml`` that
names a contract, as ``dev_org.adapters.agents:engine@1``, needs a test in the
consuming module's folder that carries that mark.

Gaps main already had are listed in ``KNOWN_UNTESTED`` and
``KNOWN_UNTESTED_USES`` and only warn; a new gap fails. The check reads files
with the standard library alone.
"""

from __future__ import annotations

import time
import warnings
from pathlib import Path

from dev_org.core.plan.modules.contracts import declared, find_contract_tests, untested_uses

SOURCE = Path(__file__).resolve().parents[1] / "src"

#: Contracts main had on 31.12 with no test on the providing side. Shrink only.
KNOWN_UNTESTED = frozenset(
    {
        "dev_org.adapters.agents:refill-engine",
        "dev_org.adapters.agents:remote-engine",
        "dev_org.adapters.agents:sandbox-engine",
        "dev_org.adapters.agents:session-steer",
        "dev_org.core.delivery.steps.delivery:commit-message",
        "dev_org.core.delivery.steps.delivery:delivery-claim",
        "dev_org.core.observe.report.report:iteration-report",
        "dev_org.core.observe.views.views:views",
        "dev_org.adapters.gateway:folder-seams",
        "dev_org.adapters.gateway:merge-step",
        "dev_org.adapters.gateway.github:github-adapter",
        "dev_org.foundation.support.graph:graph",
        "dev_org.entries.tui:view",
        "dev_org.entries.voice:voice-plugin",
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
        if (page.parent / "__init__.py").is_file():
            # The model layer's contracts domain (ADR-DEV-047) is a package, not a folder of pages.
            continue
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


#: Contract uses main had on 01.01 with no marked test on the consumer's side. Shrink only.
KNOWN_UNTESTED_USES = frozenset(
    {
        "dev_org.service.delivery.attempts uses dev_org.adapters.agents:engine@1",
        "dev_org.service.delivery.attempts uses dev_org.adapters.agents:remote-engine@1",
        "dev_org.service.delivery.attempts uses dev_org.adapters.agents:sandbox-engine@2",
        "dev_org.service.journal.follow uses dev_org.core.observe.views.views:views@1",
        "dev_org.adapters.gateway.board_read uses dev_org.adapters.gateway:gateway@1",
        "dev_org.service.loop.loop_wiring uses dev_org.adapters.agents:refill-engine@1",
        "dev_org.service.loop.loop_wiring uses dev_org.core.delivery.steps.delivery:delivery-claim@1",
        "dev_org.service.loop.loop_wiring uses dev_org.adapters.gateway:merge-step@1",
        "dev_org.service.delivery.steer uses dev_org.adapters.agents:session-steer@1",
    }
)


def consumer_gaps(source: Path) -> dict[str, str]:
    """Each contract use under ``source`` with no marked test, mapped to the folder where it belongs.

    A use is written ``consumer uses module:contract@N``, so the known list
    and the failure name the same thing.
    """
    pages = sorted(source.rglob("module.toml"))
    modules = [
        declared(str(page.parent.relative_to(source)), page.read_text(encoding="utf-8")) for page in pages
    ]
    files = {
        str(path.relative_to(source)): path.read_text(encoding="utf-8") for path in source.rglob("test_*.py")
    }
    gaps = untested_uses(modules, find_contract_tests(files))
    return {f"{module.name} uses {use}": module.folder for module, use in gaps}


def new_gap_messages(gaps: dict[str, str], known: frozenset[str]) -> list[str]:
    """Why each gap not on the known list fails: the consumer, the contract and the folder for the test."""
    return [
        f'{name}, but no test under {folder}/ carries pytest.mark.contract("{name.rpartition(" uses ")[2]}")'
        for name, folder in gaps.items()
        if name not in known
    ]


def _consumer(source: Path, module: str, use: str) -> Path:
    """Write a module folder whose ``module.toml`` uses the contract ``use``, and return the folder."""
    folder = source.joinpath(*module.split("."))
    folder.mkdir(parents=True)
    text = f'[module]\nname = "{module}"\nuses = ["{use}"]\n'
    (folder / "module.toml").write_text(text, encoding="utf-8")
    return folder


def test_a_new_use_without_a_consumer_test_fails_until_the_test_is_added(tmp_path: Path) -> None:
    view = _consumer(tmp_path, "shop.view", "shop.engine:engine@1")
    message = (
        'shop.view uses shop.engine:engine@1, but no test under shop/view/ carries pytest.mark.contract("'
    )
    assert new_gap_messages(consumer_gaps(tmp_path), frozenset()) == [message + 'shop.engine:engine@1")']
    _provider_test(view, "shop.engine:engine@1")
    assert consumer_gaps(tmp_path) == {}


def test_a_known_use_without_a_consumer_test_only_warns(tmp_path: Path) -> None:
    _consumer(tmp_path, "shop.view", "shop.engine:engine@1")
    assert new_gap_messages(consumer_gaps(tmp_path), frozenset({"shop.view uses shop.engine:engine@1"})) == []


def test_every_contract_use_on_main_has_a_consumer_test_or_is_known() -> None:
    """Known gaps warn by name; a new gap fails, and so does a known one that is now closed."""
    started = time.monotonic()
    gaps = consumer_gaps(SOURCE)
    seconds = time.monotonic() - started
    for name in sorted(KNOWN_UNTESTED_USES.intersection(gaps)):
        warnings.warn(f"{name} with no test on the consumer's side", stacklevel=1)
    assert new_gap_messages(gaps, KNOWN_UNTESTED_USES) == []
    assert sorted(KNOWN_UNTESTED_USES.difference(gaps)) == [], "remove these from KNOWN_UNTESTED_USES"
    assert seconds < 1
