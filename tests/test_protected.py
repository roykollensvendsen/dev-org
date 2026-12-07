"""Protected classes and the status-only exception (DEL-R22, GIT-R23)."""

from __future__ import annotations

import pytest

from dev_org.core.merge import MergeDecision, MergeService, PullRequest
from dev_org.core.protected import ProtectedPaths, overlaps, paths_from_settings, status_only

PATHS = ProtectedPaths(
    {
        "specification": ("spec/", "dev-org-specification.md"),
        "ci": (".github/workflows/",),
        "secrets": ("src/dev_org/identity.py",),
    }
)


def test_a_path_under_a_named_directory_is_protected() -> None:
    assert PATHS.class_of("spec/delivery.md") == "specification"
    assert PATHS.class_of("spec") == "specification"
    assert PATHS.class_of("src/dev_org/identity.py") == "secrets"
    assert PATHS.class_of("src/dev_org/core/merge.py") is None


def test_two_lists_overlap_only_when_they_name_one_place() -> None:
    assert overlaps("spec/", "spec/delivery.md")
    assert overlaps("spec/delivery.md", "spec/")
    assert overlaps("spec/delivery.md", "spec/delivery.md")
    assert not overlaps("spec/", "src/dev_org")


def test_settings_name_the_paths_and_an_unknown_class_is_refused() -> None:
    paths = paths_from_settings({"protected": {"ci": [".github/"], "specification": "spec/"}})
    assert paths.by_class["ci"] == (".github/",)
    assert paths.by_class["specification"] == ("spec/",)
    with pytest.raises(ValueError, match="unknown protected class"):
        paths_from_settings({"protected": {"c1": ["x"]}})


STATUS_PATCH = """\
@@ -1,4 +1,4 @@
-**DEL-R9** `target` Only one loop may run on a hub.
+**DEL-R9** `built` Only one loop may run on a hub.
 Today: two loops have run at once.
+Proof: tests/test_board_loop.py::test_one_loop.
"""


def test_a_status_move_with_its_passing_test_is_status_only() -> None:
    assert status_only(
        {"spec/delivery.md": STATUS_PATCH},
        protected=PATHS,
        tests_on_branch={"tests/test_board_loop.py::test_one_loop"},
        passing_tests={"tests/test_board_loop.py::test_one_loop"},
    )


def test_a_status_move_waits_when_its_test_is_missing_or_failing() -> None:
    assert not status_only(
        {"spec/delivery.md": STATUS_PATCH},
        protected=PATHS,
        tests_on_branch=set(),
        passing_tests=set(),
    )
    assert not status_only(
        {"spec/delivery.md": STATUS_PATCH},
        protected=PATHS,
        tests_on_branch={"tests/test_board_loop.py::test_one_loop"},
        passing_tests=set(),
    )


def test_any_other_specification_change_is_not_status_only() -> None:
    patch = "@@ -1 +1 @@\n-**DEL-R9** `target` Only one loop.\n+**DEL-R9** `target` Two loops may run.\n"
    assert not status_only(
        {"spec/delivery.md": patch},
        protected=PATHS,
        tests_on_branch=set(),
        passing_tests=set(),
    )


def test_a_change_outside_the_specification_is_never_status_only() -> None:
    patch = "@@ -1 +1 @@\n-a\n+b\n"
    assert not status_only(
        {".github/workflows/checks.yml": patch},
        protected=PATHS,
        tests_on_branch=set(),
        passing_tests=set(),
    )


def test_a_status_move_without_a_named_test_waits() -> None:
    # GIT-R23: a status move must carry its proof. A move that names no test
    # at all is the conservative answer: it waits for the operator, because
    # there is nothing to prove the move with (issue #421).
    patch = (
        "@@ -1 +1 @@\n"
        "-**DEL-R9** `target` Only one loop may run.\n"
        "+**DEL-R9** `built` Only one loop may run.\n"
    )
    assert not status_only(
        {"spec/delivery.md": patch},
        protected=PATHS,
        tests_on_branch=set(),
        passing_tests=set(),
    )


def _service() -> MergeService:
    return MergeService(gateway=object(), shadow_rounds=0)  # type: ignore[arg-type]


def test_a_protected_pr_waits_and_an_approved_head_merges() -> None:
    service = _service()
    pr = PullRequest(number="22", branch="devorg-t-GH-22-fix", protected=frozenset({"ci"}), head_sha="abc")
    decision: MergeDecision = service.evaluate(pr)
    assert decision.action == "wait"
    assert "protected" in decision.reason
    service.state.approvals["22"] = "abc"
    assert service.evaluate(pr).action == "arm"
    # A new push moves the head: the old approval no longer holds.
    moved = PullRequest(number="22", branch="devorg-t-GH-22-fix", protected=frozenset({"ci"}), head_sha="def")
    assert service.evaluate(moved).action == "wait"


def test_a_status_only_protected_pr_merges_like_an_unprotected_one() -> None:
    decision = _service().evaluate(
        PullRequest(
            number="23",
            branch="devorg-t-GH-23-fix",
            protected=frozenset({"specification"}),
            status_only=True,
            head_sha="abc",
        )
    )
    assert decision.action == "arm"


def test_a_pull_request_a_person_opened_is_never_merged() -> None:
    # DEL-R21: dev-org merges only the pull requests it opened for a
    # delivery. A person's pull request waits for the operator's hand,
    # whatever its checks say (issue #421).
    decision = _service().evaluate(
        PullRequest(number="30", branch="roy/refactor-checks", head_sha="abc", approvals=2, risk="low")
    )
    assert decision.action == "skip"
    assert "it opened" in decision.reason


def test_a_pull_request_without_a_delivery_branch_is_not_assumed_devorgs_own() -> None:
    # The gate fails closed on authorship: no delivery branch, no merge.
    decision = _service().evaluate(PullRequest(number="31", head_sha="abc"))
    assert decision.action == "skip"
    assert "it opened" in decision.reason
