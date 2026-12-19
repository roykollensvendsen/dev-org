"""The hub-repo slice (t-GH-912): the live loop works on the hub's own repository.

A hub serves exactly one project (DEL-R60, ADR-DEV-030). The live loop names
its repository in three places: the default of ``--repo``, the merge pass's
check for a pull request that can merge now, and the lookup of a delivery
branch's open pull request. Each must take the ``[project] repository``
setting, and fall back to dev-org's own repository without it.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import loop_wiring, service, settings, workspace_wiring
from dev_org.cli import build_parser
from dev_org.hub_repo import DEFAULT_REPOSITORY, hub_repository
from dev_org.loop_wiring import escalation as escalation_wiring
from dev_org.state.forms import CONFIG_DIR_ENV

if TYPE_CHECKING:
    import pathlib

#: The commands of the live loop that take ``--repo``.
LOOP_COMMANDS = ("work", "deliver", "start")


def _settings(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, body: str | None) -> None:
    """Point dev-org at a settings folder holding ``body`` (or no file at all)."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    if body is not None:
        (config_dir / "config.toml").write_text(body, encoding="utf-8")
    monkeypatch.setenv(CONFIG_DIR_ENV, str(config_dir))


def _record_repositories(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> list[str]:
    """Fake the GitHub adapter and ``gh``, recording every repository they are given."""
    seen: list[str] = []

    class RecordingAdapter:
        def __init__(self, **kwargs: Any) -> None:
            seen.append(kwargs["repo"])

    def fake_run(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append(argv[argv.index("-R") + 1])
        return subprocess.CompletedProcess(argv, 0, stdout="[]", stderr="")

    pem = tmp_path / "app.pem"
    pem.write_text("not a key", encoding="utf-8")
    monkeypatch.setattr(service, "GitHubAdapter", RecordingAdapter)
    monkeypatch.setattr(escalation_wiring, "GitHubAdapter", RecordingAdapter)
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    monkeypatch.setattr(settings, "read_key", lambda name: "1" if name == "GITHUB_APP_ID" else None)
    monkeypatch.setattr(service, "_loop_merge_snapshots", lambda _adapter: [])
    monkeypatch.setattr("dev_org.service.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("dev_org.service.subprocess.run", fake_run)
    return seen


def _loop_repositories(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> list[str]:
    """Every repository the live loop names: ``--repo`` defaults, adapters, and ``gh``."""
    seen = _record_repositories(monkeypatch, tmp_path)
    # The two loop steps are private to the service; read them by name.
    vars(loop_wiring)["_escalation_has_mergeable"](lambda _adapter: [])
    workspace_wiring.branch_has_pr("devorg/912-hub-repo")
    parser = build_parser()
    defaults = [parser.parse_args([name]).repo for name in LOOP_COMMANDS if _takes_repo(name)]
    assert defaults, "no live-loop command takes --repo"
    assert len(seen) == 2, seen
    return [*defaults, *seen]


def _takes_repo(name: str) -> bool:
    """Whether a command takes ``--repo``."""
    try:
        return hasattr(build_parser().parse_args([name]), "repo")
    except SystemExit:
        return False


def test_the_project_setting_names_the_repository_everywhere(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: with the setting, every adapter, ``gh`` call and default names ``example/shop``."""
    _settings(tmp_path, monkeypatch, '[project]\nrepository = "example/shop"\n')

    repositories = _loop_repositories(monkeypatch, tmp_path)

    assert set(repositories) == {"example/shop"}
    assert DEFAULT_REPOSITORY not in repositories


#: Settings that name no usable repository: no file, empty, no key, broken, blank.
NO_REPOSITORY = [None, "", '[project]\nengine = "opencode"\n', "not [ toml", '[project]\nrepository = ""\n']


@pytest.mark.parametrize("body", NO_REPOSITORY)
def test_without_the_setting_the_loop_keeps_dev_orgs_repository(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, body: str | None
) -> None:
    """AC2: without a usable setting, each place names dev-org's own repository."""
    _settings(tmp_path, monkeypatch, body)

    assert hub_repository() == "roykollensvendsen/dev-org"
    assert set(_loop_repositories(monkeypatch, tmp_path)) == {"roykollensvendsen/dev-org"}


def test_repo_on_the_command_line_wins_over_the_setting(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: a ``--repo`` given on the command line still wins over the setting."""
    _settings(tmp_path, monkeypatch, '[project]\nrepository = "example/shop"\n')

    parsed = build_parser().parse_args(["work", "--repo", "other/place"])

    assert parsed.repo == "other/place"
