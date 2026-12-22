"""The leaked-key check judges each change by its own history (issue #2642).

A made-up token on one unmerged branch once turned main and every pull request
red, because gitleaks reads every fetched branch by default. These tests run
the workflow's own commands, so the workflow and its proof cannot drift apart.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "secrets.yml"
CONFIG = ROOT / ".gitleaks.toml"
NO_GITLEAKS = shutil.which("gitleaks") is None


def _scan_command(step: str) -> str:
    """The gitleaks command of the workflow step with this name."""
    text = WORKFLOW.read_text(encoding="utf-8")
    found = re.search(rf"- name: {re.escape(step)}\n(?: +if: .*\n)? +run: (gitleaks git .*)\n", text)
    assert found, f"no step {step!r} that runs gitleaks"
    return found.group(1)


def test_a_change_is_judged_by_its_own_history_and_the_log_names_the_line() -> None:
    """One branch's finding turned main and every pull request red (issue #2642)."""
    command = shlex.split(_scan_command("No secret in the history"))
    # Without a revision gitleaks reads every branch and tag that was fetched.
    assert "--log-opts=--full-history HEAD" in command
    # Without --verbose the log only counts findings; --redact hides the value.
    assert {"--verbose", "--redact"} <= set(command)


def test_every_branch_and_tag_is_still_scanned_on_a_schedule() -> None:
    """A branch or tag that never gets a pull request is scanned too."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^  schedule:\n(?: +#.*\n)* +- cron: ", text, re.MULTILINE)
    assert "if: github.event_name == 'schedule'\n" in text
    command = shlex.split(_scan_command("No secret in any branch or tag"))
    assert "--log-opts=--full-history --all" in command
    assert {"--verbose", "--redact"} <= set(command)
    # A scheduled run on main never cancels the run that judges a push to main.
    assert "group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.ref }}" in text


def _git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null"]
    subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True)


@pytest.mark.skipif(NO_GITLEAKS, reason="gitleaks is not installed here")
def test_a_key_on_another_branch_fails_that_branch_and_not_main(tmp_path: Path) -> None:
    """The workflow's own commands, run on a repository with a key on a side branch."""
    # Built from two halves so this file itself never holds a whole key.
    key = "ghp_" + "Zx9Qw3Er5Ty7Ui9Op1As3Df5Gh7Jk9Lz2Xc4V"
    _git(tmp_path, "init", "-q", "-b", "main")
    shutil.copy(CONFIG, tmp_path)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "start")
    _git(tmp_path, "switch", "-qc", "side")
    (tmp_path / "settings.py").write_text(f'GITHUB_TOKEN = "{key}"\n', encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "leak")

    def scan(step: str) -> tuple[int, str]:
        command = shlex.split(_scan_command(step))
        done = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)
        return done.returncode, done.stdout + done.stderr

    code, log = scan("No secret in the history")
    assert code == 1, log
    assert "settings.py" in log
    assert key not in log

    _git(tmp_path, "switch", "-q", "main")
    code, log = scan("No secret in the history")
    assert code == 0, log
    code, log = scan("No secret in any branch or tag")
    assert code == 1, log
