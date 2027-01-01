"""A clash only in the test-times file is merged by itself (issue #3639).

``.test_durations`` maps each test to its measured seconds. Two pull requests
that add tests nearly always clash there, and the clash needs no judgement:
the conflict step joins the two maps key by key, main's value winning.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter, rebase_taking_main
from dev_org.core.merge.steps.merge.conflict_resolve import CONFLICT_STEP, hand_on
from dev_org.model.names.branches import KEYWISE_MERGED_FILES, merge_json_maps

if TYPE_CHECKING:
    import pathlib

DURATIONS = ".test_durations"
BASE = {"t::old": 1.0}
MAIN_ADDS = {"t::shared": 2.0, "t::main_only": 3.0}
BRANCH_ADDS = {"t::shared": 9.0, "t::branch_only": 4.0}


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _write(repo: pathlib.Path, name: str, text: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")


def _times(mapping: dict[str, float]) -> str:
    return json.dumps(mapping, sort_keys=True, indent=4) + "\n"


def _diverged(
    tmp_path: pathlib.Path, *, main_text: str | None = None, hand_clash: bool = False
) -> pathlib.Path:
    """A repository whose ``work`` branch and ``main`` both added keys to the test-times file."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "t")
    _write(repo, DURATIONS, _times(BASE))
    _write(repo, "code.py", "x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "work")
    _write(repo, DURATIONS, _times({**BASE, **BRANCH_ADDS}))
    _write(repo, "new.py", "y = 1\n")
    if hand_clash:
        _write(repo, "code.py", "x = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "work")
    _git(repo, "checkout", "main")
    _write(repo, DURATIONS, main_text if main_text is not None else _times({**BASE, **MAIN_ADDS}))
    _write(repo, "code.py", "x = 3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "main moved")
    _git(repo, "checkout", "work")
    return repo


def test_the_rebase_joins_the_test_times_key_by_key_with_main_winning(tmp_path: pathlib.Path) -> None:
    repo = _diverged(tmp_path)
    rebase_taking_main(str(repo), frozenset(), base="main", merged=KEYWISE_MERGED_FILES)
    joined = json.loads((repo / DURATIONS).read_text(encoding="utf-8"))
    assert joined == {"t::old": 1.0, "t::shared": 2.0, "t::main_only": 3.0, "t::branch_only": 4.0}
    assert _git(repo, "merge-base", "HEAD", "main") == _git(repo, "rev-parse", "main")
    assert (repo / "new.py").read_text(encoding="utf-8") == "y = 1\n"


def test_a_test_times_clash_beside_a_hand_written_clash_is_still_refused(tmp_path: pathlib.Path) -> None:
    repo = _diverged(tmp_path, hand_clash=True)
    before = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=r"code\.py"):
        rebase_taking_main(str(repo), frozenset(), base="main", merged=KEYWISE_MERGED_FILES)
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == ""


def test_a_test_times_file_that_is_not_json_aborts_the_repair(tmp_path: pathlib.Path) -> None:
    repo = _diverged(tmp_path, main_text="{ not json\n")
    before = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="not valid JSON"):
        rebase_taking_main(str(repo), frozenset(), base="main", merged=KEYWISE_MERGED_FILES)
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == ""


def test_joining_refuses_a_side_that_is_not_a_json_object() -> None:
    with pytest.raises(TypeError, match="not a JSON object"):
        merge_json_maps("[1, 2]", "{}")


class _Recorder:
    def __init__(self) -> None:
        self.events: list[str] = []

    def __call__(self, event: str, payload: dict[str, object], message: str) -> None:
        del payload, message
        self.events.append(event)


def _origin_adapter(
    tmp_path: pathlib.Path, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> GitHubAdapter:
    """An adapter whose origin is a bare copy of ``repo``, with PR #7 open on ``work``."""
    origin = tmp_path / "origin.git"
    _git(repo, "checkout", "main")  # the origin's default branch is main, as on GitHub
    _git(tmp_path, "clone", "--bare", str(repo), str(origin))
    adapter = GitHubAdapter(app_id=1, private_key_path="/nonexistent", repo=str(origin))
    monkeypatch.setattr(adapter, "list_open_prs", lambda: [{"number": 7, "branch": "work"}])
    return adapter


def test_the_conflict_step_repairs_a_test_times_only_clash_and_hands_it_on(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _diverged(tmp_path)
    adapter = _origin_adapter(tmp_path, repo, monkeypatch)
    record = _Recorder()
    step = hand_on(adapter, "7", record)
    assert step == CONFLICT_STEP
    assert record.events == ["merge.conflict_handed"]
    origin = tmp_path / "origin.git"
    pushed = json.loads(_git(origin, "show", f"work:{DURATIONS}"))
    assert pushed == {"t::old": 1.0, "t::shared": 2.0, "t::main_only": 3.0, "t::branch_only": 4.0}
    assert _git(origin, "merge-base", "work", "main") == _git(origin, "rev-parse", "main")


def test_the_conflict_step_repairs_on_a_host_whose_git_has_no_identity(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repair clone commits as dev-org, so a host with no git name or email still repairs."""
    repo = _diverged(tmp_path)
    adapter = _origin_adapter(tmp_path, repo, monkeypatch)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(name, raising=False)
    assert adapter.resolve_conflict(pr="7") is True
    pushed = json.loads(_git(tmp_path / "origin.git", "show", f"work:{DURATIONS}"))
    assert pushed["t::branch_only"] == 4.0


def test_the_conflict_step_leaves_a_clash_in_hand_written_code_for_the_engine(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _diverged(tmp_path, hand_clash=True)
    adapter = _origin_adapter(tmp_path, repo, monkeypatch)
    before = _git(tmp_path / "origin.git", "rev-parse", "work")
    assert adapter.resolve_conflict(pr="7") is False
    assert _git(tmp_path / "origin.git", "rev-parse", "work") == before
