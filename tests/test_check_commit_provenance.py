"""What the commit provenance check asks of every message.

Every commit ends with Engine, Model and Session trailers in dev-org's form,
and carries no tool's own signature. History before the cut-over is not judged.
"""

import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import check_commit_provenance

GOOD = """feat: Add shipping to the cart total

The cart total left out shipping, so the amount rose on the last step.

Engine: claude-code
Model: claude-opus-5-5
Session: session_01S916bB2Q6CfMAaqEuWhh17
"""


def test_a_message_with_the_three_trailers_passes():
    assert check_commit_provenance.faults(GOOD) == []


def test_a_message_without_trailers_is_refused():
    said = check_commit_provenance.faults("feat: Add a thing\n\nThe thing was missing.\n")
    assert any("Engine:, Model:, Session:" in x for x in said)


def test_a_missing_session_is_named():
    said = check_commit_provenance.faults(GOOD.replace("Session: session_01S916bB2Q6CfMAaqEuWhh17\n", ""))
    assert any("no Session:" in x for x in said)


def test_two_sessions_are_allowed():
    assert check_commit_provenance.faults(GOOD + "Session: ses-3ca366d03b1c\n") == []


def test_a_tool_co_author_is_refused():
    message = GOOD + "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
    assert any("signature" in x for x in check_commit_provenance.faults(message))


def test_a_tool_session_link_is_refused():
    message = GOOD + "Claude-Session: https://claude.ai/code/session_01S916bB2Q6CfMAaqEuWhh17\n"
    assert any("signature" in x for x in check_commit_provenance.faults(message))


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def test_history_before_the_cut_over_is_not_judged(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "feat: Add an old thing\n\nNo trailers then.")
    old = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", GOOD)
    monkeypatch.chdir(tmp_path)
    assert check_commit_provenance.main(["--since-commit", old, "HEAD"]) == 0
    assert check_commit_provenance.main(["HEAD~1..HEAD"]) == 0
    assert check_commit_provenance.main(["HEAD"]) == 1
    assert check_commit_provenance.main(["--warn-only", "HEAD"]) == 0
