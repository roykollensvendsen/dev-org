"""Keep the test suite off the network beyond this machine (issue #6017).

GEN-R52 says the suite makes no call to a model provider. Issue #384 keeps
real engines from starting, but a helper that opens an HTTP connection to a
provider itself would still cost money and tie the suite to the network.

The audit hook ``refuse_remote_connection`` refuses, while a test runs, every
socket connection whose address is not the loopback address or a local
(Unix) socket. The refusal names the test and the host, and it is kept, so
the test fails at teardown even when the code under test swallowed the error.
A test marked ``real_engine`` (issue #5565) may reach the network; no other
test may.
"""

from __future__ import annotations

import ipaddress
import socket
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

#: The marker of a test that needs a real engine, the one test kind let out.
REAL_ENGINE_MARKER = "real_engine"

#: The host names that always mean this machine.
_LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", ""})

#: The audit events that carry the address a socket is about to reach.
_EVENTS = frozenset({"socket.connect", "socket.sendto"})

#: The guarded test running now, or "" when none is guarded.
_GUARDED: list[str] = [""]

#: Each refusal as (test, host), until the test's check takes it.
_REFUSED: list[tuple[str, str]] = []

#: This machine's own name, which a lookup may resolve without leaving it.
_OWN_NAME = socket.gethostname()


class RemoteConnectionError(ConnectionRefusedError):
    """A test tried to reach a host outside this machine."""


def is_loopback(host: str) -> bool:
    """Whether ``host`` names this machine: a loopback number or ``localhost``."""
    if host.lower() in _LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def remote_host(address: object) -> str | None:
    """The host ``address`` reaches outside this machine, or None when it stays local."""
    if not isinstance(address, tuple) or not address:
        return None  # a Unix socket path, or an address family that names no host
    host = address[0]
    if isinstance(host, bytes):
        host = host.decode(errors="replace")
    if not isinstance(host, str) or is_loopback(host):
        return None
    return host


def complaint(test: str, host: str) -> str:
    """The message that names the test and the host it tried to reach."""
    return (
        f"{test} tried to reach {host} over the network; the suite talks only to this "
        f"machine (GEN-R52, issue #6017). Patch the call, or mark the test {REAL_ENGINE_MARKER}"
    )


def _target(event: str, args: tuple[object, ...]) -> str | None:
    """The remote host an audit event is about to reach, or None.

    A lookup is refused before it leaves the machine: Python resolves a name
    given to ``connect`` before that event is raised, so only ``getaddrinfo``
    catches a provider's name in time.
    """
    if event == "socket.getaddrinfo":
        host = remote_host((args[0],))
        return None if host == _OWN_NAME else host
    if event in _EVENTS:
        return remote_host(args[-1])
    return None


def refuse_remote_connection(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: refuse a guarded test's connection to a host outside this machine."""
    test = _GUARDED[0]
    if not test:
        return
    host = _target(event, args)
    if host is None:
        return
    _REFUSED.append((test, host))
    raise RemoteConnectionError(complaint(test, host))


def take_refusals(test: str) -> list[str]:
    """The hosts refused while ``test`` ran, removed from the record."""
    mine = [host for name, host in _REFUSED if name == test]
    _REFUSED[:] = [entry for entry in _REFUSED if entry[0] != test]
    return mine


def guarding() -> str:
    """The test the guard holds now, or "" when the network is open."""
    return _GUARDED[0]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, object, object]:
    """Guard every test's setup, call and teardown, except a real-engine test's."""
    before = _GUARDED[0]
    _GUARDED[0] = "" if REAL_ENGINE_MARKER in item.keywords else item.nodeid
    try:
        return (yield)
    finally:
        _GUARDED[0] = before


@pytest.fixture(autouse=True)
def no_connection_leaves_the_machine(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a test that tried to reach a host outside this machine, even when it caught the error."""
    yield
    refused = take_refusals(request.node.nodeid)
    if refused:
        pytest.fail(complaint(request.node.nodeid, ", ".join(sorted(set(refused)))))


sys.addaudithook(refuse_remote_connection)
