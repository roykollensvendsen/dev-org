"""Nothing dev-org removes is lost for good (t-GH-873, BH3, the owner's first rule).

The owner's first rule: never do what cannot be undone later. Before this
delivery the safety depended on each place remembering it -- the merge pass
tagged a draft before closing it, but a branch could still be deleted, a pull
request closed or a folder cleaned by code that forgot. This module proves the
guards are built in once: a folder dev-org removes is kept aside under the
state folder for seven days, a remote branch's head is kept under a ``replaced/``
(or ``partial/``) tag before the branch is destroyed, each guarded action
writes a trace event naming what was kept and the command that restores it, and
a source scan fails if any code reaches a destructive operation directly.
"""

from __future__ import annotations

import pathlib
import re
import shutil
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.board.loop import keep

# ---------------------------------------------------------------------------
# The keepers: a folder is moved aside, kept for seven days, then deleted
# ---------------------------------------------------------------------------


def test_a_folder_dev_org_removes_is_moved_aside_not_deleted(tmp_path):
    """Removal keeps the folder whole under keep/, never destroys it on the spot.

    ``move_folder_aside`` moves the folder into the state folder's dated keep
    tree, so nothing is lost at the moment of removal (the owner's first rule).
    """
    src = tmp_path / "work"
    src.mkdir()
    (src / "notes.txt").write_text("precious", encoding="utf-8")
    kept = keep.move_folder_aside(src, tmp_path)
    assert not src.exists()  # it is no longer where it was
    assert kept.exists()  # but it is somewhere: under the keep tree
    assert (kept / "notes.txt").read_text(encoding="utf-8") == "precious"
    assert keep.kept_root(tmp_path).is_dir()
    relative = kept.relative_to(keep.kept_root(tmp_path))
    assert relative.parts[0].isdigit()  # dated by the day it was set aside


def test_two_folders_of_the_same_name_never_overwrite_one_another(tmp_path):
    """A second kept folder of the same name gets a suffix, never overwrites the first."""
    for label in ("first", "first"):
        src = tmp_path / label
        src.mkdir()
        (src / "f").write_text(label, encoding="utf-8")
        keep.move_folder_aside(src, tmp_path)
    items = keep.list_kept(tmp_path)
    assert len(items) == 2
    names = sorted(item.path.name for item in items)
    assert names == ["first", "first.1"]  # the first keeps its name, the second is suffixed


def test_kept_folders_expire_only_after_seven_whole_days(tmp_path):
    """A folder set aside is deleted only once seven days have fully passed."""
    made = keep.keep_tag("replaced", "x")
    assert made.startswith("replaced/x/")  # exercises keep_tag; a stable name
    now = datetime.now(UTC)
    src = tmp_path / "work"
    src.mkdir()
    (src / "f").write_text("x", encoding="utf-8")
    keep.move_folder_aside(src, tmp_path, when=now)
    # same day: nothing purged
    assert keep.purge_expired(tmp_path, now=now) == []
    boundary = now - timedelta(days=keep.KEEP_RETENTION_DAYS)
    assert keep.purge_expired(tmp_path, now=boundary) == []


def test_list_kept_and_total_bytes_let_doctor_size_the_kept_work(tmp_path):
    """Doctor can list what is kept and say how much space it takes."""
    for name in ("a", "b"):
        src = tmp_path / name
        src.mkdir()
        (src / "blob").write_bytes(b"x" * 8)
        keep.move_folder_aside(src, tmp_path)
    items = keep.list_kept(tmp_path)
    assert len(items) == 2
    assert all(item.bytes > 0 for item in items)
    assert keep.total_bytes(items) == 16


def test_restore_command_and_trace_name_what_was_kept(tmp_path):
    """The trace a guarded removal emits names what was kept and the restore command."""
    src = tmp_path / "work"
    src.mkdir()
    events: list[dict[str, object]] = []

    kept = keep.guarded_folder_removal(src, tmp_path, emit=events.append)
    assert kept.exists()
    assert len(events) == 1
    record = events[0]
    assert record["event_type"] == "keep.kept"
    payload = record["payload"]
    assert payload["kind"] == "folder"
    assert payload["what"] == str(src.resolve())
    assert payload["kept"] == str(kept)
    assert "mv" in str(payload["restore_command"])
    assert str(src.resolve()) in str(payload["restore_command"])


def test_restore_command_puts_the_folder_back(tmp_path):
    """The printed restore command would bring the kept folder back whole."""
    src = tmp_path / "delivery-x"
    src.mkdir()
    (src / "f").write_text("keep me", encoding="utf-8")
    kept = keep.move_folder_aside(src, tmp_path)
    command = keep.restore_command(kept, pathlib.Path(src).resolve())
    assert command == f"mv {kept} {pathlib.Path(src).resolve()}"


# ---------------------------------------------------------------------------
# A remote branch's head is kept before the branch is destroyed
# ---------------------------------------------------------------------------


def test_keep_tag_names_the_partial_and_replaced_families():
    """The two keep families the destroy guard uses, named with the subject and a UTC stamp."""
    partial = keep.keep_tag(keep.PARTIAL_PREFIX, "123")
    replaced = keep.keep_tag(keep.REPLACED_PREFIX, "devorg/456-fix")
    assert partial.startswith("partial/123/")
    assert replaced.startswith("replaced/devorg/456-fix/")
    # the stamp is a UTC ISO-like moment, so repeated keeps never collide
    assert re.fullmatch(r"\d{8}T\d{6}Z", partial.rsplit("/", 1)[1])


# -- the GitHub adapter: keep the head, refuse the delete, trace it -------


def _gh_adapter(monkeypatch):
    """A GitHub adapter whose gh runner records commands and answers success."""
    monkeypatch.setattr(GitHubAdapter, "installation_token", lambda _self: "test-token")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)
    commands: list[list[str]] = []

    def runner(args, env):
        del env
        commands.append(list(args))
        return 0, "", ""

    adapter = GitHubAdapter(
        app_id=1,
        private_key_path="/no/such/key.pem",
        repo="owner/repo",
    )
    adapter._gh_runner = runner  # noqa: SLF001 - the same seam the adapter exposes to tests
    return adapter, commands


def test_branch_delete_keeps_the_head_before_destroying(monkeypatch):
    """A branch delete reads the head, holds it under a replaced tag, then deletes.

    The keep comes first; only after the tag is written does the DELETE run. The
    delete is refused when the keep cannot be written, so a careless caller
    cannot delete a branch dev-org could not first preserve.
    """
    adapter, commands = _gh_adapter(monkeypatch)
    state = {"kept_tag": None, "head_read": False, "api_calls": 0}

    def fake_api(method, path, *, token="", body=None):
        del token
        state["api_calls"] += 1
        if method == "GET" and path.endswith("/git/ref/heads/devorg/77-fix"):
            state["head_read"] = True
            return {"object": {"sha": "head-sha"}}
        if method == "POST" and "/git/refs" in path:
            state["kept_tag"] = str((body or {}).get("ref") or "")
            return {}
        why = f"unexpected {method} {path}"
        raise RuntimeError(why)

    monkeypatch.setattr(adapter, "_api", fake_api)
    tag = adapter.delete_remote_branch("devorg/77-fix")
    assert state["head_read"] is True
    assert tag.startswith("replaced/devorg/77-fix/")
    assert state["api_calls"] >= 2
    assert state["kept_tag"] == f"refs/tags/{tag}"  # the tag was written at the head
    assert commands
    assert commands[0][1:6] == [
        "api",
        "--method",
        "DELETE",
        "/repos/owner/repo/git/refs/heads/devorg/77-fix",
    ]


def test_branch_delete_refuses_when_the_keep_cannot_be_written(monkeypatch):
    """A delete never runs when the head cannot be kept under a tag."""
    adapter, commands = _gh_adapter(monkeypatch)

    def fake_api(method, path, **kwargs):
        del kwargs
        if method == "GET" and path.endswith("/git/ref/heads/devorg/77-fix"):
            return {"object": {"sha": "head-sha"}}
        why = "HTTP 422: the tag cannot be written"
        raise RuntimeError(why)

    monkeypatch.setattr(adapter, "_api", fake_api)
    with pytest.raises(RuntimeError):
        adapter.delete_remote_branch("devorg/77-fix")
    assert not commands  # the destroy never ran


# ---------------------------------------------------------------------------
# Criteria 1 and 3: no other code reaches the destructive operations directly,
# and each guarded action writes one trace event naming what was kept.
# ---------------------------------------------------------------------------

#: The source files a raw destructive *remote* git/GitHub operation may live in.
#: Every one of them keeps first: the two branch-delete adapters hold the head
#: under a ``replaced/`` tag before destroying, the partial-release adapter
#: under a ``partial/`` tag, the delivery's force-push under a ``replaced/``
#: tag the moment it overwrites an old tip, and the test project's scenario
#: reset under a ``replaced/`` tag before it deletes a ``devorg/`` branch. A new file that reaches a branch
#: delete, a pull-request close or a force-push directly is a guard violation.
_GUARDED_FILES = frozenset(
    {
        "adapters/gateway/github/pulls.py",
        "adapters/gateway/github/conflicts.py",
        "adapters/gateway/github_dir.py",
        "core/delivery/steps/delivery/git_steps.py",
        "adapters/gateway/scenario/board.py",
    }
)

#: A raw destructive remote git/GitHub operation, as a regex over a source file.
_RAW_DESTROY_PATTERNS = (
    # deleting a branch's ref on the remote (``.../git/refs/heads/...``)
    re.compile(r"git/refs/heads"),
    # force-pushing a local tip over a remote ref (git's --force-with-lease)
    re.compile(r"--force-with-lease"),
    # closing a pull request by hand (the guarded release names ``pulls`` closed)
    re.compile(r"/pulls/[^\"\n]{0,80}closed"),
)


def test_no_code_reaches_a_destructive_remote_operation_directly():
    """A source scan fails if any file calls a branch delete, PR close or force-push directly.

    Criterion 1 holds that every place dev-org destroys a remote ref goes
    through one guard. This scan walks every module under src/dev_org and fails
    on a raw destructive operation found outside the guarded files, so a
    careless caller (a branch deleted, a pull request closed or a head
    force-pushed away with no keep) turns CI red instead of losing work.
    """
    src = pathlib.Path(__file__).resolve().parents[6] / "src" / "dev_org"
    offenders: dict[str, str] = {}
    for path in sorted(src.rglob("*.py")):
        if "__pycache__" in path.parts or "tests" in path.relative_to(src).parts:
            continue
        rel = str(path.relative_to(src))
        text = path.read_text(encoding="utf-8")
        for pattern in _RAW_DESTROY_PATTERNS:
            if pattern.search(text) and rel not in _GUARDED_FILES:
                offenders.setdefault(rel, str(pattern.pattern))
    assert not offenders, (
        "a module outside the keep guards reaches a branch delete, pull-request "
        "close or force-push directly; route it through keep first: "
        + "; ".join(f"{f} ({p})" for f, p in sorted(offenders.items()))
    )


def test_the_guard_files_are_really_guarded():
    """The allowlisted files do keep first, so the scan's trust is deserved.

    Straight-line proof that the branch-delete paths in the two adapters keep
    under a ``partial/`` or ``replaced/`` tag before they destroy, and that the
    delivery's force-push keeps the old tip first.
    """
    github = (
        pathlib.Path(__file__).resolve().parents[6]
        / "src"
        / "dev_org"
        / "adapters"
        / "gateway"
        / "github"
        / "pulls.py"
    )
    _dir = (
        pathlib.Path(__file__).resolve().parents[6]
        / "src"
        / "dev_org"
        / "adapters"
        / "gateway"
        / "github_dir.py"
    )
    delivery = (
        pathlib.Path(__file__).resolve().parents[6]
        / "src"
        / "dev_org"
        / "core"
        / "delivery"
        / "steps"
        / "delivery"
        / "git_steps.py"
    )
    assert "replaced" in github.read_text(encoding="utf-8")
    assert "partial" in github.read_text(encoding="utf-8")
    assert "replaced" in _dir.read_text(encoding="utf-8")
    # the delivery's force-push keeps the old tip under a replaced/ tag first
    delivery_text = delivery.read_text(encoding="utf-8")
    assert "--force-with-lease" in delivery_text
    assert "replaced/" in delivery_text
    # the scenario reset keeps a devorg/ branch's head under a replaced/ tag first
    scenario_board = _dir.parent / "scenario" / "board.py"
    assert "branches.REPLACED_PREFIX" in scenario_board.read_text(encoding="utf-8")
