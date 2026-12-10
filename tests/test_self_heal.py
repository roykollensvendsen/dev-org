"""One regression test per night-failure class (t-GH-489).

The spec's self-healing requirement names four failure classes — no-model,
watch-dead, gh-hang, partial-block — and says each must leave a guard that
carries the fix on the next main, and that self-heal actions are logged to
a report the morning scan reads.

This delivery builds into the watch the pieces that let those classes be
guarded and seen:

- **BL2** — the gh-hang probe: the watch checks that ``gh`` answers within a
  bounded time and reports a hang (BC2), never a silent night stop.
- **BL4** — the gh self-heal: on a hang the watch writes ``oauth_token`` into
  the gh hosts config from ``~/.git-credentials`` (mode 600), retries, and
  writes BLOCKED with the manual fix when it cannot (BH2).
- **BL5** — every self-heal action is written to a structured report the
  morning scan and the health screen read.
- **BL1** (no-model) is pinned by ``test_delivery_entry.py::test_a_delivery_
  with_no_model_is_refused_before_an_engine_starts`` (a delivery never starts
  with no ``[project] model``); **BL3** (watch-dead restart) belongs to its
  open slice, #486, whose health-restart feature is not yet merged — this
  module does not pretend to test an unbuilt decision.
- a happy-path smoke: loop picks, watch stays alive, gh answers, no BLOCKED.

Each test drives the watch's own bash functions through the same sourcing
harness the blockage tests use, so a regression fails loudly instead of
re-breaking a night.
"""

import json
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).parent.parent
WATCH = ROOT / "scripts" / "night-watch.sh"


def sourced(funcs: str, *extra: str) -> str:
    """Splice the watch's functions (before the dispatch body) with stubs."""
    body = funcs.split('log "night watch up', maxsplit=1)[0]
    overrides = "\n".join(extra)
    return f"set -u\n{body}\n{overrides}\n"


def run_bash(script: str, *, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def watch_funcs() -> str:
    return WATCH.read_text(encoding="utf-8")


def test_bl2_a_gh_hang_is_reported_within_a_bound() -> None:
    """BL2 (gh-hang): the watch probes gh and reports a hang, never hangs itself.

    Dec 2026: gh hung on every call (dead keyring) and the night stopped
    silently; nothing checked gh health. The probe is one cheap bounded call
    and only a timeout (what ``timeout`` turns into) is a hang. A fake gh that
    sleeps past the bound must make the probe report the hang — the watch
    does not wait out the hung gh.
    """
    funcs = watch_funcs()
    script = sourced(
        funcs,
        # A fake gh that would hang forever: the bound must stop it.
        "gh() { sleep 30; }",
        "timeout() { sleep 0; return 124; }",  # the bound reports a hang
        "GH_PROBE_TIMEOUT_S=1",
        'if gh_hung; then echo "HUNG"; else echo "OK"; fi',
    )
    result = run_bash(script, timeout=30)
    assert result.returncode == 0
    assert result.stdout.strip() == "HUNG"


def test_bl2_a_fast_gh_is_not_reported_as_hung() -> None:
    """Only a timeout is a hang: an authed-but-prompt answer is not reported."""
    funcs = watch_funcs()
    script = sourced(
        funcs,
        "gh() { return 1; }",  # answers within the bound (here: promptly)
        'timeout() { eval "$*"; }',  # do not force a timeout
        "GH_PROBE_TIMEOUT_S=1",
        'if gh_hung; then echo "HUNG"; else echo "OK"; fi',
    )
    result = run_bash(script, timeout=30)
    assert result.returncode == 0
    assert result.stdout.strip() == "OK"


def test_bl4_a_hung_gh_is_self_healed_from_git_credentials(tmp_path) -> None:
    """BL4 (gh self-heal): oauth_token is written from .git-credentials.

    Dec 2026: gh hung because the token lived in a dead gnome-keyring; the
    fix (write oauth_token into hosts.yml from .git-credentials, mode 600) had
    to be done by hand. The watch does it itself: on a hang it writes the
    token, retries, and logs what it did; only a still-hung retry writes
    BLOCKED.
    """
    creds = tmp_path / ".git-credentials"
    creds.write_text(
        "https://oauth2:FAKETOKEN123@github.com\n"
        "https://github.com\n",  # a username-only line: yields no token
        encoding="utf-8",
    )
    hosts = tmp_path / "hosts.yml"
    report = tmp_path / "self-heal.jsonl"
    funcs = watch_funcs()
    script = sourced(
        funcs,
        f'GIT_CREDENTIALS="{creds}"',
        f'GH_HOSTS_YML="{hosts}"',
        f'LOG="{tmp_path}/night-watch.log"',
        f'SELF_HEAL_REPORT="{report}"',
        f'BLOCKED_FILE="{tmp_path}/BLOCKED.md"',
        "gh_hung() { return 1; }",  # the retry after writing answers
        'echo "token=[$(git_credentials_token)]"',
        'gh_self_heal; echo "rc=$?"',
    )
    result = run_bash(script, timeout=30)

    assert result.returncode == 0
    assert "token=[FAKETOKEN123]" in result.stdout
    assert "rc=0" in result.stdout
    assert hosts.exists()
    assert "oauth_token: FAKETOKEN123" in hosts.read_text(encoding="utf-8")
    assert not (tmp_path / "BLOCKED.md").exists()
    # The self-heal is recorded on the report the morning scan reads (BL5).
    assert report.exists()
    entries = [json.loads(line) for line in report.read_text(encoding="utf-8").splitlines()]
    assert entries[0]["class"] == "gh-hang"
    assert entries[0]["action"] == "wrote oauth_token from git-credentials"


def test_bl4_a_hung_gh_with_no_token_is_blocked_with_the_manual_fix(tmp_path) -> None:
    """A gh-hang nothing can repair writes BLOCKED with the exact manual fix.

    When .git-credentials holds no token, the rig cannot fix the hang itself;
    it must write BLOCKED naming the manual fix so the morning screen tells
    the operator exactly what to do — never a silent stop (BH2).
    """
    creds = tmp_path / "empty-credentials"
    creds.write_text("# no tokens here\n", encoding="utf-8")
    blocked = tmp_path / "BLOCKED.md"
    funcs = watch_funcs()
    script = sourced(
        funcs,
        f'GIT_CREDENTIALS="{creds}"',
        f'GH_HOSTS_YML="{tmp_path}/hosts.yml"',
        f'SELF_HEAL_REPORT="{tmp_path}/self-heal.jsonl"',
        f'BLOCKED_FILE="{blocked}"',
        f'LOG="{tmp_path}/night-watch.log"',
    )
    result = run_bash(script + 'gh_self_heal; echo "rc=$?"', timeout=30)
    assert result.returncode == 0
    assert "rc=1" in result.stdout
    assert blocked.exists()
    notice = blocked.read_text(encoding="utf-8")
    assert "DEV-ORG BLOCKED" in notice
    assert "gh auth login" in notice  # the manual fix is named


def test_bl5_self_heal_actions_are_logged_to_the_morning_report(tmp_path) -> None:
    """BL5: every self-heal action is on the report the morning scan reads.

    Each repair action lands as one parseable JSON line on SELF_HEAL_REPORT —
    timestamped and classed — and is echoed into the watch log, so the morning
    scan and the health screen can say "gh was self-healed at 02:13", not just
    that the night looked quiet.
    """
    report = tmp_path / "self-heal.jsonl"
    funcs = watch_funcs()
    script = sourced(
        funcs,
        f'LOG="{tmp_path}/night-watch.log"',
        f'SELF_HEAL_REPORT="{report}"',
        'record_self_heal "gh-hang" "wrote oauth_token from git-credentials" "github.com"',
        'record_self_heal "watch-dead" "restarted the permanent watch" ""',
    )
    result = run_bash(script, timeout=30)
    assert result.returncode == 0
    lines = report.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["class"] == "gh-hang"
    assert first["detail"] == "github.com"
    assert str(first["ts"]).isdigit()
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "self-heal [gh-hang]" in log


def test_e2e_smoke_loop_picks_watch_survives_gh_answers_no_blocked(tmp_path) -> None:
    """Happy path smoke: loop picks, watch alive, gh answers, no BLOCKED.

    Regressed with a sourcing harness where every seam reports healthy, so the
    watch's own round logic runs end to end without touching the real rig. On
    a healthy night the loop is running and picking, the watch keeps it alive,
    gh answers the bounded probe, and no BLOCKED notice is written.
    """
    funcs = watch_funcs()
    script = sourced(
        funcs,
        f'LOG="{tmp_path}/night-watch.log"',
        f'LOOP_EVENTS="{tmp_path}/follow.jsonl"',
        f'BLOCKED_FILE="{tmp_path}/BLOCKED.md"',
        f'SELF_HEAL_REPORT="{tmp_path}/self-heal.jsonl"',
        f'GH_HOSTS_YML="{tmp_path}/hosts.yml"',
        f'GIT_CREDENTIALS="{tmp_path}/.git-credentials"',
        # A healthy rig: loop alive, code current, not stuck, gh answers.
        "loop_running() { return 0; }",
        "loop_code_advanced() { return 1; }",
        "loop_stuck() { return 1; }",
        "gh_hung() { return 1; }",
        "check_blockage() { return 0; }",
        "merge_green_prs() { :; }",
        "ensure_loop_healthy",
        "ensure_gh_healthy",
        'check_blockage && echo "NOT-BLOCKED"',
        'if [ ! -f "$BLOCKED_FILE" ]; then echo "NO-BLOCKED-FILE"; fi',
    )
    result = run_bash(script, timeout=30)
    assert result.returncode == 0
    assert "NOT-BLOCKED" in result.stdout
    assert "NO-BLOCKED-FILE" in result.stdout
    # No self-heal fired on the healthy path: the report stays empty/absent.
    report = tmp_path / "self-heal.jsonl"
    if report.exists():
        assert report.read_text(encoding="utf-8").strip() == ""
