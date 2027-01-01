"""The per-delivery work measure is built outside the service (issue #3884).

Each test hands the wiring a fake gateway and checks that a missing app key,
a missing key file, a missing pull request and a failed gateway call all give
unknown work, never an error, and that a found pull request gives its work.
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.entries.commands import work
from dev_org.service import settings
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_work_wiring
from dev_org.service.loop import service
from dev_org.service.loop.loop_control import start

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

#: What the fake gateway reports for a found pull request.
WORK = {"commits": 2, "diff": {"files": 5, "additions": 120, "deletions": 30}}
#: What a measure that read nothing reports.
UNKNOWN = {"commits": None}


@dataclass
class _Issue:
    external_id: str = "GH-3884"
    title: str = "Measure the work"
    body: str = ""


class _Gateway:
    def __init__(self, pr: str | None = "7", *, fail: bool = False) -> None:
        self.pr = pr
        self.fail = fail
        self.branches: list[str] = []

    def find_pr(self, *, branch: str) -> str | None:
        self.branches.append(branch)
        if self.fail:
            msg = "the gateway is down"
            raise RuntimeError(msg)
        return self.pr

    def pr_work(self, *, pr: str) -> dict[str, object]:
        assert pr == self.pr
        return WORK


def _keys(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, *, app_id: str | None, pem: bool) -> None:
    keys = tmp_path / "keys"
    keys.write_text(f"GITHUB_APP_ID={app_id}\n" if app_id else "")
    key_file = tmp_path / "app.pem"
    if pem:
        key_file.write_text("key")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)
    monkeypatch.setattr(settings, "PEM_FILE", key_file)


def _measure(fake: _Gateway) -> Callable[[object], object | None]:
    return delivery_work_wiring.delivery_work_measure("owner/repo", gateway=lambda *_: fake)


def test_a_found_pull_request_gives_its_work(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    _keys(monkeypatch, tmp_path, app_id="1", pem=True)
    fake = _Gateway()
    assert _measure(fake)(_Issue()) == WORK
    assert fake.branches
    assert "3884" in fake.branches[0]


def test_a_missing_app_key_gives_unknown_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    _keys(monkeypatch, tmp_path, app_id=None, pem=True)
    fake = _Gateway()
    assert _measure(fake)(_Issue()) is None
    assert not fake.branches


def test_a_missing_key_file_gives_unknown_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    _keys(monkeypatch, tmp_path, app_id="1", pem=False)
    fake = _Gateway()
    assert _measure(fake)(_Issue()) is None
    assert not fake.branches


def test_a_missing_pull_request_gives_no_figures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    _keys(monkeypatch, tmp_path, app_id="1", pem=True)
    assert _measure(_Gateway(pr=None))(_Issue()) == UNKNOWN


def test_a_failed_gateway_call_gives_unknown_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    _keys(monkeypatch, tmp_path, app_id="1", pem=True)
    assert _measure(_Gateway(fail=True))(_Issue()) == UNKNOWN


def test_the_callers_take_the_measure_from_the_wiring() -> None:
    assert not hasattr(service, "_delivery_work_measure")
    text = pathlib.Path(str(work.__file__)).read_text()
    assert "delivery_work_wiring.delivery_work_measure(args.repo)" in text
    assert "_delivery_work_measure" not in text


def test_loop_control_takes_the_measure_from_its_caller() -> None:
    """Loop control no longer imports the wiring; the attempt parts hand the measure in (issue #5006)."""
    text = pathlib.Path(str(start.__file__)).read_text()
    assert "delivery_work_wiring" not in text
    assert "workspace_wiring" not in text
    assert look_wiring.ATTEMPT_PARTS.measure_delivery is delivery_work_wiring.delivery_work_measure
