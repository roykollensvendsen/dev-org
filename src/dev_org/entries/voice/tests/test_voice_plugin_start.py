"""How the voice plug-in starts: what its command line and its environment decide.

The bridge starts the plug-in as a program (VOICE-R28). These start it
through ``main`` with only the serving itself replaced, and read the
plug-in it built, so the order in which a flag, the environment and the
default win stays as it is (issue #2487).
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.voice import plugin as plugin_module
from dev_org.foundation.support.identity import voice_token_valid

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.entries.voice.plugin import VoicePlugin

FIXTURE = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"


class _SilentServer:
    """A server that ends at once instead of reading standard input."""

    async def run_stdio_async(self) -> None:
        """Serve nothing."""


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> Callable[..., VoicePlugin]:
    """Start the plug-in with the given flags, in a clean environment, and hand back what it built."""
    for name in ("FIXTURE", "RECORDS_DIR", "LAST_ASKED", "TOKEN_FILE", "MARKED"):
        monkeypatch.delenv(f"DEVORG_VOICE_{name}", raising=False)
    monkeypatch.delenv("DEVORG_CLOCK", raising=False)
    monkeypatch.setenv("DEVORG_VOICE_STATE_DIR", str(tmp_path / "state"))
    built: list[VoicePlugin] = []

    def _build(plugin: VoicePlugin) -> Any:
        built.append(plugin)
        return _SilentServer()

    monkeypatch.setattr(plugin_module, "build_server", _build)

    def _start(*flags: str) -> VoicePlugin:
        plugin_module.main(list(flags))
        return built[-1]

    return _start


def test_a_simulated_start_plays_the_fixture_as_a_signed_in_voice(start: Callable[..., VoicePlugin]) -> None:
    plugin = start("--simulate")
    assert plugin.service is not None
    assert plugin.service.simulated
    assert plugin.service.variant is None
    assert plugin.service.fixture_dir == FIXTURE
    assert plugin.token_valid is None
    assert plugin.voice_marked is True


def test_a_real_start_checks_the_login_token_and_is_not_marked(start: Callable[..., VoicePlugin]) -> None:
    plugin = start("--records-dir", str(FIXTURE))
    assert plugin.service is not None
    assert not plugin.service.simulated
    assert plugin.token_valid is voice_token_valid
    assert plugin.voice_marked is False


def test_a_named_variant_wins_over_the_simulated_one(start: Callable[..., VoicePlugin]) -> None:
    simulated = start("--simulate", "no-credit").service
    named = start("--simulate", "no-credit", "--variant", "empty").service
    assert simulated is not None
    assert named is not None
    assert (simulated.variant, named.variant) == ("no-credit", "empty")


def test_a_flag_wins_over_the_environment(
    start: Callable[..., VoicePlugin], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.setenv("DEVORG_VOICE_FIXTURE", str(tmp_path / "from-environment"))
    monkeypatch.setenv("DEVORG_VOICE_MARKED", "yes")
    monkeypatch.setenv("DEVORG_CLOCK", "2026-12-02T08:00:00+00:00")
    by_environment = start()
    assert by_environment.service is not None
    assert by_environment.service.fixture_dir == tmp_path / "from-environment"
    assert by_environment.service.clock == datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
    assert by_environment.voice_marked is True

    by_flag = start("--fixture", str(FIXTURE), "--no-voice-marked", "--clock", "2026-12-02T09:00:00+00:00")
    assert by_flag.service is not None
    assert by_flag.service.fixture_dir == FIXTURE
    assert by_flag.service.clock == datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    assert by_flag.voice_marked is False


def test_a_named_token_file_is_checked_even_when_simulated(
    start: Callable[..., VoicePlugin], tmp_path: pathlib.Path
) -> None:
    plugin = start("--simulate", "--voice-token-file", str(tmp_path / "missing"))
    assert callable(plugin.token_valid)
    assert plugin.token_valid() is False


def test_no_plugin_function_is_over_complexity_ten() -> None:
    """Every function of the plug-in's entry stays at complexity 10 or less (issue #2487)."""
    source = pathlib.Path(plugin_module.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    over = [node.name for node in functions if complexity(node) > 10]
    assert over == []
