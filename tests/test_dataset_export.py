"""The trace exports as a dataset with no private data (issue #1798)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.commands import dataset

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

PRIVATE = (
    "/home/alice",
    "alice@example.org",
    "10.1.2.3",
    "build-box.lan",
    "ghp_abcdefghijklmnopqrstuvwxyz",
    "the engine said something private",
)


def _trace(tmp_path: Path) -> Path:
    events = [
        {
            "event_type": "attempt.started",
            "task_id": "t-GH-7",
            "attempt_id": "a-t-GH-7-1",
            "source": "claude-code",
            "occurred_at": "2026-12-06T10:00:00+00:00",
            "payload": {
                "model": "opus",
                "node": "build-box.lan",
                "files": ["/home/alice/.local/state/dev-org/work/devorg/7-x/src/a.py", "tests/b.py"],
                "summary": "the engine said something private",
            },
        },
        {
            "event_type": "pr.merged",
            "external_id": "GH-7",
            "attempt_id": "a-t-GH-7-1",
            "source": "dev-org",
            "occurred_at": "2026-12-06T11:00:00+00:00",
            "payload": {
                "pr_number": 9,
                "outcome": "merged",
                "duration_s": 42,
                "host": "10.1.2.3",
                "author": "alice@example.org",
                "token": "ghp_abcdefghijklmnopqrstuvwxyz",
                "cwd": "/home/alice/secret",
            },
        },
        {"event_type": "old", "occurred_at": "2026-12-01T00:00:00+00:00", "payload": {}},
    ]
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(e) + "\n" for e in events) + "not json\n", encoding="utf-8")
    return trace


def test_export_writes_the_versioned_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dataset, "dev_org_commit", lambda: "c0ffee")
    out = tmp_path / "out"
    code = cli.main(
        ["dataset", "export", "--since", "2026-12-05", "--out", str(out), "--trace", str(_trace(tmp_path))]
    )
    assert code == 0
    rows = [json.loads(line) for line in (out / "events.jsonl").read_text().splitlines()]
    assert [r["event_type"] for r in rows] == ["attempt.started", "pr.merged"]
    first, second = rows
    assert first["issue"] == 7
    assert first["attempt"] == "a-t-GH-7-1"
    assert first["engine"] == "claude-code"
    assert first["model"] == "opus"
    assert first["files"] == ["src/a.py", "tests/b.py"]
    assert second["outcome"] == "merged"
    assert second["duration_s"] == 42.0
    assert second["pr"] == 9
    assert json.loads((out / "issues.json").read_text()) == [
        {"issue": 7, "events": 2, "attempts": 1, "first": first["time"], "last": second["time"]}
    ]
    assert json.loads((out / "prs.json").read_text())[0]["merged"] is True
    readme = (out / "README.md").read_text()
    assert dataset.SCHEMA_VERSION in readme
    assert all(f"`{name}`" in readme for name in dataset.FIELDS)


def test_no_private_data_survives_and_removals_are_listed(tmp_path: Path) -> None:
    out = tmp_path / "out"
    removed = dataset.export(_trace(tmp_path), out, "2026-12-05", commit="abc")
    written = "".join(p.read_text() for p in sorted(out.iterdir()))
    for value in PRIVATE:
        assert value not in written
    assert "alice" not in written
    rows = [json.loads(line) for line in (out / "events.jsonl").read_text().splitlines()]
    assert [r["node"] for r in rows] == ["node-1", "node-2"]
    assert removed["free_text"] >= 4
    assert removed["host_name"] >= 2
    assert removed["home_path"] >= 1
    assert "free_text" in (out / "README.md").read_text()


def test_scrubber_replaces_each_kind_in_kept_text() -> None:
    scrub = dataset.Scrubber()
    text = scrub.text("ghp_abcdefghijklmnop bob@x.io 192.168.0.1 /home/bob/x")
    assert text == "[token] person-1 node-1 [path]"
    assert set(scrub.removed) == {"token", "email", "ip_address", "home_path"}


def test_a_machine_name_inside_a_file_name_becomes_a_pseudonym() -> None:
    scrub = dataset.Scrubber(hosts={"laptop-arch-bob"})
    coverage = scrub.path(".coverage.build-box.pid42.Xab")
    assert coverage == ".coverage.node-1.pid42.Xab"
    assert scrub.text("tmp/LAPTOP-arch-bob-log") == "tmp/node-2-log"
    assert scrub.node("worker-7") == "node-3"
    assert scrub.text("ran on worker-7") == "ran on node-3"


def test_two_exports_are_byte_identical_and_name_the_commit(tmp_path: Path) -> None:
    trace = _trace(tmp_path)
    first, second = tmp_path / "a", tmp_path / "b"
    dataset.export(trace, first, "2026-12-05", commit="c0ffee")
    dataset.export(trace, second, "2026-12-05", commit="c0ffee")
    names = sorted(p.name for p in first.iterdir())
    assert names == ["README.md", "events.jsonl", "issues.json", "prs.json"]
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes()
    assert "commit: `c0ffee`" in (first / "README.md").read_text()


def test_the_commit_is_read_from_a_worktree_git_folder(tmp_path: Path) -> None:
    common = tmp_path / "repo" / ".git"
    worktree = common / "worktrees" / "w"
    worktree.mkdir(parents=True)
    (worktree / "HEAD").write_text("ref: refs/heads/b\n")
    (worktree / "commondir").write_text("../..\n")
    (common / "packed-refs").write_text("# pack\nabc123 refs/heads/b\n")
    checkout = tmp_path / "w" / "src"
    checkout.mkdir(parents=True)
    (tmp_path / "w" / ".git").write_text(f"gitdir: {worktree}\n")
    assert dataset.dev_org_commit(checkout) == "abc123"
