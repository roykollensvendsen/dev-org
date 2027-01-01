"""A simulated plug-in plays the reference story, and only the story (VOICE-R30, BOX-R7).

Each test starts the plug-in through ``main`` as the bridge does, with
only the serving replaced, and asks its ``devorg_status`` tool. The
counts are those of the reference story at 09:31 (``spec/story.md``)
and of its ``checks-red`` variant, as the fixture in ``example/shop``
holds them.
"""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.entries.voice import plugin as plugin_module
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.entries.voice.plugin import VoicePlugin

FIXTURE = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"

#: The recordings open now, each the paths opened or listed during it; empty when none is on.
_SEEN: list[list[str]] = []


def _record(event: str, args: tuple[Any, ...]) -> None:
    """Keep the path of every file opened or folder listed while a recording is on."""
    if not _SEEN or event not in ("open", "os.listdir", "os.scandir", "glob.glob"):
        return
    target = args[0] if args else None
    if isinstance(target, (str, pathlib.Path)):
        _SEEN[-1].append(str(target))


sys.addaudithook(_record)


class _SilentServer:
    """A server that ends at once instead of reading standard input."""

    async def run_stdio_async(self) -> None:
        """Serve nothing."""


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch) -> Callable[..., VoicePlugin]:
    """Start the plug-in with the given flags, in an environment that names no records of its own."""
    for name in ("FIXTURE", "RECORDS_DIR", "LAST_ASKED", "TOKEN_FILE", "MARKED", "STATE_DIR"):
        monkeypatch.delenv(f"DEVORG_VOICE_{name}", raising=False)
    monkeypatch.delenv("DEVORG_CLOCK", raising=False)
    built: list[VoicePlugin] = []

    def _build(plugin: VoicePlugin) -> Any:
        built.append(plugin)
        return _SilentServer()

    monkeypatch.setattr(plugin_module, "build_server", _build)

    def _start(*flags: str) -> VoicePlugin:
        plugin_module.main(list(flags))
        return built[-1]

    return _start


def _counts(answer: dict[str, Any]) -> tuple[int, int, int]:
    """How many deliveries run, how many things need the operator, and how many issues are open."""
    data = answer["data"]
    return data["running"]["count"], data["needs_you_count"], data["open_count"]


def test_simulate_answers_status_with_the_reference_story_counts(start: Callable[..., VoicePlugin]) -> None:
    answer = start("--simulate").status()
    assert answer["outcome"] == "ok"
    assert answer["simulated"] is True
    assert answer["say"].startswith("Simulated: ")
    assert _counts(answer) == (1, 2, 7)
    assert answer["read_at"] == "2026-12-02T08:31:00Z"


def test_simulate_a_named_variant_answers_status_from_that_variant(start: Callable[..., VoicePlugin]) -> None:
    answer = start("--simulate", "checks-red").status()
    assert answer["simulated"] is True
    assert answer["say"].startswith("Simulated: ")
    assert _counts(answer) == (2, 2, 7)
    assert "issue 12, empty cart message" in answer["say"]


def test_simulate_an_unknown_variant_is_refused_with_the_names_that_exist(
    start: Callable[..., VoicePlugin],
) -> None:
    with pytest.raises(SystemExit) as refused:
        start("--simulate", "no-such-story")
    message = str(refused.value)
    assert "no such variant: no-such-story" in message
    names = sorted(path.stem for path in (FIXTURE / "variants").glob("*.json"))
    assert names
    assert f"the variants are: {', '.join(names)}" in message


def _point_dev_org_folders_at(monkeypatch: pytest.MonkeyPatch, root: pathlib.Path) -> list[pathlib.Path]:
    """Move dev-org's state, config and log folders under ``root``, and refuse a call for them."""
    folders = [root / "state", root / "config", root / "logs"]
    monkeypatch.setenv("HOME", str(root / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(root / "xdg-state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "xdg-config"))
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(folders[0]))
    monkeypatch.setenv(forms.CONFIG_DIR_ENV, str(folders[1]))
    monkeypatch.setenv(forms.LOG_DIR_ENV, str(folders[2]))

    def _refuse() -> pathlib.Path:
        msg = "a simulated plug-in asked for one of dev-org's own folders"
        raise AssertionError(msg)

    monkeypatch.setattr(forms, "state_dir", _refuse)
    monkeypatch.setattr(forms, "config_dir", _refuse)
    return [*folders, root / "home", root / "xdg-state", root / "xdg-config"]


def _outside_the_fixture(paths: list[str]) -> list[str]:
    """The paths that are neither in the fixture nor code Python loads."""
    code_roots = [pathlib.Path(entry).resolve() for entry in sys.path if entry]
    allowed = [FIXTURE.resolve(), *code_roots]
    return [
        path
        for path in paths
        if not any(pathlib.Path(path).resolve().is_relative_to(root) for root in allowed)
    ]


def test_simulate_reads_neither_dev_org_folder_nor_a_log_store(
    start: Callable[..., VoicePlugin], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    folders = _point_dev_org_folders_at(monkeypatch, tmp_path)
    _SEEN.append([])
    try:
        plugin = start("--simulate")
        for ask in (plugin.status, plugin.whats_new, plugin.needs_me, plugin.next_issue, plugin.recap):
            assert ask()["simulated"] is True
    finally:
        seen = _SEEN.pop()
    assert seen
    assert _outside_the_fixture(seen) == []
    assert [folder for folder in folders if folder.exists()] == []
