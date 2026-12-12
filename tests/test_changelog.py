"""The changelog is guarded and made, not hand-edited (GIT-R25, OD-GIT-6).

The specification gives the changelog two rules that hold together: no deliverable
edits it, because the list for a version is made from the ``feat`` and ``fix``
subjects when the version is tagged. Two parts of that contract are proven here in
a fixture history that stands still, so the tests read the script's own behaviour
rather than whatever this checkout happens to hold:

* a change (read as a pull request's range) that edits the changelog is refused,
  and one that does not is accepted;
* a list made from a known history keeps exactly the ``feat`` and ``fix`` subjects
  after the given point, and nothing else.

The wiring — that CI actually runs the gate, and that a documented command makes
the list — is proven in the tests that read the workflow and the guide.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import changelog


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _init(cwd: pathlib.Path) -> None:
    _git(cwd, "init", "-q", "-b", "main")
    _git(cwd, "config", "user.email", "t@example.invalid")
    _git(cwd, "config", "user.name", "t")


def _commit(cwd: pathlib.Path, message: str, path: str = "f.txt", content: str | None = None) -> str:
    """Write one file and commit it, returning the commit's full hash.

    The parent directory is made as needed, and the content always changes so
    a second or later commit to the same path is never "nothing to commit".
    """
    target = cwd / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if content is None:
        content = message
    body = content if not target.exists() else f"{target.read_text()}\n{content}\n"
    target.write_text(body)
    _git(cwd, "add", path)
    _git(cwd, "commit", "-q", "-m", message)
    return _git(cwd, "rev-parse", "HEAD")


def _history(cwd: pathlib.Path) -> str:
    """Set up a small known history: a base, then a changelog edit on top.

    ``base`` is the merge base a pull request would rebase onto; the commits
    after it are "the pull request's branch". Returns the base commit.
    """
    _init(cwd)
    (cwd / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n\n")
    _git(cwd, "add", "CHANGELOG.md")
    _git(cwd, "commit", "-q", "-m", "chore: start the repository")
    return _git(cwd, "rev-parse", "HEAD")


def test_a_pull_request_that_edits_the_changelog_is_refused(tmp_path, monkeypatch):
    base = _history(tmp_path)
    _commit(tmp_path, "feat: Add a thing", "CHANGELOG.md", "a new row")
    monkeypatch.chdir(tmp_path)
    code, message = changelog.check_range(f"{base}..HEAD")
    assert code == 1
    assert "CHANGELOG.md" in message
    # The refusal says how the list is made instead, so the failure is an
    # explanation and not a bare red (GIT-R25).
    assert "feat" in message
    assert "fix" in message
    assert "tagged" in message


def test_a_pull_request_that_skips_the_changelog_passes(tmp_path, monkeypatch):
    base = _history(tmp_path)
    _commit(tmp_path, "feat: Add a thing", "src/thing.py", "def x(): ...")
    monkeypatch.chdir(tmp_path)
    code, _ = changelog.check_range(f"{base}..HEAD")
    assert code == 0


def test_a_root_commit_editing_the_changelog_has_nothing_to_compare(tmp_path, monkeypatch):
    _init(tmp_path)
    _commit(tmp_path, "feat: Add a thing", "CHANGELOG.md", "a new row")
    head = _git(tmp_path, "rev-parse", "HEAD")
    monkeypatch.chdir(tmp_path)
    # A repository's first commit has no parent, so a single-commit range
    # against the root has nothing to be "a change to the changelog from".
    # A pull request's branch is judged as base..head, never as one root.
    code, _ = changelog.check_range(head)
    assert code == 0


def test_a_parented_single_commit_that_edits_the_changelog_is_refused(tmp_path, monkeypatch):
    _history(tmp_path)
    head = _commit(tmp_path, "fix: Mend the list", "CHANGELOG.md", "a corrective row")
    monkeypatch.chdir(tmp_path)
    code, message = changelog.check_range(head)
    assert code == 1
    assert "CHANGELOG.md" in message


def test_a_known_history_makes_a_list_of_only_feat_and_fix(tmp_path, monkeypatch):
    _init(tmp_path)
    # A base commit is the version the list does not repeat; the rows that
    # follow are what ships next, and the ``since`` point is that base.
    _commit(tmp_path, "chore: start the repository")
    base = _git(tmp_path, "rev-parse", "HEAD")
    _commit(tmp_path, "feat: Add a feature")  # kept
    _commit(tmp_path, "chore: bump deps")  # not feat/fix: dropped
    _commit(tmp_path, "fix: Mend a bug")  # kept
    _commit(tmp_path, "feat(delivery): Scope a feature")  # kept, scope stripped
    _commit(tmp_path, "feat: Add another feature")  # kept
    monkeypatch.chdir(tmp_path)
    list_text = changelog.render_list(base)
    assert "Add a feature" in list_text
    assert "Mend a bug" in list_text
    assert "Scope a feature" in list_text  # the scope and type prefix both go
    assert "bump deps" not in list_text  # a chore is not a row


def test_the_list_strips_the_scope_and_the_prefix(tmp_path, monkeypatch):
    _init(tmp_path)
    _commit(tmp_path, "feat: Add a feature")
    _commit(tmp_path, "feat(delivery): Scope a feature")
    since = _git(tmp_path, "rev-parse", "HEAD~1")
    monkeypatch.chdir(tmp_path)
    rows = changelog.since_subjects(since)
    assert rows == ["Scope a feature"]
    assert not any(row.startswith(("feat", "fix")) for row in rows)


def test_a_range_typed_on_stdin_is_read_for_the_gate(tmp_path, monkeypatch):
    """The gate reads a range through stdin when the workflow passes a ``-``.

    The workflow hands the range through standard input rather than
    interpolating a repository value into the shell, so ``--check -`` must
    read it. The exit code is the verdict the step reports.
    """
    base = _history(tmp_path)
    _commit(tmp_path, "feat: Add a thing", "CHANGELOG.md", "a new row")
    monkeypatch.chdir(tmp_path)

    class _StdIn:
        def read(self) -> str:
            return f"{base}..HEAD"

    monkeypatch.setattr(sys, "stdin", _StdIn())
    assert changelog.main(["--check", "-"]) == 1


def test_the_last_tag_ignores_worker_tags(tmp_path, monkeypatch):
    """``--list`` without an argument lists since the last *version* tag.

    The delivery machinery tags its work as ``partial/...`` to preserve a
    branch, and no such tag is a release; only a tag that carries a version
    number sets the point the list is made from (as the project version source
    insists too).
    """
    _init(tmp_path)
    _commit(tmp_path, "feat: Before a release")
    _git(tmp_path, "tag", "v1.0.0")
    _commit(tmp_path, "feat: After a release")
    _git(tmp_path, "tag", "partial/GH-9/20261212T000000Z")
    _commit(tmp_path, "fix: Latest work")
    monkeypatch.chdir(tmp_path)
    assert changelog.last_tag() == "v1.0.0"
    list_text = changelog.render_list(changelog.last_tag())
    assert "After a release" in list_text
    assert "Latest work" in list_text
    assert "Before a release" not in list_text


def test_every_pull_request_runs_the_changelog_gate_in_ci():
    """A check that CI can be edited around is no check at all.

    The gate has to run on every pull request, so a later change cannot quietly
    drop it. The workflow's ``commits`` job owns the range and runs the gate
    over it; the step is matched by name so a rename surfaces here too.
    """
    workflow = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "checks.yml"
    text = workflow.read_text()
    assert "changelog.py --check" in text
    assert "No pull request edits the changelog" in text
    # It must run where the range is judged, on the pull_request event that
    # every open or reopened pull request raises.
    assert "pull_request:" in text


def test_the_contributing_guide_documents_how_the_list_is_made():
    """A command nobody is pointed to might as well not exist (GIT-R25)."""
    guide = pathlib.Path(__file__).parent.parent / "CONTRIBUTING.md"
    text = guide.read_text()
    assert "scripts/changelog.py --list" in text
    assert "feat" in text
    assert "fix" in text
