"""CI refuses a pushed secret (issue #274).

The `secrets` workflow runs gitleaks, pinned by its checksum, on every pull
request. The allow list names each placeholder it lets through with a reason,
and a self-test proves the scan fails on a seeded fake key and passes once the
key is gone.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "secrets.yml"
CONFIG = ROOT / ".gitleaks.toml"
SELFTEST = ROOT / "scripts" / "secret_scan_selftest.sh"


def test_the_secrets_job_runs_on_every_pull_request() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^on:\n  pull_request:\n", text, re.MULTILINE)
    assert re.search(r"^  secrets:\n", text, re.MULTILINE)
    # The whole history is fetched, so a key in any commit of the PR is seen.
    assert "fetch-depth: 0" in text


def test_gitleaks_is_pinned_to_a_release_by_its_checksum() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^  GITLEAKS_VERSION: \d+\.\d+\.\d+$", text, re.MULTILINE)
    assert re.search(r"^  GITLEAKS_SHA256: [0-9a-f]{64}$", text, re.MULTILINE)
    assert "sha256sum --check --strict" in text
    for action in re.findall(r"uses: (\S+)", text):
        assert re.search(r"@[0-9a-f]{40}$", action), f"{action} is not pinned to a commit"


def test_every_allowed_value_carries_a_reason_and_names_exact_values() -> None:
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    assert config["extend"]["useDefault"] is True
    entries = config["allowlists"]
    assert 1 <= len(entries) <= 5, "the allow list must stay short"
    for entry in entries:
        assert len(entry.get("description", "")) > 20, entry
        # An entry allows values, never whole files or folders.
        assert "paths" not in entry, entry
        assert entry["regexes"], entry


def test_the_old_store_password_from_issue_270_is_allowed() -> None:
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    patterns = [p for entry in config["allowlists"] for p in entry["regexes"]]
    assert any(re.search(p, "password=devorg") for p in patterns)


def test_the_redaction_tests_sample_token_is_allowed_by_its_exact_value() -> None:
    """The sample from issue #2642 passes; a longer value that holds it does not."""
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    entry = next(e for e in config["allowlists"] if "transcript" in e["description"])
    assert entry["regexTarget"] == "secret"

    sample = "abc123def456"
    assert any(re.search(p, sample) for p in entry["regexes"])
    for other in (f"{sample}7", f"x{sample}"):
        assert not any(re.search(p, other) for p in entry["regexes"]), other


def test_the_workflow_runs_the_seeded_key_self_test() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "scripts/secret_scan_selftest.sh" in text
    assert SELFTEST.stat().st_mode & 0o111, "the self-test must be executable"


NO_GITLEAKS = shutil.which("gitleaks") is None


@pytest.mark.skipif(
    NO_GITLEAKS, reason="gitleaks is not installed here; the secrets workflow runs the self-test"
)
def test_the_scan_fails_on_a_seeded_fake_key_and_passes_once_removed() -> None:
    result = subprocess.run([str(SELFTEST), str(CONFIG)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok: the scan fails on the seeded key" in result.stdout
    assert "ok: the scan passes once the key is removed" in result.stdout


def _rules_that_flag(folder: Path, *options: str) -> list[tuple[str, int]]:
    """The rule and line of each finding gitleaks reports in a folder."""
    report = folder.parent / "findings.json"
    command = ["gitleaks", "dir", "--no-banner", "--redact", "--report-format", "json"]
    subprocess.run(
        [*command, "--report-path", str(report), *options, str(folder)],
        capture_output=True,
        check=False,
    )
    return [(found["RuleID"], found["StartLine"]) for found in json.loads(report.read_text(encoding="utf-8"))]


@pytest.mark.skipif(NO_GITLEAKS, reason="gitleaks is not installed here")
def test_the_line_named_on_issue_2642_is_what_the_scan_flagged(tmp_path: Path) -> None:
    """Gitleaks' own rules flag the line as `generic-api-key`; our settings let it pass."""
    folder = tmp_path / "scanned"
    folder.mkdir()
    line = '            "call it with token=abc123def456 now",\n'
    (folder / "test_redaction.py").write_text("\n" * 41 + line, encoding="utf-8")
    defaults = tmp_path / "defaults.toml"
    defaults.write_text("[extend]\nuseDefault = true\n", encoding="utf-8")

    assert _rules_that_flag(folder, "--config", str(defaults)) == [("generic-api-key", 42)]
    assert _rules_that_flag(folder, "--config", str(CONFIG)) == []


#: The line of `src/dev_org/identity.py` that turned main and every pull request red on 29 Dec 2026.
CODE_TAKEN_FOR_A_KEY = (
    "    _append_login_record(records_path, token_hash, revoked_at=now or datetime.now(UTC))\n"
)


def test_the_login_record_code_is_allowed_by_its_exact_value() -> None:
    """The argument the scan took for a key passes; a longer value that holds it does not."""
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    patterns = [
        p for entry in config["allowlists"] if entry["regexTarget"] == "secret" for p in entry["regexes"]
    ]

    sample = "revoked_at=now"
    assert sample in CODE_TAKEN_FOR_A_KEY
    assert any(re.search(p, sample) for p in patterns)
    for other in (f"{sample}7", f"x{sample}"):
        assert not any(re.search(p, other) for p in patterns), other


@pytest.mark.skipif(NO_GITLEAKS, reason="gitleaks is not installed here")
def test_the_login_record_code_is_what_the_scan_flagged(tmp_path: Path) -> None:
    """Gitleaks' own rules flag the line as `generic-api-key`; our settings let it pass."""
    folder = tmp_path / "scanned"
    folder.mkdir()
    (folder / "identity.py").write_text(CODE_TAKEN_FOR_A_KEY, encoding="utf-8")
    defaults = tmp_path / "defaults.toml"
    defaults.write_text("[extend]\nuseDefault = true\n", encoding="utf-8")

    assert _rules_that_flag(folder, "--config", str(defaults)) == [("generic-api-key", 1)]
    assert _rules_that_flag(folder, "--config", str(CONFIG)) == []
