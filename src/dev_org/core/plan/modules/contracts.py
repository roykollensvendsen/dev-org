"""Contract changes: the consumers' tests they run, and the versions they must raise (MOD-R4, issue #1463).

A module folder's ``module.toml`` lists the contracts it provides, each with a
major ``version`` and an optional ``minor``, and a file under the folder's
``contracts/``. A consumer keeps what it relies on as contract tests in its
own folder, each test file marked ``pytest.mark.contract("dev_org.adapters.agents:engine@1")``.

This module works on a recorded change: the changed paths and the module
declarations before and after. It knows nothing of Git or of pytest; the
caller (``scripts/contract_check.py``) reads both and hands them in.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

#: The label a delivery whose diff touches a contract file carries (MOD-R3).
CONTRACT_CHANGE_LABEL = "contract-change"

_MARK = re.compile(r"""mark\.contract\(\s*["']([\w.]+):([\w-]+)@(\d+)["']\s*\)""")


@dataclass(frozen=True)
class Provided:
    """One contract as a module declares it: name, version, minor and its file."""

    name: str
    version: int
    minor: int
    file: str

    @property
    def level(self) -> tuple[int, int]:
        """The version as one comparable pair."""
        return (self.version, self.minor)


@dataclass(frozen=True)
class Declared:
    """A module's declaration: its name, folder, contracts provided and contract uses."""

    name: str
    folder: str
    provides: tuple[Provided, ...]
    uses: tuple[tuple[str, str, int], ...]

    def contract_path(self, contract: Provided) -> str:
        """The repository path of a contract's file."""
        return f"{self.folder}/{contract.file}"


@dataclass(frozen=True)
class ContractTest:
    """A consumer's contract test file and the contract and major version it names."""

    path: str
    provider: str
    contract: str
    version: int


def declared(folder: str, text: str) -> Declared:
    """The module a ``module.toml`` text declares, its folder given as a repository path."""
    module = tomllib.loads(text)["module"]
    provides = tuple(
        Provided(entry["contract"], int(entry["version"]), int(entry.get("minor", 0)), entry["file"])
        for entry in module.get("provides", [])
    )
    uses = []
    for use in module.get("uses") or []:
        if ":" in use:
            target, _, rest = use.partition(":")
            contract, _, version = rest.partition("@")
            uses.append((target, contract, int(version)))
    return Declared(module["name"], folder.rstrip("/"), provides, tuple(uses))


def find_contract_tests(files: Mapping[str, str]) -> list[ContractTest]:
    """Every contract test among ``files`` (repository path to text), by the mark it carries."""
    found = [
        ContractTest(path, match.group(1), match.group(2), int(match.group(3)))
        for path, text in sorted(files.items())
        for match in _MARK.finditer(text)
    ]
    return sorted(set(found), key=lambda test: (test.path, test.contract))


def read_contract_tests(root: Path) -> list[ContractTest]:
    """Contract tests in every ``test_*.py`` below ``root``, with paths relative to it."""
    return find_contract_tests(
        {str(path.relative_to(root)): path.read_text() for path in sorted(root.rglob("test_*.py"))}
    )


def untested_uses(modules: Iterable[Declared], tests: Iterable[ContractTest]) -> list[tuple[Declared, str]]:
    """Each contract use, as ``module:contract@N``, with no marked test in the consumer's folder (RUN-R5)."""
    marked = {(test.path, f"{test.provider}:{test.contract}@{test.version}") for test in tests}
    return [
        (module, use)
        for module in modules
        for use in (f"{target}:{name}@{version}" for target, name, version in module.uses)
        if not _has_test_in(module.folder, use, marked)
    ]


def _has_test_in(folder: str, use: str, marked: set[tuple[str, str]]) -> bool:
    """Whether a test file below ``folder`` carries the mark for ``use``."""
    return any(path.startswith(folder + "/") for path, name in marked if name == use)


def touched_providers(changed: Iterable[str], modules: Iterable[Declared]) -> list[Declared]:
    """The modules that provide a contract and own one of the changed paths."""
    paths = list(changed)
    return [
        module
        for module in modules
        if module.provides and any(path.startswith(module.folder + "/") for path in paths)
    ]


def consumer_tests(
    changed: Iterable[str], modules: Iterable[Declared], tests: Iterable[ContractTest]
) -> list[str]:
    """The contract tests a change runs: every consumer test that names a touched provider (MOD-R4)."""
    providers = {module.name for module in touched_providers(changed, modules)}
    return sorted({test.path for test in tests if test.provider in providers})


def touched_contracts(changed: Iterable[str], modules: Iterable[Declared]) -> list[tuple[Declared, Provided]]:
    """Each contract whose file the change touched, with the module that provides it."""
    paths = set(changed)
    return [
        (module, contract)
        for module in modules
        for contract in module.provides
        if module.contract_path(contract) in paths
    ]


def version_problems(
    changed: Iterable[str], before: Iterable[Declared], after: Iterable[Declared]
) -> list[str]:
    """Why a recorded change is refused: a contract changed without a raised version, or a broken consumer.

    A changed contract file needs a higher version than before. A raised major
    version is refused while any module still uses the old one.
    """
    old = {(module.name, contract.name): contract for module in before for contract in module.provides}
    now = list(after)
    problems = []
    for module, contract in touched_contracts(changed, now):
        previous = old.get((module.name, contract.name))
        if previous is None:
            continue
        problems.extend(_unraised_version(module, contract, previous))
        if contract.version > previous.version:
            problems.extend(_left_behind(module, contract, now))
    return problems


def _unraised_version(module: Declared, contract: Provided, previous: Provided) -> list[str]:
    """The refusal of a changed contract whose version is not above the previous one, if it is so."""
    if contract.level > previous.level:
        return []
    refusal = (
        f"{module.name} changed {module.contract_path(contract)} without raising "
        f"{contract.name} above {previous.version}.{previous.minor}"
    )
    return [refusal]


def _left_behind(module: Declared, contract: Provided, modules: Iterable[Declared]) -> list[str]:
    """One refusal for each use of a contract at a major version older than its new one."""
    return [
        f"{consumer.name} still uses {module.name}:{contract.name}@{version}, "
        f"so {contract.name}@{contract.version} would break it"
        for consumer in modules
        for target, name, version in consumer.uses
        if (target, name) == (module.name, contract.name) and version < contract.version
    ]


def consumers_of(
    module: Declared, contract: Provided, modules: Iterable[Declared], tests: Iterable[ContractTest]
) -> dict[str, list[str]]:
    """Each consumer of a contract, by a declared use or a contract test, with its contract tests."""
    test_list = [t for t in tests if (t.provider, t.contract) == (module.name, contract.name)]
    found: dict[str, list[str]] = {}
    for other in modules:
        if any((target, name) == (module.name, contract.name) for target, name, _ in other.uses):
            found.setdefault(other.name, [])
        for test in test_list:
            if (
                test.path.startswith(other.folder + "/")
                or f"/contracts/{other.name.rsplit('.', 1)[-1]}/" in f"/{test.path}"
            ):
                found.setdefault(other.name, []).append(test.path)
    return {name: sorted(paths) for name, paths in sorted(found.items())}


def contract_change(
    changed: Iterable[str], modules: Iterable[Declared], tests: Iterable[ContractTest]
) -> list[str]:
    """The pull request section for a contract change, or nothing when no contract file changed (MOD-R3).

    It names the label, every consumer and its contract tests, and the modules
    whose experts answer for both sides.
    """
    module_list, test_list = list(modules), list(tests)
    touched = touched_contracts(changed, module_list)
    if not touched:
        return []
    lines = ["## Contract change", "", f"Label: `{CONTRACT_CHANGE_LABEL}`", ""]
    for module, contract in touched:
        lines.append(
            f"- `{module.name}:{contract.name}@{contract.version}` ({module.contract_path(contract)})"
        )
        consumers = consumers_of(module, contract, module_list, test_list)
        if not consumers:
            lines.append("  - no consumer names it yet")
        for consumer, paths in consumers.items():
            named = ", ".join(f"`{path}`" for path in paths) or "no contract test yet"
            lines.append(f"  - consumer `{consumer}`: {named}")
    lines.extend(
        [
            "",
            "Experts of both sides: "
            + ", ".join(f"`{name}`" for name in both_sides(touched, module_list, test_list)),
        ]
    )
    return lines


def both_sides(
    touched: Iterable[tuple[Declared, Provided]], modules: list[Declared], tests: list[ContractTest]
) -> list[str]:
    """The modules on both sides of the touched contracts: each provider and each consumer."""
    names: set[str] = set()
    for module, contract in touched:
        names.add(module.name)
        names.update(consumers_of(module, contract, modules, tests))
    return sorted(names)


__all__ = [
    "CONTRACT_CHANGE_LABEL",
    "ContractTest",
    "Declared",
    "Provided",
    "both_sides",
    "consumer_tests",
    "consumers_of",
    "contract_change",
    "declared",
    "find_contract_tests",
    "read_contract_tests",
    "touched_contracts",
    "touched_providers",
    "untested_uses",
    "version_problems",
]
