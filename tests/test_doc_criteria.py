"""Documentation criteria are checked by the text they name (t-GH-989).

A documentation criterion names a file and the text the file must hold -- a
section, a heading or a rule's name -- so it has no test for dev-org to run.
For such a criterion a delivery reads whether the branch added that text to
that file, and the evidence line says which file and text. A code criterion,
which names a test, is still checked by its test.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from tests.test_delivery import FakeBoard, FakeGateway, FakeGit, _git, _git_out, _junit

from dev_org.core.delivery import DeliveryRunner
from dev_org.core.lifecycle import doc_criterion_evidence
from dev_org.core.slice_parser import DocCriterion, parse_doc_criterion


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


# -- the reader: one issue's documentation criterion as file and text --------


def test_a_documentation_criterion_reads_as_its_file_and_required_text() -> None:
    """A criterion naming a file and a rule's name is read as the two.

    Both the file and the text it must hold are written in backticks, so
    the reader sees exactly one of each: the file is the span that reads as
    a path, and everything else is the text the file must hold.
    """
    doc = parse_doc_criterion(
        "the `dev-org-specification.md` states a `GIT-R31` rule",
        expected_files=["dev-org-specification.md"],
    )
    assert doc == DocCriterion(path="dev-org-specification.md", text="GIT-R31")


def test_a_heading_counts_as_the_text_a_file_must_hold() -> None:
    """A section or heading is the required text, not a second file.

    ``## Cohesion`` carries the ``##`` of a heading and never a dot or a
    slash, so the reader keeps it as the text, never a path.
    """
    doc = parse_doc_criterion("the `guide.md` gains a `## Cohesion` section")
    assert doc == DocCriterion(path="guide.md", text="## Cohesion")


def test_the_expected_files_list_keeps_a_plain_name_a_file() -> None:
    """An issue's Expected files list names the file even without a dot.

    A short filename that is not path-like is still recognised as the file
    when the issue's own list names it, so the two are told apart.
    """
    doc = parse_doc_criterion("the `CONTEXT` file gains a `Cohesion` section", expected_files=["CONTEXT"])
    assert doc == DocCriterion(path="CONTEXT", text="Cohesion")


def test_a_code_criterion_with_no_named_text_is_not_a_documentation_criterion() -> None:
    """A criterion naming no file and text stays a code criterion.

    A criterion about behaviour, with no backticked file and required text,
    is None: it must not be read as a documentation criterion.
    """
    assert parse_doc_criterion("the cart total includes shipping") is None


def test_a_source_file_and_a_name_stay_a_code_criterion() -> None:
    """A source file and a function name is a code criterion, not a document.

    ``src/cart.py`` is a path but not a document, so a criterion asking it
    to expose ``total`` is still proved by the test the engine names.
    """
    assert parse_doc_criterion("`src/cart.py` exposes `total`", expected_files=["src/cart.py"]) is None


def test_an_ambiguous_criterion_is_not_a_documentation_criterion() -> None:
    """Two files or two texts are ambiguous and read as no documentation criterion.

    A criterion that names more than one file, or more than one text,
    does not say exactly what one file must hold, so it is left alone rather
    than guessed at.
    """
    assert parse_doc_criterion("`a.md` and `b.md` each gain a `X` item") is None
    assert parse_doc_criterion("the `a.md` gains a `first` and a `second` item") is None


# -- the one evidence line under a documentation criterion --------------------


@pytest.mark.parametrize(
    ("given", "line", "ticked"),
    [
        pytest.param(
            {
                "report_present": True,
                "path": "docs/README.md",
                "required_text": "## Architecture",
                "present": True,
                "added_on_branch": True,
                "local_checks_passed": True,
            },
            "Checked: `docs/README.md` holds `## Architecture`.",
            True,
            id="checked",
        ),
        pytest.param(
            {
                "report_present": True,
                "path": "docs/README.md",
                "required_text": "## Architecture",
                "present": False,
                "added_on_branch": True,
                "local_checks_passed": True,
            },
            "Not met: `docs/README.md` does not hold `## Architecture`.",
            False,
            id="not-met-text-absent",
        ),
        pytest.param(
            {
                "report_present": True,
                "path": "docs/README.md",
                "required_text": "## Architecture",
                "present": True,
                "added_on_branch": False,
                "local_checks_passed": True,
            },
            "Not met: `docs/README.md` does not hold `## Architecture`.",
            False,
            id="not-met-not-added-on-the-branch",
        ),
        pytest.param(
            {
                "report_present": True,
                "path": "docs/README.md",
                "required_text": "## Architecture",
                "present": True,
                "added_on_branch": True,
                "local_checks_passed": False,
            },
            "Claimed: `docs/README.md` holds `## Architecture`; the checks did not.",
            False,
            id="claimed-checks-failed-whole",
        ),
        pytest.param(
            {
                "report_present": False,
                "path": "docs/README.md",
                "required_text": "## Architecture",
                "present": True,
                "added_on_branch": True,
                "local_checks_passed": True,
            },
            "Unknown: the engine left no report.",
            False,
            id="unknown-no-report",
        ),
    ],
)
def test_each_documentation_evidence_line_of_git_r14(
    given: dict[str, object], line: str, *, ticked: bool
) -> None:
    """Each documentation-criterion row writes its line, ticked only for Checked.

    The line names the file and the text, so a reviewer sees exactly what the
    criterion asked the change to put in the file.
    """
    evidence = doc_criterion_evidence(1, "the `docs/README.md` gains a `## Architecture` heading", **given)  # type: ignore[arg-type]

    assert evidence.evidence == line
    assert evidence.ticked is ticked
    assert evidence.text == "the `docs/README.md` gains a `## Architecture` heading"


# -- the delivery: a documentation criterion is met when the text is added -----


class DocEngine:
    """An engine that commits a code test and a documentation change.

    ``add_doc`` decides whether the branch adds the ``## Architecture``
    heading the documentation criterion asks for; ``report`` is the report's
    criteria map, or None to leave no report file; ``junit`` is the local
    checks' JUnit XML, or None to leave none.
    """

    def __init__(
        self,
        *,
        report: dict[str, str] | None,
        junit: str | None,
        add_doc: bool = True,
    ) -> None:
        """Record the change and report contents the engine will leave."""
        self.report = report
        self.junit = junit
        self.add_doc = add_doc

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit the test and the documentation change, then leave the files."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "tests").mkdir(exist_ok=True)
        (where / "tests" / "test_evidence.py").write_text(
            "def test_evidence_passes() -> None:\n    assert True\n", encoding="utf-8"
        )
        heading = "## Architecture\n" if self.add_doc else "## Something else\n"
        (where / "docs" / "README.md").write_text(f"Docs root.\n\n{heading}", encoding="utf-8")
        _git(where, "add", "tests/test_evidence.py", "docs/README.md")
        _git(where, "commit", "-m", "docs: Add the architecture note")
        devorg = where / ".devorg"
        devorg.mkdir(exist_ok=True)
        if self.report is not None:
            payload = {"schema": "dev-org.engine-report.v1", "criteria": self.report}
            (devorg / "report.json").write_text(json.dumps(payload), encoding="utf-8")
        if self.junit is not None:
            (devorg / "junit.xml").write_text(self.junit, encoding="utf-8")
        return _git_out(where, "rev-parse", "HEAD").strip()


class DocBoard(FakeBoard):
    """A board whose one issue carries a body with acceptance criteria."""

    def __init__(self, *, body: str) -> None:
        """Record the issue's fixed body."""
        super().__init__(title="Document the architecture")
        self.body = body

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue with its fixed body."""
        fields = super().read_issue(external_id)
        fields["body"] = self.body
        return fields


def test_a_documentation_criterion_counts_as_met_when_the_text_is_added(
    workspace: pathlib.Path,
) -> None:
    """A doc criterion ticks when the branch adds the named text to the file.

    The criterion names ``docs/README.md`` and the ``## Architecture``
    heading; the branch adds that heading, so the evidence line says the file
    holds it, the box is ticked, and the delivery is complete -- no draft
    even though no test was run for it.
    """
    git = FakeGit()
    gateway = FakeGateway(
        board=DocBoard(
            body="## Acceptance criteria\n- [ ] the `docs/README.md` gains a `## Architecture` heading\n"
        ),
        git=git,
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=DocEngine(report={}, junit=None),
        engine_budget_s=30,
        verify_commands=("python -c 'pass'",),
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    body = git.bodies[branch]
    assert result["outcome"] == "complete"
    assert result["complete"] is True
    assert git.drafts[branch] is False
    assert "- [x] 1. the `docs/README.md` gains a `## Architecture` heading" in body
    assert "Checked: `docs/README.md` holds `## Architecture`." in body
    assert body.rstrip().endswith("Closes #77")


def test_a_documentation_criterion_whose_text_is_missing_is_not_met(
    workspace: pathlib.Path,
) -> None:
    """A doc criterion whose text the branch never added is a draft.

    The branch changed the file but did not add the named heading, so the
    box is not ticked, the evidence line says the file does not hold the
    text, and the delivery is a draft that keeps the issue open.
    """
    git = FakeGit()
    gateway = FakeGateway(
        board=DocBoard(
            body="## Acceptance criteria\n- [ ] the `docs/README.md` gains a `## Architecture` heading\n"
        ),
        git=git,
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=DocEngine(report={}, junit=None, add_doc=False),
        engine_budget_s=30,
        verify_commands=("python -c 'pass'",),
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    body = git.bodies[branch]
    assert result["outcome"] == "failed"
    assert result["complete"] is False
    assert git.drafts[branch] is True
    assert "- [ ] 1. the `docs/README.md` gains a `## Architecture` heading" in body
    assert "Not met: `docs/README.md` does not hold `## Architecture`." in body
    assert body.rstrip().endswith("Part of #77")
    assert "which stays open." in body


def test_a_code_criterion_remains_checked_by_its_test_alongside_a_doc_criterion(
    workspace: pathlib.Path,
) -> None:
    """A code criterion is still checked by its test next to a doc criterion.

    On the same issue one criterion names a test and is checked by the local
    running of it, and the other names a file and a heading and is checked by
    the branch holding that heading. Both are ticked and the delivery is
    complete, so the documentation change never displaces the test check.
    """
    git = FakeGit()
    gateway = FakeGateway(
        board=DocBoard(
            body="## Acceptance criteria\n"
            "- [ ] the evidence test passes\n"
            "- [ ] the `docs/README.md` gains a `## Architecture` heading\n"
        ),
        git=git,
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=DocEngine(
            report={"1": "tests/test_evidence.py::test_evidence_passes"},
            junit=_junit("test_evidence_passes", passed=True),
        ),
        engine_budget_s=30,
        verify_commands=("python -c 'pass'",),
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    body = git.bodies[branch]
    assert result["outcome"] == "complete"
    assert result["complete"] is True
    assert git.drafts[branch] is False
    assert "Checked: `test_evidence_passes` passed." in body
    assert "- [x] 1. the evidence test passes" in body
    assert "Checked: `docs/README.md` holds `## Architecture`." in body
    assert "- [x] 2. the `docs/README.md` gains a `## Architecture` heading" in body
    assert body.rstrip().endswith("Closes #77")
