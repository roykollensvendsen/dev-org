"""A test that calls a model provider fails by name (issue #6017, GEN-R52).

The network guard refuses every connection from a test to a host outside
this machine, names the test and the host, and lets out only the tests
marked ``real_engine`` (issue #5565). These tests prove it in this process
and in a nested suite run by parallel workers with the repository's conftest.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import TYPE_CHECKING

import _network_guard
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent

#: A model provider's address; the guard refuses it before any packet leaves.
PROVIDER = ("api.anthropic.com", 443)

_NESTED_TESTS = """
import socket

import _network_guard
import pytest


def test_calls_the_provider():
    socket.create_connection({provider!r}, timeout=1)


def test_swallows_the_refusal():
    try:
        socket.create_connection(("203.0.113.7", 443), timeout=1)
    except OSError:
        pass


def test_talks_to_this_machine():
    assert _network_guard.guarding()


@pytest.mark.real_engine
def test_needs_a_real_engine():
    assert not _network_guard.guarding()
"""


@pytest.fixture
def refusals(request: pytest.FixtureRequest) -> Iterator[None]:
    """Let a test check its own refusals, so the guard's teardown does not fail it."""
    yield
    _network_guard.take_refusals(request.node.nodeid)


@pytest.mark.usefixtures("refusals")
def test_a_connection_to_a_provider_is_refused_with_test_and_host(
    request: pytest.FixtureRequest,
) -> None:
    # The name is refused before it is looked up, so the test passes with no network.
    with pytest.raises(_network_guard.RemoteConnectionError) as refused:
        socket.create_connection(PROVIDER, timeout=1)
    assert request.node.nodeid in str(refused.value)
    assert "api.anthropic.com" in str(refused.value)
    assert _network_guard.take_refusals(request.node.nodeid) == ["api.anthropic.com"]


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "127.8.9.10"])
def test_the_loopback_address_stays_open(host: str) -> None:
    assert _network_guard.remote_host((host, 80)) is None


def test_a_local_socket_path_stays_open() -> None:
    assert _network_guard.remote_host("/run/dev-org/some.sock") is None
    assert _network_guard.remote_host(b"\0abstract-socket") is None


def test_an_address_outside_the_machine_is_remote() -> None:
    assert _network_guard.remote_host(("api.openai.com", 443)) == "api.openai.com"
    assert _network_guard.remote_host(("10.1.2.3", 5432)) == "10.1.2.3"


def _nested_suite(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    """Load the repository's conftest into a nested suite under a stand-in home."""
    home = pytester.path.parent / f"{pytester.path.name}-operator"
    (home / ".local" / "state" / "dev-org" / "log").mkdir(parents=True)
    (home / ".config" / "dev-org").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join((str(_ROOT), str(_TESTS_DIR))))
    names = ("XDG_STATE_HOME", "XDG_CONFIG_HOME", "DEVORG_STATE_DIR", "DEVORG_CONFIG_DIR")
    for name in (*names, "DEVORG_LOG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEVORG_REAL_ENGINES", "1")
    pytester.makeconftest((_ROOT / "conftest.py").read_text(encoding="utf-8"))
    pytester.makepyfile(test_nested=_NESTED_TESTS.format(provider=PROVIDER))


def test_the_guard_holds_inside_a_parallel_worker(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _nested_suite(pytester, monkeypatch)
    result = pytester.runpytest_subprocess("-n", "2", "-p", "no:cacheprovider")
    output = result.stdout.str()
    # The call fails, and each refusal, caught or not, fails its test at teardown.
    result.assert_outcomes(passed=3, failed=1, errors=2)
    assert "test_nested.py::test_calls_the_provider tried to reach api.anthropic.com" in output
    assert "test_nested.py::test_swallows_the_refusal tried to reach 203.0.113.7" in output
    assert "test_needs_a_real_engine" not in output.split("short test summary")[-1]


_MARKED_TESTS = """
import _network_guard
import pytest


def test_unmarked():
    assert _network_guard.guarding().endswith("test_unmarked")


@pytest.mark.real_home
def test_marked_otherwise():
    assert _network_guard.guarding().endswith("test_marked_otherwise")


@pytest.mark.real_engine
def test_needs_a_real_engine():
    assert _network_guard.guarding() == ""
"""


def test_only_a_real_engine_test_is_let_out(
    pytester: pytest.Pytester, request: pytest.FixtureRequest
) -> None:
    pytester.makeconftest('pytest_plugins = ["_network_guard"]')
    pytester.makeini("[pytest]\nmarkers =\n    real_engine: x\n    real_home: x\n")
    pytester.makepyfile(test_marked=_MARKED_TESTS)
    pytester.runpytest("-p", "no:randomly").assert_outcomes(passed=3)
    # The nested run hands the guard back to this test when it ends.
    assert _network_guard.guarding() == request.node.nodeid
