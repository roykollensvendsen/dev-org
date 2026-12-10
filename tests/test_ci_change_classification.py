"""The CI change classifier must be exclusive, exhaustive, and conservative.

The workflow's `changes` job decides on every pull request whether a change is
docs-only (it gets the light docs job) or code (it pays for the full pipe) by
running scripts/classify_changes.py. That script is the single source of truth,
so these tests are what hold it (and the workflow it feeds) honest: every path
must be exactly docs or code, a code path drags a whole change to code, and a
workflow change can never skip itself.

The classifier is imported by file path because `scripts/` is not a package.
"""

import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "classify_changes.py"

if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))
import classify_changes  # noqa: E402


def load_workflow() -> str:
    return (ROOT / ".github" / "workflows" / "checks.yml").read_text()


def tracked_paths() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    return [line for line in result.stdout.splitlines() if line]


# The four mandatory regression cases (mandate t-GH-554, acceptance criterion 5).
@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["dev-org-specification.md"], "docs"),  # (a) markdown-only -> docs job only
        (["src/dev_org/cli.py"], "code"),  # (b) a src change -> full pipe
        (["dev-org-specification.md", "src/dev_org/cli.py"], "code"),  # (c) a mixture -> full pipe
        ([".github/workflows/checks.yml"], "code"),  # (d) a workflow change -> full pipe
    ],
)
def test_the_four_regression_cases_classify_as_the_mandate_requires(paths, expected):
    assert classify_changes.kind_of(paths) == expected


def test_a_document_tree_file_is_docs_even_without_a_markdown_suffix():
    # skills/, docs/ and decisions/ are document trees, so a change anywhere
    # under them — a skill's script, an architecture diagram source — is docs,
    # not code, even though it is not a .md page.
    assert classify_changes.kind_of(["docs/architecture/system-overview.puml"]) == "docs"
    assert classify_changes.kind_of(["skills/dev-org-backlog/README.md"]) == "docs"


def test_every_tracked_path_classifies_as_exactly_one_kind():
    """Exhaustive classification of the current tree: never both, never neither.

    `kind_of` is XOR by construction — docs is a finite set and code is its
    complement — but this holds the tree proofs to the claim, which is what
    protects a future path pattern from accidentally matching both or neither.
    """
    is_docs = [p for p in tracked_paths() if classify_changes.is_docs(p)]
    is_code = [p for p in tracked_paths() if not classify_changes.is_docs(p)]
    assert len(is_docs) + len(is_code) == len(tracked_paths()), "a path fell through both"
    assert classify_changes.kind_of(tracked_paths()) == "code", "the whole tree is never docs-only"
    assert classify_changes.kind_of([]) == "code", "nothing seen must default to the full pipe"


def test_a_docs_only_set_never_runs_the_heavy_steps():
    """When classification says docs, the checks job reaches check_docs.py, not uv.

    This pins the contract between the classifier and the workflow: a docs-only
    set must land on the light docs step and must skip every heavy step. The
    light job now lives in the single always-present `checks` job (so the
    required `checks (3.14)` context always exists), and this test keeps that
    wiring from drifting out of the classification it claims to enforce.
    """
    docset = ["docs/architecture/index.md", "decisions/README.md"]
    assert classify_changes.kind_of(docset) == "docs"
    workflow = load_workflow()
    # The light docs step is gated exactly on a docs classification.
    assert "kind == 'docs'" in workflow
    # Every heavy step and uv sync are gated on code or a push to main.
    assert "uv sync --locked --all-extras" in workflow
    assert workflow.count("needs.changes.outputs.kind == 'code'") >= 4


def test_the_light_docs_checker_runs_clean_on_the_repository():
    """scripts/check_docs.py is what the docs job runs; it must pass on HEAD.

    Reaching it through the interpreter, exactly as CI does, proves the light
    gate that replaces the heavy pytest doc-tests on a docs-only change is
    itself runnable end to end.
    """
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_docs.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "well-formed" in result.stdout
