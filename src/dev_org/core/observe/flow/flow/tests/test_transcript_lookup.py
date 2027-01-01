"""The flow diagnosis finds transcripts by the folder name Claude Code writes (issue #2505).

Step 4 reads each early-stopped engine's last words. On 17 Dec it said the
transcripts were missing while they were on disk (epic #1277); these tests pin
the lookup to Claude Code's naming, the folder named when none is found, and
that the lookup never writes.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from dev_org.core.observe.flow.flow.diagnosis import Transcripts, diagnose
from dev_org.entries.commands import diagnose as command
from dev_org.foundation.state.trace_records import trace as follow_trace

WORK = Path("/home/roy/.local/state/dev-org/work")
EPIC_FOLDERS = {
    291: "-home-roy--local-state-dev-org-work-devorg-291-one-storage-contract-suite-and",
    1248: "-home-roy--local-state-dev-org-work-devorg-1248-the-backlog-s-dependencies-are",
}
WORKTREES = {
    291: WORK / "devorg" / "291-one-storage-contract-suite-and",
    1248: WORK / "devorg" / "1248-the-backlog-s-dependencies-are",
}
REPLAY = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "flow_2026-12-17_transcripts.jsonl"
SINCE = datetime(2026, 12, 16, 22, 30, tzinfo=UTC)
UNTIL = datetime(2026, 12, 17, 0, 30, tzinfo=UTC)


def _write_transcript(projects: Path, name: str, words: str) -> Path:
    folder = projects / name
    folder.mkdir(parents=True)
    entry = {"type": "assistant", "message": {"content": [{"type": "text", "text": words}]}}
    (folder / "s.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return folder


def _state(path: Path) -> tuple[bytes, int, int]:
    content = path.read_bytes() if path.is_file() else b""
    return content, path.stat().st_mtime_ns, path.stat().st_mode


def _snapshot(root: Path) -> dict[str, tuple[bytes, int, int]]:
    return {str(path): _state(path) for path in sorted(root.rglob("*"))}


def test_the_transcript_folder_follows_claude_codes_naming(tmp_path: Path) -> None:
    """Both folders quoted in epic #1277 are the ones the lookup returns for their worktrees."""
    for issue, name in EPIC_FOLDERS.items():
        folder = _write_transcript(tmp_path, name, f"Issue #{issue} is done")
        assert command.transcript_folder(tmp_path, WORKTREES[issue]) == folder
    looked = command.looked_in(tmp_path, set(EPIC_FOLDERS), work=WORK)
    assert looked == {str(issue): str(tmp_path / name) for issue, name in EPIC_FOLDERS.items()}
    words = command.last_words(tmp_path, set(EPIC_FOLDERS), work=WORK)
    assert words == {"291": "Issue #291 is done", "1248": "Issue #1248 is done"}


def test_a_missing_transcript_names_the_folder_looked_for(tmp_path: Path) -> None:
    """With no folder on disk, step 4 says where it looked instead of only 'missing'."""
    issues = set(EPIC_FOLDERS)
    looked = command.looked_in(tmp_path, issues, work=WORK)
    records = follow_trace.read_trace(REPLAY)
    result = diagnose(records, since=SINCE, until=UNTIL, last_words=Transcripts({}, looked))
    step4 = next(step for step in result.steps if step.number == 4)
    for issue in issues:
        assert f"issue #{issue}: no transcript at {looked[str(issue)]}" in step4.note
        assert str(tmp_path) in looked[str(issue)]
    assert ": missing" not in step4.note


def test_the_transcript_lookup_is_read_only(tmp_path: Path) -> None:
    """Reading the transcripts leaves every file and folder exactly as it was, even when write-protected."""
    folders = [_write_transcript(tmp_path, name, "done") for name in EPIC_FOLDERS.values()]
    for folder in folders:
        (folder / "s.jsonl").chmod(0o444)
        folder.chmod(0o555)
    before = _snapshot(tmp_path)
    try:
        command.transcript_folder(tmp_path, WORKTREES[291])
        command.looked_in(tmp_path, set(EPIC_FOLDERS) | {7}, work=WORK)
        assert command.last_words(tmp_path, set(EPIC_FOLDERS) | {7}, work=WORK)
        assert _snapshot(tmp_path) == before
    finally:
        for folder in folders:
            folder.chmod(0o755)
