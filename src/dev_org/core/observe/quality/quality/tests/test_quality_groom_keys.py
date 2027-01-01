"""A quality finding is filed once, with few cleanups open (issue #1711)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import groom as quality_groom
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.core.observe.quality.quality.groom import Board, OpenCleanup

if TYPE_CHECKING:
    from pathlib import Path


def _complex(name: str, n: int, letter: str, **over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "module": name,
        "over_10": n,
        "files_over_800": 0,
        "upward_imports": 0,
        "in_cycle": False,
        "grades": {"complexity": letter, "coupling": "A", "size": "A"},
    }
    row.update(over)
    return row


def _doc(*modules: dict[str, Any], grade: str = "D") -> dict[str, Any]:
    grades = {"complexity": grade, "coupling": "B", "size": "A"}
    return {"commit": "abc123", "system": {"grades": grades}, "modules": list(modules)}


class _Board:
    def __init__(self, *open_issues: OpenCleanup, limit: int = 2) -> None:
        self.filed: list[tuple[str, str, int]] = []
        self.closed: list[tuple[int, str]] = []
        self.board = Board(
            open_issues=list(open_issues),
            file=lambda t, b, p: self.filed.append((t, b, p)),
            close=lambda n, why: self.closed.append((n, why)),
            limit=limit,
        )


def _body(finding_key: str) -> str:
    return f"{quality_groom.CLEANUP_MARKER}\n{quality_groom.key_line(finding_key)}\n## Why"


def test_the_key_is_measure_module_and_pair_and_rides_in_the_body() -> None:
    (finding,) = quality_groom.findings(
        _doc(_complex("model.board.board", 3, "D", pair="model.board.board->adapters.gateway.gh")),
        "complexity",
    )
    assert finding.key == "complexity|model.board.board|model.board.board->adapters.gateway.gh"
    _title, body = quality_groom.issue_text(finding)
    assert quality_groom.key_of(body) == finding.key
    assert quality_groom.key_of("no key here") is None


def test_a_finding_with_an_open_issue_is_never_filed_again() -> None:
    doc = _doc(_complex("model.board.board", 3, "D"), _complex("core.quiet", 2, "C"))
    fake = _Board(OpenCleanup(7, _body("complexity|model.board.board|")), limit=5)
    quality_groom.groom(doc, {}, {}, fake.board)
    assert [t for t, _b, _p in fake.filed] == ["Clean up complexity in core.quiet"]
    assert fake.closed == []
    again = _Board(
        *(OpenCleanup(i, b) for i, (_t, b, _p) in enumerate(fake.filed, 8)),
        OpenCleanup(7, _body("complexity|model.board.board|")),
        limit=5,
    )
    quality_groom.groom(doc, {}, {}, again.board)
    assert again.filed == []


def test_a_finding_that_is_gone_closes_its_issue_with_the_measurement() -> None:
    doc = _doc(_complex("model.board.board", 3, "D"))
    fake = _Board(
        OpenCleanup(9, _body("complexity|core.fixed|")),
        OpenCleanup(7, _body("complexity|model.board.board|")),
    )
    done = quality_groom.groom(doc, {}, {}, fake.board)
    assert done.closed == [9]
    ((number, why),) = fake.closed
    assert number == 9
    assert "quality measurement of main at abc123" in why
    assert "complexity|core.fixed|" in why


def test_at_most_the_limit_of_cleanup_issues_is_open() -> None:
    doc = _doc(_complex("core.a", 3, "D"), _complex("core.b", 3, "D"), _complex("core.c", 3, "D"))
    fake = _Board()
    quality_groom.groom(doc, {}, {}, fake.board)
    assert len(fake.filed) == 2
    full = _Board(OpenCleanup(1, _body("complexity|core.a|")), OpenCleanup(2, "older cleanup without a key"))
    quality_groom.groom(doc, {}, {}, full.board)
    assert full.filed == []


def test_the_limit_is_a_profile_setting() -> None:
    assert quality_profile.CLEAN.cleanup_limit == 4
    assert quality_profile.from_table({"cleanup_limit": 3}).cleanup_limit == 3


def test_the_limit_is_four_unless_the_project_settings_say_otherwise(tmp_path: Path) -> None:
    assert quality_profile.load(tmp_path).cleanup_limit == 4
    assert Board(open_issues=[], file=lambda *_: None, close=lambda *_: None).limit == 4
    settings = tmp_path / quality_profile.SETTINGS_FILE
    settings.parent.mkdir()
    settings.write_text("[quality]\ncleanup_limit = 6\n", encoding="utf-8")
    assert quality_profile.load(tmp_path).cleanup_limit == 6


def test_cleanup_is_prio_2_or_prio_1_when_the_bottleneck_is_e() -> None:
    fake = _Board()
    quality_groom.groom(_doc(_complex("core.a", 3, "D")), {}, {}, fake.board)
    assert [p for _t, _b, p in fake.filed] == [2]
    worst = _Board()
    quality_groom.groom(_doc(_complex("core.a", 3, "E"), grade="E"), {}, {}, worst.board)
    assert [p for _t, _b, p in worst.filed] == [1]


def _painful(name: str) -> dict[str, Any]:
    return _complex(name, 0, "A", fan_in=9, distance=0.9, in_pain=True, sdp_breaks=1)


def test_a_coupling_finding_is_filed_once_and_closed_only_when_it_is_gone() -> None:
    doc = _doc(_painful("model.board.board"))
    doc["system"]["grades"] = {"complexity": "A", "coupling": "E", "size": "A"}
    first = _Board()
    quality_groom.groom(doc, {"model.board.board": 4}, {}, first.board)
    ((_title, body, _prio),) = first.filed
    assert quality_groom.key_of(body) == "coupling|model.board.board|"
    for changes in ({"model.board.board": 7}, {}):  # other counts, and a month without a change
        again = _Board(OpenCleanup(7, body))
        quality_groom.groom(doc, changes, {}, again.board)
        assert (again.filed, again.closed) == ([], [])
    doc["modules"][0].update(in_pain=False, sdp_breaks=0)
    gone = _Board(OpenCleanup(7, body))
    assert quality_groom.groom(doc, {"model.board.board": 7}, {}, gone.board).closed == [7]
