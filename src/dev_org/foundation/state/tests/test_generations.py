"""Generations install side by side under one record each (GEN-R32, GEN-R39, GEN-R38).

The layout is the one GEN-R32 gives: ``~/.local/state/dev-org/generations/<n>/``
with the link ``current`` naming the one the plain ``dev-org`` runs, moved by
``XDG_STATE_HOME`` as DEL-R28 requires. The doctor lines are the two of
GEN-E9, and the record fixtures are the specification's own (GEN-E5, GEN-E15).
"""

from __future__ import annotations

import ast
import json
import pathlib
import re

import pytest

from dev_org import cli
from dev_org.core.board.loop.board_loop import CheckoutStatus
from dev_org.entries.commands import doctor, lessons
from dev_org.entries.commands.doctor import checks
from dev_org.foundation.state import generations
from dev_org.foundation.state.generation_record import text as record
from dev_org.model.machines import hub_checks
from dev_org.service import settings
from dev_org.service.hosts import hub_facts
from dev_org.service.loop import checkout_staleness

SPEC = pathlib.Path(__file__).resolve().parents[5] / "spec" / "generations.md"


def _settings_in_place(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, *, key: str = "ENGY_API_KEY=sk-test"
) -> None:
    """Point doctor's settings at temporary files with the engine key in place.

    The engine key's row (t-GH-436) reads the settings' model and dev-org's
    own keys.env; point both at temporary files so the CLI doctor tests are
    deterministic wherever they run, and carry the key by default.
    """
    config = tmp_path / "config.toml"
    config.write_text('[project]\nmodel = "engy/test-model"\n', encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", config)
    keys = tmp_path / "keys.env"
    keys.write_text(f"{key}\n", encoding="utf-8")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)


def _block(marker: str, fence: str) -> str:
    text = SPEC.read_text()
    found = re.search(rf"```{fence}\n(.*?)```", text[text.index(marker) :], re.DOTALL)
    assert found, f"{marker} has no {fence} block"
    return found.group(1)


@pytest.fixture
def candidate_twin() -> dict:
    """The twin of GEN-E15: the record of generation 2, qualified."""
    return json.loads(_block("**Example GEN-E15.**", "json"))


@pytest.fixture
def baseline_twin() -> dict:
    """A baseline record: generation 1, no parent, nothing compared (GEN-E10)."""
    return {
        "schema": "dev-org.generation.v1",
        "generation": 1,
        "verdict": "baseline",
        "written_at": "2026-12-04T12:00:00Z",
        "written_by_generation": None,
        "written_from": "git history",
        "say": None,
        "built_from": None,
        "built_by": None,
        "program": None,
        "build": None,
        "budget": None,
        "judged_by": None,
        "kept_apart": None,
        "left_out": [],
        "scorecard": None,
        "needs_you": [],
    }


@pytest.fixture
def root(tmp_path, monkeypatch) -> pathlib.Path:
    """A state folder of its own, as a test or a candidate under test gets (DEL-R28)."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert generations.generations_root() == tmp_path / "dev-org" / "generations"
    return generations.generations_root()


# ---------------------------------------------------------------------------
# GEN-R13: a version, its generation, its tag
# ---------------------------------------------------------------------------


def test_versions_below_one_belong_to_generation_1():
    assert generations.generation_of_version("0.1.dev199") == 1
    assert generations.generation_of_version("0.9.9") == 1
    assert generations.generation_of_version("1.0.0") == 1


def test_a_new_first_number_is_a_new_generation():
    assert generations.generation_of_version("2.0.0") == 2
    assert generations.generation_of_version("2.1.0") == 2
    assert generations.generation_of_version("10.3.1") == 10


def test_each_version_is_the_tag_v_version():
    assert generations.version_tag("1.0.0") == "v1.0.0"
    assert generations.version_tag("2.0.0") == "v2.0.0"


def test_a_version_that_is_not_one_is_refused():
    with pytest.raises(ValueError, match="not a version"):
        generations.generation_of_version("not-a-version")


# ---------------------------------------------------------------------------
# GEN-R32: installed side by side, one record each
# ---------------------------------------------------------------------------


def test_generations_install_side_by_side_with_one_record_each(root, candidate_twin, baseline_twin):
    generations.install_generation(root, 1, baseline_twin)
    generations.install_generation(root, 2, candidate_twin)
    assert sorted(p.name for p in root.iterdir()) == ["1", "2"]
    for number, twin in ((1, baseline_twin), (2, candidate_twin)):
        directory = root / str(number)
        assert (directory / "record.json").is_file()
        assert (directory / "record.txt").is_file()
        # The text is printed from the twin, so the two cannot differ (GEN-R39).
        assert (directory / "record.txt").read_text() == record.render(twin)
        assert json.loads((directory / "record.json").read_text()) == twin


def test_the_current_link_names_the_generation_the_plain_command_runs(root, candidate_twin):
    generations.install_generation(root, 2, candidate_twin)
    (root / "current").symlink_to("2")
    assert generations.read_current(root) == 2
    state = generations.inspect(root)
    assert state.current == 2
    assert not state.current_broken


def test_install_does_not_move_the_link(root, candidate_twin):
    """The switch is the owner's; a slice here installs and names, nothing switches."""
    generations.install_generation(root, 2, candidate_twin)
    assert generations.read_current(root) is None


# ---------------------------------------------------------------------------
# GEN-R38: the two lines of GEN-E9, and the exit code
# ---------------------------------------------------------------------------


def test_doctor_names_the_installed_generations(root, candidate_twin, baseline_twin, monkeypatch):
    """GEN-E9: generation 2 current, generation 1 the fallback that built it."""
    monkeypatch.setattr(generations, "program_version", lambda: "1.0.0")
    generations.install_generation(root, 1, baseline_twin)
    generations.install_generation(root, 2, candidate_twin)
    (root / "current").symlink_to("2")
    lines, code = doctor.generation_report(root)
    assert code == 0
    assert lines == [
        "generation   2 (program 2.0.0), from specification 0.42 at 8c41e7a",
        "installed    1 (fallback), 2 (current)",
    ]


def test_doctor_says_none_on_a_development_checkout(root, monkeypatch):
    """Nothing is installed: the program runs from a development checkout (GEN-R32)."""
    monkeypatch.setattr(generations, "program_version", lambda: "0.1.dev199")
    lines, code = doctor.generation_report(root)
    assert code == 0
    assert lines == [
        "generation   none",
        "installed    none: this program runs from a development checkout",
    ]


def test_doctor_fails_when_current_is_missing(root, candidate_twin):
    generations.install_generation(root, 2, candidate_twin)
    _, code = doctor.generation_report(root)
    assert code == 1


def test_doctor_fails_when_current_is_broken(root, candidate_twin):
    generations.install_generation(root, 2, candidate_twin)
    (root / "current").symlink_to("3")
    state = generations.inspect(root)
    assert state.current_broken
    _, code = doctor.generation_report(root)
    assert code == 1


def test_doctor_fails_when_the_current_record_is_not_in_place(root, candidate_twin, baseline_twin):
    """A current record that is not baseline or qualified is missing (GEN-R38)."""
    refused = dict(candidate_twin, verdict="refused")
    generations.install_generation(root, 1, baseline_twin)
    generations.install_generation(root, 2, refused)
    (root / "current").symlink_to("2")
    lines, code = doctor.generation_report(root)
    assert code == 1
    # The current generation is still named (current); the record's verdict is
    # what refuses, and the exit code says it.
    assert lines[1] == "installed    1 (fallback), 2 (current)"


def test_generation_1_before_its_record_counts_as_in_place(root, monkeypatch):
    """GEN-R38: generation 1, before it writes its own record, counts as in place."""
    monkeypatch.setattr(generations, "program_version", lambda: "0.1.dev199")
    (root / "1").mkdir(parents=True)
    (root / "current").symlink_to("1")
    lines, code = doctor.generation_report(root)
    assert code == 0
    assert lines[0] == "generation   1 (program 0.1.dev199), from no frozen specification"
    assert lines[1] == "installed    1 (current)"


def test_a_generation_without_a_record_is_named_so(root, baseline_twin):
    generations.install_generation(root, 1, baseline_twin)
    (root / "2").mkdir()
    (root / "current").symlink_to("1")
    lines, code = doctor.generation_report(root)
    assert code == 0
    assert lines[1] == "installed    1 (current), 2 (no record)"


# ---------------------------------------------------------------------------
# The command itself: the two lines and the code, through the CLI
# ---------------------------------------------------------------------------


def _all_checks_ok(monkeypatch):
    """The fourteen checks of DEL-E2, all in place, so the exit code is the generations' alone."""
    _doctor_off_github(monkeypatch)
    monkeypatch.setattr(
        doctor,
        "_rows",
        lambda: [doctor.Row(name=name, state="ok", found="ok") for name in doctor.CHECK_NAMES],
    )


def _doctor_off_github(monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave the doctor's real rows to their stubs, and keep the lesson note off GitHub."""
    monkeypatch.setattr(lessons, "doctor_note", lambda *_a, **_k: None)


def test_the_command_prints_the_two_lines(tmp_path, monkeypatch, capsys, candidate_twin):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)  # no live checkout (DEL-R38)
    _settings_in_place(monkeypatch, tmp_path)  # no engine-key row (t-GH-436)
    root = generations.generations_root()
    generations.install_generation(root, 2, candidate_twin)
    (root / "current").symlink_to("2")
    _all_checks_ok(monkeypatch)
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out.splitlines()
    # The two lines of GEN-E9 stand among the fourteen checks and the note.
    gen = next(i for i, line in enumerate(out) if line.startswith("generation "))
    assert out[gen] == "generation   2 (program 2.0.0), from specification 0.42 at 8c41e7a"
    assert out[gen + 1] == "installed    2 (current)"


def test_the_command_fails_on_a_broken_current(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)  # no live checkout (DEL-R38)
    _settings_in_place(monkeypatch, tmp_path)  # no engine-key row (t-GH-436)
    root = generations.generations_root()
    (root / "1").mkdir(parents=True)
    (root / "current").symlink_to("9")
    _all_checks_ok(monkeypatch)
    assert cli.main(["doctor"]) == 1


def test_doctor_names_a_stale_checkout_in_the_program_row(capsys, monkeypatch, tmp_path):
    """A checkout behind origin/main is a finding (t-GH-441, CLI-R24).

    The program row names the commit the checkout has and the one it needs,
    in the state column, among the fourteen checks of DEL-E2; the exit code
    is 1 because a delivery needs a current checkout (DEL-R32). The probe is
    injected, so the test proves the row without touching the operator's
    checkout (DEL-R38).
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(
        checkout_staleness,
        "checkout_staleness",
        lambda: CheckoutStatus(head="abc1234", needed="def5678", behind=True),
    )
    _settings_in_place(monkeypatch, tmp_path)  # the engine key is in place (t-GH-436)
    # The rows that probe GitHub stay in place, so the program row is the real
    # one; the GitHub-reaching ones are stubbed ok (issue #4809).
    _doctor_off_github(monkeypatch)
    monkeypatch.setattr(checks, "_check_github", lambda: doctor.Row("github", "ok", "ok"))
    monkeypatch.setattr(checks, "_check_main", lambda: doctor.Row("main", "ok", "ok"))
    monkeypatch.setattr(checks, "_check_leftovers", lambda: doctor.Row("leftovers", "ok", "ok"))
    # The tmux row would ask a tmux server for the devorg session, and a test
    # owns no such server (TMUX-R27, issue #5952), so it is stubbed ok.
    monkeypatch.setattr(checks, "_check_tmux", lambda: doctor.Row("tmux", "ok", "installed"))
    assert cli.main(["doctor"]) == 1
    out = " ".join(capsys.readouterr().out.splitlines())
    assert "behind origin/main" in out
    assert "abc1234" in out
    assert "def5678" in out
    assert "git pull" in out


def test_doctor_reports_a_current_checkout_ok(capsys, monkeypatch, tmp_path):
    """An up-to-date checkout is not a finding and keeps the exit code."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(
        checkout_staleness,
        "checkout_staleness",
        lambda: CheckoutStatus(head="abc1234", needed="abc1234", behind=False),
    )
    monkeypatch.setattr(
        doctor,
        "_rows",
        lambda: [doctor.Row(name=name, state="ok", found="ok") for name in doctor.CHECK_NAMES],
    )
    _doctor_off_github(monkeypatch)
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("all 14 in place")
    assert not any(line.startswith("  program    MISSING") for line in out)


# The engine platform key finding on the model row (CLI-R24, DEL-R32; t-GH-436)
# ---------------------------------------------------------------------------


def _rows_with_real_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """The DEL-E2 checks all in place except the model row, which is the real one.

    The model row reads the settings' engine platform key (ADR-DEV-039,
    t-GH-436); the other thirteen checks are stubbed ``ok`` so the engine-key
    finding is proven without reaching GitHub or starting an engine
    (DEL-R38).
    """

    def rows() -> list[doctor.Row]:
        return [
            hub_checks.check_model(hub_facts.read())
            if name == "model"
            else doctor.Row(name=name, state="ok", found="ok")
            for name in doctor.CHECK_NAMES
        ]

    _doctor_off_github(monkeypatch)
    monkeypatch.setattr(doctor, "_rows", rows)


def test_doctor_names_a_missing_engine_key_in_the_model_row(capsys, monkeypatch, tmp_path):
    """A missing engine platform key is named in advance, as a MISSING model row.

    Before t-GH-436 the failure appeared only at the first engine session of a
    delivery; doctor's model row now names the key's name and file with the
    way to fix it, and exits 1 because a delivery needs it (CLI-R24, DEL-R32).
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    _settings_in_place(monkeypatch, tmp_path, key="GITHUB_APP_ID=1234")  # no ENGY_API_KEY line
    _rows_with_real_model(monkeypatch)

    assert cli.main(["doctor"]) == 1
    out = " ".join(capsys.readouterr().out.splitlines())
    assert "MISSING" in out
    assert "ENGY_API_KEY is missing from" in out
    # The long keys-file path wraps in the report, so the file name is sought
    # with the alignment spaces taken out (issue #4809).
    assert "keys.env" in out.replace(" ", "")
    assert "add ENGY_API_KEY=<sk-engy-...> to it" in out


def test_doctor_names_an_empty_engine_key_as_missing(capsys, monkeypatch, tmp_path):
    """An empty key line is a finding too: a line with no key cannot authenticate."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    _settings_in_place(monkeypatch, tmp_path, key="ENGY_API_KEY=")
    _rows_with_real_model(monkeypatch)

    assert cli.main(["doctor"]) == 1
    out = " ".join(capsys.readouterr().out.splitlines())
    assert "ENGY_API_KEY is empty in" in out
    assert "MISSING" in out


def test_doctor_prints_no_engine_key_finding_when_it_is_in_place(capsys, monkeypatch, tmp_path):
    """A usable settings key is not a finding and keeps the exit code."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    _settings_in_place(monkeypatch, tmp_path)  # ENGY_API_KEY present
    _rows_with_real_model(monkeypatch)

    assert cli.main(["doctor"]) == 0
    out = " ".join(capsys.readouterr().out.splitlines())
    assert "MISSING" not in out
    assert "engy/test-model is set, and the engine uses it" in out


# ---------------------------------------------------------------------------
# GEN-R46: the switch's text in the record, written without the lock (issue #1766)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("credentials", "DEV_ORG_AUTONOMOUS_MERGE=credentials"),
        ("  credentials  ", "DEV_ORG_AUTONOMOUS_MERGE=credentials"),
        ("", "DEV_ORG_AUTONOMOUS_MERGE unset: the specification waits for the owner"),
    ],
)
def test_the_record_writes_the_switch_text_unchanged(candidate_twin, value, expected):
    twin = dict(candidate_twin, kept_apart="enforced", autonomous_merge=value)
    lines = record.render(twin).splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("Kept apart"))
    assert lines[at + 1].strip() == expected


def test_the_record_does_not_import_the_generation_lock():
    tree = ast.parse(pathlib.Path(record.__file__).read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "dev_org.model.results.generation_lock" not in imported
