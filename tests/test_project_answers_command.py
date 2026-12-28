"""A project start's answers kept and listed with dev-org commands (issue #5248)."""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys

from dev_org import cli

SKILL = pathlib.Path(__file__).resolve().parents[1] / "skills" / "dev-org-start-project" / "SKILL.md"


def _run(tmp_path: pathlib.Path, *words: str) -> subprocess.CompletedProcess[str]:
    """One ``dev-org`` command in a new process, with its state in ``tmp_path``."""
    env = {**os.environ, "XDG_STATE_HOME": str(tmp_path), "DEVORG_STATE_DIR": str(tmp_path / "dev-org")}
    return subprocess.run(
        [sys.executable, "-c", "import sys; from dev_org.cli import main; sys.exit(main())", *words],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=60,
    )


def test_kept_answers_are_listed_by_a_new_process_in_the_order_given(tmp_path: pathlib.Path) -> None:
    for step, question, answer in (("0", "What is it?", "A plant log"), ("1", "Who uses it?", "The owner")):
        kept = _run(tmp_path, "project", "answer", "plants", step, question, answer)
        assert kept.returncode == 0, kept.stderr
    listed = _run(tmp_path, "project", "answers", "plants")
    as_json = _run(tmp_path, "project", "answers", "plants", "--json")
    assert listed.stdout.splitlines() == ["0\tWhat is it?\tA plant log", "1\tWho uses it?\tThe owner"]
    document = json.loads(as_json.stdout)
    assert [entry["question"] for entry in document["answers"]] == ["What is it?", "Who uses it?"]
    assert (document["schema"], document["start"], document["answers"][1]["answer"]) == (
        "dev-org.project-answers.v1",
        "plants",
        "The owner",
    )


def test_a_start_with_no_answers_says_so_and_exits_zero(tmp_path: pathlib.Path) -> None:
    listed = _run(tmp_path, "project", "answers", "plants")
    assert (listed.returncode, listed.stdout.strip()) == (0, "no answers are kept for the start plants yet")


def test_a_damaged_start_file_is_named_and_left_unchanged(tmp_path: pathlib.Path) -> None:
    _run(tmp_path, "project", "answer", "plants", "0", "What is it?", "A plant log")
    files = list(tmp_path.rglob("plants.json"))
    assert len(files) == 1
    files[0].write_text("{not json", encoding="utf-8")
    listed = _run(tmp_path, "project", "answers", "plants")
    kept = _run(tmp_path, "project", "answer", "plants", "1", "Who?", "Me")
    assert (listed.returncode, kept.returncode) == (1, 1)
    assert str(files[0]) in listed.stderr
    assert files[0].read_text(encoding="utf-8") == "{not json"


def test_the_skill_names_both_commands_and_the_parser_accepts_them() -> None:
    text = SKILL.read_text(encoding="utf-8")
    assert "dev_org.state.project_start" not in text
    named = sorted(set(re.findall(r"`dev-org project (answers?)\b", text)))
    assert named == ["answer", "answers"]
    parser = cli.build_parser()
    keep = parser.parse_args(["project", "answer", "plants", "0", "What is it?", "A plant log"])
    listing = parser.parse_args(["project", "answers", "plants", "--json"])
    assert (keep.verb, keep.start, keep.answer, listing.verb, listing.json) == (
        "answer",
        "plants",
        "A plant log",
        "answers",
        True,
    )
