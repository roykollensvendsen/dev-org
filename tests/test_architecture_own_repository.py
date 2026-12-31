"""The commands name no repository but the one the hub's settings give (DEL-R60, issue #1357).

A hub serves the project its settings name, so only ``hub_repo.py`` may hold
dev-org's own repository as a default. Tests inside ``commands/`` are left out:
they name the repository as fixture data, not as the project a command serves.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from tests.test_architecture import SRC

if TYPE_CHECKING:
    import pathlib

#: dev-org's own repository, which only ``hub_repo.py`` may name as a default
#: (DEL-R60, ADR-DEV-030): a hub serves the project its settings name (issue #1357).
OWN_REPOSITORY = "roykollensvendsen/dev-org"

#: Modules that still hold the name, each with the reason it is let through.
#: An entry leaves this list when its module reads ``hub_repo.hub_repository()``.
OWN_REPOSITORY_ALLOWED: dict[str, str] = {
    "commands/audit.py": "read-only board audit; not yet moved to the hub's setting",
    "commands/doctor/checks.py": "names the repository it checks; not yet moved to the hub's setting",
    "commands/flow.py": "the project label of the flow report; not yet moved to the hub's setting",
    "commands/flow_hourly.py": "the project label of the hourly flow; not yet moved to the hub's setting",
    "commands/status/health_gather.py": "read-only health view; not yet moved to the hub's setting",
    "commands/issue_check.py": "read-only issue check; not yet moved to the hub's setting",
    "commands/log.py": "the project an empty log view names; not yet moved to the hub's setting",
    "commands/status/show_gather.py": "read-only issue view; not yet moved to the hub's setting",
    "commands/transcript.py": "read-only transcript view; not yet moved to the hub's setting",
}


def own_repository_holders(src: pathlib.Path) -> list[str]:
    """Modules under ``commands/`` outside its test folders, and ``service.py``, naming the repository."""
    commands = [path for path in sorted((src / "commands").rglob("*.py")) if "tests" not in path.parts]
    files = [*commands, src / "service.py"]
    return [
        path.relative_to(src).as_posix()
        for path in files
        if path.exists()
        and any(
            isinstance(node, ast.Constant) and node.value == OWN_REPOSITORY
            for node in ast.walk(ast.parse(path.read_text()))
        )
    ]


def test_commands_name_no_repository_but_the_hub_s_own() -> None:
    holders = own_repository_holders(SRC)
    unexplained = [name for name in holders if name not in OWN_REPOSITORY_ALLOWED]
    assert not unexplained, f"read hub_repo.hub_repository() instead of {OWN_REPOSITORY!r}: {unexplained}"
    stale = sorted(set(OWN_REPOSITORY_ALLOWED) - set(holders))
    assert not stale, f"allow-list entries whose module no longer names the repository: {stale}"
    assert all(reason.strip() for reason in OWN_REPOSITORY_ALLOWED.values())


def test_the_own_repository_rule_catches_a_sample(tmp_path: pathlib.Path) -> None:
    (tmp_path / "commands" / "tests").mkdir(parents=True)
    (tmp_path / "commands" / "pick.py").write_text(f'repo = "{OWN_REPOSITORY}"\n')
    (tmp_path / "commands" / "clean.py").write_text('repo = "other/project"\n')
    (tmp_path / "commands" / "tests" / "test_pick.py").write_text(f'REPO = "{OWN_REPOSITORY}"\n')
    (tmp_path / "service.py").write_text(f'URL = "https://github.com/{OWN_REPOSITORY}/pull"\n')
    assert own_repository_holders(tmp_path) == ["commands/pick.py"]
