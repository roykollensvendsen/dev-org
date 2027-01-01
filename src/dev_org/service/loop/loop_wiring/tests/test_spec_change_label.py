"""Pull requests that change the specification carry a label (issue #1521)."""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Any

from dev_org.core.plan.spec import spec_label
from dev_org.service.loop.loop_wiring import merge_pass

loop_snapshots = merge_pass.loop_merge_snapshots


class FakeGateway:
    """Open pull requests and their diffs, with the label calls recorded."""

    def __init__(self, prs: dict[str, tuple[list[str], list[str]]]) -> None:
        self.prs = prs
        self.added: list[tuple[str, str]] = []
        self.removed: list[tuple[str, str]] = []

    def branch_protection(self) -> dict[str, object]:
        return {}

    def list_open_prs(self) -> list[dict[str, Any]]:
        return [
            {"number": number, "labels": [{"name": name} for name in labels], "body": ""}
            for number, (_, labels) in self.prs.items()
        ]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr in self.prs
        return []

    def pr_files(self, *, pr: str) -> list[str]:
        return self.prs[pr][0]

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.added.append((external_id, label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.removed.append((external_id, label))


def test_merge_pass_labels_only_the_pull_requests_that_touch_the_specification(monkeypatch: Any) -> None:
    monkeypatch.setattr(merge_pass.ci_hold, "hold", lambda snapshot, _adapter: snapshot)
    gateway = FakeGateway(
        {
            "1": (["dev-org-specification.md", "src/dev_org/x.py"], []),
            "2": (["spec/surfaces/board-and-issues.md"], []),
            "3": (["src/dev_org/service/loop/service.py", "docs/spec/notes.md"], []),
            "4": (["README.md"], ["spec-change"]),
            "5": (["spec/vocabulary.md"], ["spec-change"]),
        }
    )

    loop_snapshots(gateway)

    assert gateway.added == [("1", "spec-change"), ("2", "spec-change")]
    assert gateway.removed == [("4", "spec-change")]


def test_a_failing_label_call_never_stops_the_pass() -> None:
    class Refusing(FakeGateway):
        def add_issue_label(self, external_id: str, label: str) -> None:
            raise RuntimeError(external_id + label)

    snapshots: list[dict[str, object]] = [{"number": "7", "labels": [], "changed_paths": ["spec/a.md"]}]
    assert spec_label.mark(snapshots, Refusing({})) == snapshots


def _check_pr_body() -> Any:
    path = pathlib.Path(__file__).resolve().parents[6] / "scripts" / "check_pr_body.py"
    spec = importlib.util.spec_from_file_location("check_pr_body_spec", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_body_check_refuses_a_spec_change_without_its_new_version() -> None:
    check = _check_pr_body()
    faults = check.spec_version_faults("## Intent\n\nA rule.\n", ["spec/surfaces/board-and-issues.md"])
    assert faults
    assert "Specification version" in faults[0]


def test_body_check_accepts_a_spec_change_naming_its_new_version() -> None:
    check = _check_pr_body()
    body = "## Intent\n\nA rule.\n\n- Specification version: 0.53\n"
    assert check.spec_version_faults(body, ["dev-org-specification.md"]) == []
    assert check.spec_version_faults("## Intent\n", ["src/dev_org/x.py"]) == []
