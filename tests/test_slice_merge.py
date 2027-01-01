"""The build slice's merge gate: only status-only spec changes merge.

GEN-R15 says the build goes slice by slice, and a pull request is merged
only when the rules and examples the slice builds pass as tests. The same
pull request turns their status to ``built``, adds the tests that prove
them, and changes nothing else in the specification; under ``spec/`` each
changed line only turns ``target`` into ``built``, removes the ``Today:``
sentence that status ends, rewrites a ``not run`` marker's reason, or names
the proof. DEL-R22 and GIT-R23 call this change ``status_only`` -- the one
exception to the protected class of the specification. These tests pin that
decision: what a status-only change is, what makes it wait for the owner,
and that every test it names must exist on the branch and pass.
"""

from __future__ import annotations

from dev_org.core.generation.build.slice_merge import (
    LineChange,
    SliceMerge,
    SliceMergeKind,
    decide,
    is_spec_path,
    map_id_to_status,
)


def test_a_target_to_built_replacement_is_status_only():
    test = "tests/test_board.py::test_counts"
    merge = decide(
        [
            LineChange(
                path="spec/surfaces/board-and-issues.md",
                old="**BOARD-R5** `target` The counts of a slice.",
                new=f"**BOARD-R5** `built` The counts of a slice. Proof: `{test}`.",
            )
        ],
        branch_tests=[test],
        passing_tests=[test],
    )
    assert merge.status_only is True
    assert merge.kind is SliceMergeKind.STATUS_ONLY
    assert merge.rules_built == ("BOARD-R5",)
    assert merge.concerns == ()


def test_a_change_outside_the_specification_paths_is_ignored():
    merge = decide(
        [
            LineChange(path="src/dev_org/cli.py", old="print('x')", new="print('y')"),
        ]
    )
    assert merge.status_only is True
    assert merge.rules_built == ()


def test_prose_change_to_a_spec_file_waits_for_the_owner():
    merge = decide(
        [
            LineChange(
                path="spec/surfaces/board-and-issues.md",
                old="**BOARD-R5** `target` The counts of a slice.",
                new="**BOARD-R5** `target` The counts of a slice, and a new sentence of prose.",
            )
        ]
    )
    assert merge.status_only is False
    assert merge.kind is SliceMergeKind.PROTECTED
    assert merge.concerns


def test_turning_built_back_to_target_is_not_status_only():
    merge = decide(
        [
            LineChange(
                path="spec/delivery.md",
                old="**DEL-R13** `built` text Proof: `tests/test_delivery.py::test_x`.",
                new="**DEL-R13** `target` text",
            )
        ]
    )
    assert merge.status_only is False
    assert "not one of GEN-R15's four" in merge.concerns[0]


def test_removing_a_today_sentence_is_permitted():
    # The build turned a rule built and removed the "Today:" sentence it ended.
    merge = decide(
        [
            LineChange(
                path="spec/generations.md",
                old="**GEN-R17** `target` A build has a budget.",
                new="**GEN-R17** `built` A build has a budget.",
            ),
            LineChange(path="spec/generations.md", old="Today: cost is not recorded.", new=None),
        ]
    )
    assert merge.status_only is True
    assert merge.rules_built == ("GEN-R17",)


def test_a_marker_reason_may_be_rewritten_but_the_marker_stays():
    merge = decide(
        [
            LineChange(
                path="spec/surfaces/board-and-issues.md",
                old="<!-- not run: target example; no build has been prepared -->",
                new="<!-- not run: target example; the product does not print this yet -->",
            )
        ]
    )
    assert merge.status_only is True


def test_adding_a_proof_line_is_permitted():
    test = "tests/test_slice_merge.py::test_a_target_to_built_replacement_is_status_only"
    merge = decide(
        [
            LineChange(
                path="spec/generations.md",
                old="**GEN-R15** `built` The build goes slice by slice.",
                new=f"**GEN-R15** `built` The build goes slice by slice. Proof: `{test}`.",
            )
        ],
        branch_tests=[test],
        passing_tests=[test],
    )
    assert merge.status_only is True


def test_a_named_test_must_be_on_the_branch():
    merge = decide(
        [
            LineChange(
                path="spec/generations.md",
                old="**GEN-R15** `target` The build.",
                new="**GEN-R15** `built` The build. Proof: `tests/test_missing.py::test_proof`.",
            )
        ]
    )
    assert merge.status_only is False
    assert "`tests/test_missing.py::test_proof` is not on the branch" in merge.concerns


def test_a_named_test_must_pass_in_the_checks():
    test = "tests/test_slice_merge.py::test_a_target_to_built_replacement_is_status_only"
    merge = decide(
        [
            LineChange(
                path="spec/generations.md",
                old="**GEN-R15** `target` The build.",
                new=f"**GEN-R15** `built` The build. Proof: `{test}`.",
            )
        ],
        branch_tests=[test],
    )
    assert merge.status_only is False
    assert f"`{test}` does not pass in the checks" in merge.concerns


def test_a_matching_passing_test_on_the_branch_merges():
    test = "tests/test_slice_merge.py::test_a_target_to_built_replacement_is_status_only"
    merge = decide(
        [
            LineChange(
                path="spec/generations.md",
                old="**GEN-R15** `target` The build.",
                new=f"**GEN-R15** `built` The build. Proof: `{test}`.",
            )
        ],
        branch_tests=[test],
        passing_tests=[test],
    )
    assert merge.status_only is True
    assert merge.rules_built == ("GEN-R15",)


def test_a_built_line_without_its_removed_target_waits():
    # An added "built" line with no removed "target" is not a real rewrite.
    merge = decide(
        [
            LineChange(
                path="spec/generations.md",
                old=None,
                new="**GEN-R47** `built` A new rule appears with no target before it.",
            ),
        ]
    )
    assert merge.status_only is False
    assert any("without removing its target line" in concern for concern in merge.concerns)


def test_is_spec_path_covers_the_protected_specification_paths():
    assert is_spec_path("dev-org-specification.md")
    assert is_spec_path("spec/status.md")
    assert is_spec_path("spec/surfaces/board-and-issues.md")
    assert is_spec_path("suite/test_x.py")
    assert is_spec_path("generations/1/record.txt")
    assert not is_spec_path("src/dev_org/model/board/board.py")
    assert not is_spec_path("tests/test_build.py")


def test_map_id_to_status_reports_only_real_rewrites():
    mapping = map_id_to_status(
        [
            LineChange(path="spec/g.md", old="**GEN-R15** `target` x.", new="**GEN-R15** `built` x."),
            LineChange(path="spec/g.md", old="**GEN-R14** `target` x.", new=None),
        ]
    )
    assert mapping == {"GEN-R15": "built"}
    assert "GEN-R14" not in mapping


def test_a_clean_status_only_change_names_no_concerns():
    merge: SliceMerge = decide(
        [
            LineChange(path="spec/g.md", old="**GEN-R15** `target` text", new="**GEN-R15** `built` text"),
        ]
    )
    assert merge.concerns == ()
    assert merge.status_only is True
