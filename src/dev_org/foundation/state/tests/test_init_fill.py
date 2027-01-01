"""The fill slice (t-GH-5137): ``dev-org init --write`` adds a missing issue form and CI workflow.

Step 5 of the project-start plan asks for an ``init`` that fills an empty
project and can be run again safely. The write form creates a missing piece
from dev-org's own template, and leaves a file the owner already has byte for
byte as it was (BOX-R1).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib

    import pytest

from dev_org import cli
from dev_org.core.plan.repository import repository_fill
from dev_org.foundation.state import forms

FORM = ".github/ISSUE_TEMPLATE/slice.md"
WORKFLOW = ".github/workflows/checks.yml"


def _run(
    repo: pathlib.Path, argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> tuple[int, list[str]]:
    """Run ``dev-org`` with ``argv`` inside ``repo``; return its code and stdout lines."""
    (forms.config_dir() / "config.toml").unlink(missing_ok=True)
    monkeypatch.chdir(repo)
    code = cli.main(argv)
    out, _err = capsys.readouterr()
    return code, out.splitlines()


def test_write_fills_a_missing_issue_form_and_ci_workflow(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: --write writes both pieces from dev-org's templates and prints each path."""
    repo = tmp_path / "empty"
    repo.mkdir()

    _code, lines = _run(repo, ["init", "--write"], monkeypatch, capsys)

    assert (repo / FORM).read_text(encoding="utf-8") == repository_fill.template_text("issue-form.md")
    assert (repo / WORKFLOW).read_text(encoding="utf-8") == repository_fill.ci_workflow(())
    assert f"issue form: wrote {FORM}" in lines
    assert f"CI workflow: wrote {WORKFLOW}" in lines
    assert "issue form: found" in lines
    assert "CI workflow: found" in lines


def test_write_keeps_existing_files_and_a_second_run_writes_nothing(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: an existing file stays byte for byte, says kept, and the rerun matches plain init."""
    repo = tmp_path / "owned"
    (repo / ".github" / "workflows").mkdir(parents=True)
    own = b"name: mine\r\non: push\r\n"
    (repo / ".github" / "workflows" / "ci.yaml").write_bytes(own)

    _code, first = _run(repo, ["init", "--write"], monkeypatch, capsys)

    assert (repo / ".github" / "workflows" / "ci.yaml").read_bytes() == own
    assert not (repo / WORKFLOW).exists()
    assert "CI workflow: kept" in first
    assert f"issue form: wrote {FORM}" in first

    files = {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()}
    _code, second = _run(repo, ["init", "--write"], monkeypatch, capsys)
    _code, plain = _run(repo, ["init"], monkeypatch, capsys)

    assert {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()} == files
    assert second[:2] == ["CI workflow: kept", "issue form: kept"]
    assert second[2:] == plain


def test_plain_init_writes_nothing_into_an_empty_repository(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: without --write, init leaves an empty repository empty."""
    repo = tmp_path / "empty"
    repo.mkdir()

    code, lines = _run(repo, ["init"], monkeypatch, capsys)

    assert code == 1
    assert list(repo.iterdir()) == []
    assert not any("wrote" in line or "kept" in line for line in lines)
