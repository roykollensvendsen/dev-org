"""The conflict repair installs its clone's extras before a generating script runs (issue #4205).

A fresh clone has no environment, and ``uv run`` alone leaves the database
driver out, so the diagram script failed there and the repair handed the PR
back without saying why.
"""

from __future__ import annotations

from dev_org.adapters.gateway.github.conflicts import GitHubConflictsMixin


class _Recording(GitHubConflictsMixin):
    def __init__(self) -> None:
        self.ran: list[tuple[str, str]] = []

    def _run_shell_in(self, folder: str, command: str) -> None:  # type: ignore[override]
        self.ran.append((folder, command))


def test_the_extras_are_installed_when_a_script_will_run() -> None:
    client = _Recording()
    client._prepare_scripts("/clone", needed=True)  # noqa: SLF001 - the step under test
    assert client.ran == [("/clone", "uv sync --all-extras --quiet")]


def test_nothing_is_installed_when_no_script_will_run() -> None:
    client = _Recording()
    client._prepare_scripts("/clone", needed=False)  # noqa: SLF001 - the step under test
    assert client.ran == []
