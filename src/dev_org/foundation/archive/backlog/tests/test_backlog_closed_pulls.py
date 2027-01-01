"""A pull request that merged or closed is kept once, and never changed (issue #5029)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.archive.backlog import archive
from dev_org.foundation.archive.backlog.closed_pulls import ClosedPulls

if TYPE_CHECKING:
    from pathlib import Path


def _pull(number: int, title: str = "Add the copy") -> dict[str, object]:
    return {
        "number": str(number),
        "title": title,
        "body": f"## Intent\n\nKeep it.\n\nCloses #{number + 1000}",
        "head_sha": f"sha{number}",
        "labels": ["delivery"],
        "updated_at": "2026-12-27T10:00:00Z",
    }


class _StandInGateway:
    """Answers whether a pull request merged, as the GitHub adapter would."""

    def __init__(self, merged: set[str]) -> None:
        self.merged = merged

    def pr_merged(self, number: str) -> bool:
        return number in self.merged


def test_a_merged_and_a_closed_pull_request_are_each_kept_with_their_facts(tmp_path: Path) -> None:
    gateway, watch = _StandInGateway({"7"}), ClosedPulls(directory=tmp_path)
    assert watch.see([_pull(7), _pull(8), _pull(9)], gateway.pr_merged) == []
    assert sorted(watch.see([_pull(9)], gateway.pr_merged)) == [7, 8]
    merged, closed = archive.find_kept(7, tmp_path), archive.find_kept(8, tmp_path)
    assert merged is not None
    assert closed is not None
    assert (merged["state"], closed["state"]) == ("merged", "closed")
    assert merged["title"] == "Add the copy"
    assert "Keep it." in merged["body"]
    assert (merged["head_commit"], merged["closes"], merged["kind"]) == ("sha7", 1007, "pull_request")
    assert archive.find_kept(9, tmp_path) is None


def test_seeing_a_pull_request_again_keeps_one_record_unchanged(tmp_path: Path) -> None:
    gateway, watch = _StandInGateway({"7"}), ClosedPulls(directory=tmp_path)
    watch.see([_pull(7)], gateway.pr_merged)
    watch.see([], gateway.pr_merged)
    first = (tmp_path / "7.json").read_text(encoding="utf-8")
    again = ClosedPulls(directory=tmp_path)
    again.see([_pull(7, title="Renamed later")], _StandInGateway(set()).pr_merged)
    assert again.see([], _StandInGateway(set()).pr_merged) == []
    assert (tmp_path / "7.json").read_text(encoding="utf-8") == first
    assert [path.name for path in tmp_path.iterdir()] == ["7.json"]
